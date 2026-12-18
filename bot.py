"""Telegram-бот — помощник по завариванию китайского чая."""

import asyncio
import csv
import logging
import os
import random
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///tea_bot.db")
GRAMS_FOR_100_ML = float(os.getenv("GRAMS_PER_100_ML", "5"))
CSV_FILE = Path(__file__).resolve().parent / "tea_dataset_ru.csv"

MENU_BUTTONS = {
    "🍵 Найти чай",
    "📚 Категории",
    "🎲 Случайный чай",
    "⭐ Избранное",
    "ℹ️ О боте",
    "⚙️ Настройки",
}

DISCLAIMER = (
    "Параметры заваривания в этой версии взяты из учебного датасета и "
    "сгенерированы программно. Считайте их отправной точкой: вкус и "
    "рекомендации производителя могут отличаться."
)

WIKIPEDIA_CATEGORIES = {
    "Улун": "Улун",
    "Пуэр": "Пуэр",
    "Красный чай": "Чёрный чай",
    "Ароматизированный чай": "Чай",
    "Зелёный чай": "Зелёный чай",
    "Белый чай": "Белый чай",
    "Жёлтый чай": "Жёлтый чай",
    "Тёмный чай": "Чай",
}
GENERAL_TITLES = set(WIKIPEDIA_CATEGORIES.keys()) | set(
    WIKIPEDIA_CATEGORIES.values()
) | {"Чёрный чай", "Чай", "Чай с жасмином"}

engine = create_async_engine(DATABASE_URL)
Session = async_sessionmaker(engine, expire_on_commit=False)
dp = Dispatcher()


class Base(DeclarativeBase):
    """Общая основа для таблиц базы данных."""

    pass


class Tea(Base):
    """Таблица чаёв, загружаемых из CSV-файла."""

    __tablename__ = "teas"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    chinese_name: Mapped[str] = mapped_column(String, default="")
    category: Mapped[str] = mapped_column(String, nullable=False)
    caffeine: Mapped[str] = mapped_column(String, default="")
    body: Mapped[str] = mapped_column(String, default="")
    oxidation: Mapped[float] = mapped_column(Float, default=0)
    flavors: Mapped[str] = mapped_column(Text, default="")
    temperature: Mapped[int] = mapped_column(Integer)
    steep_time: Mapped[int] = mapped_column(Integer)
    infusions: Mapped[int] = mapped_column(Integer)


class User(Base):
    """Таблица пользователей и их настроек."""

    __tablename__ = "users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String, default="")
    searches: Mapped[int] = mapped_column(Integer, default=0)
    strength: Mapped[str] = mapped_column(String, default="обычный")


class Favorite(Base):
    """Связь между пользователем и чаем, добавленным в избранное."""

    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("telegram_id", "tea_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id"), nullable=False
    )
    tea_id: Mapped[str] = mapped_column(
        String, ForeignKey("teas.id"), nullable=False
    )


class BrewHistory(Base):
    """История расчётов порции и планов заваривания."""

    __tablename__ = "brew_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.telegram_id"), nullable=False
    )
    tea_id: Mapped[str] = mapped_column(
        String, ForeignKey("teas.id"), nullable=False
    )
    volume: Mapped[int] = mapped_column(Integer)
    grams: Mapped[float] = mapped_column(Float)
    kind: Mapped[str] = mapped_column(String, default="расчёт")
    created_at: Mapped[str] = mapped_column(String)


class SearchState(StatesGroup):
    """Состояния диалога при поиске чая."""

    waiting_for_name = State()


class VolumeState(StatesGroup):
    """Состояния диалога при вводе объёма посуды."""

    waiting_for_volume = State()


def read_teas_from_csv():
    """Читает данные о сортах из подготовленного CSV-файла."""

    teas = []
    with open(CSV_FILE, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for row in reader:
            tea = {
                "id": row["id"],
                "name": row["name_ru"],
                "chinese_name": row.get("name_zh", ""),
                "category": row["category_ru"],
                "caffeine": row.get("caffeine_ru", ""),
                "body": row.get("body_ru", ""),
                "oxidation": float(row.get("oxidation_level", 0)),
                "flavors": row.get("flavors_ru", ""),
                "temperature": int(float(row["water_temp"])),
                "steep_time": int(float(row["steep_time"])),
                "infusions": int(float(row["infusions"])),
            }
            teas.append(tea)
    return teas


async def prepare_database():
    """Создаёт таблицы, обновляет старую базу и загружает CSV при первом запуске."""

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await update_old_database(connection)

    async with Session() as session:
        result = await session.execute(select(Tea.id).limit(1))
        first_tea = result.scalar_one_or_none()
        if first_tea is not None:
            logger.info("База уже содержит записи о чае")
            return

        for tea in read_teas_from_csv():
            session.add(Tea(**tea))

        await session.commit()
        logger.info("Данные о чаях загружены из CSV")


async def update_old_database(connection):
    """Добавляет новые поля в SQLite-базы предыдущих версий бота."""

    result = await connection.exec_driver_sql("PRAGMA table_info(users)")
    user_columns = [row[1] for row in result.fetchall()]
    if "strength" not in user_columns:
        await connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN strength VARCHAR "
            "NOT NULL DEFAULT 'обычный'"
        )

    result = await connection.exec_driver_sql("PRAGMA table_info(brew_history)")
    history_columns = [row[1] for row in result.fetchall()]
    if "kind" not in history_columns:
        await connection.exec_driver_sql(
            "ALTER TABLE brew_history ADD COLUMN kind VARCHAR "
            "NOT NULL DEFAULT 'расчёт'"
        )
    if "created_at" not in history_columns:
        await connection.exec_driver_sql(
            "ALTER TABLE brew_history ADD COLUMN created_at VARCHAR "
            "NOT NULL DEFAULT ''"
        )
        await connection.exec_driver_sql(
            "UPDATE brew_history SET created_at = ? WHERE created_at = ''",
            (make_history_date(),),
        )


async def get_or_create_user(telegram_user):
    """Находит пользователя в базе или создаёт новую запись."""

    async with Session() as session:
        user = await session.get(User, telegram_user.id)
        if user is None:
            user = User(
                telegram_id=telegram_user.id,
                username=telegram_user.username or "",
                searches=0,
                strength="обычный",
            )
            session.add(user)
            await session.commit()
        else:
            user.username = telegram_user.username or ""
            await session.commit()


async def save_user(message):
    """Добавляет пользователя в базу, не меняя число его поисков."""

    if message.from_user is None:
        return
    await get_or_create_user(message.from_user)


async def get_user_strength(user_id):
    """Возвращает выбранную пользователем крепость заваривания."""

    async with Session() as session:
        user = await session.get(User, user_id)
        if user is None:
            return "обычный"
        return user.strength


async def save_strength(user_id, strength):
    """Сохраняет настройку крепости для пользователя."""

    async with Session() as session:
        user = await session.get(User, user_id)
        if user is None:
            user = User(telegram_id=user_id, strength=strength)
            session.add(user)
        else:
            user.strength = strength
        await session.commit()


async def increase_search_count(user_id):
    """Увеличивает число поисков после отправки запроса о чае."""

    async with Session() as session:
        user = await session.get(User, user_id)
        if user is None:
            user = User(telegram_id=user_id, searches=1)
            session.add(user)
        else:
            user.searches += 1
        await session.commit()


async def get_tea_count():
    """Возвращает количество сортов в каталоге одним запросом к базе."""

    async with Session() as session:
        result = await session.execute(select(func.count(Tea.id)))
        return result.scalar_one()


def make_main_keyboard():
    """Создаёт главное меню из шести кнопок."""

    keyboard = ReplyKeyboardBuilder()
    keyboard.button(text="🍵 Найти чай")
    keyboard.button(text="📚 Категории")
    keyboard.button(text="🎲 Случайный чай")
    keyboard.button(text="⭐ Избранное")
    keyboard.button(text="ℹ️ О боте")
    keyboard.button(text="⚙️ Настройки")
    keyboard.adjust(2, 2, 2)
    return keyboard.as_markup(resize_keyboard=True)


def make_category_keyboard(categories):
    """Создаёт кнопки категорий из списка."""

    keyboard = InlineKeyboardBuilder()
    for category in categories:
        keyboard.button(text=category, callback_data="category:" + category)
    keyboard.adjust(2)
    return keyboard.as_markup()


def make_tea_keyboard(teas):
    """Создаёт кнопки сортов и нумерует одинаковые названия."""

    names = {}
    for tea in teas:
        names[tea.name] = names.get(tea.name, 0) + 1

    variants = {}
    keyboard = InlineKeyboardBuilder()
    for tea in teas:
        button_name = tea.name
        if names[tea.name] > 1:
            variants[tea.name] = variants.get(tea.name, 0) + 1
            button_name += " — вариант " + str(variants[tea.name])
        keyboard.button(text=button_name[:60], callback_data="tea:" + tea.id)
    keyboard.adjust(1)
    return keyboard.as_markup()


def make_card_keyboard(tea_id, is_favorite=False):
    """Создаёт кнопки действий в карточке чая."""

    keyboard = InlineKeyboardBuilder()
    keyboard.button(text="🫖 Как заваривать", callback_data="plan:" + tea_id)
    if is_favorite:
        keyboard.button(text="💔 Убрать из избранного", callback_data="favorite:" + tea_id)
    else:
        keyboard.button(text="⭐ В избранное", callback_data="favorite:" + tea_id)
    keyboard.button(text="📖 Справка", callback_data="wiki:" + tea_id)
    keyboard.adjust(1)
    return keyboard.as_markup()


def make_strength_keyboard():
    """Создаёт кнопки выбора крепости заваривания."""

    keyboard = InlineKeyboardBuilder()
    keyboard.button(text="Мягкий", callback_data="strength:мягкий")
    keyboard.button(text="Обычный", callback_data="strength:обычный")
    keyboard.button(text="Крепкий", callback_data="strength:крепкий")
    keyboard.adjust(1)
    return keyboard.as_markup()


async def search_tea(query):
    """Ищет чаи по русскому, китайскому названию или вкусу."""

    query = query.strip().casefold()
    async with Session() as session:
        result = await session.execute(
            select(Tea).order_by(Tea.name)
        )
        all_teas = result.scalars().all()

    found_teas = []
    for tea in all_teas:
        name = tea.name.casefold()
        chinese_name = tea.chinese_name.casefold()
        flavors = tea.flavors.casefold()
        if query in name or query in chinese_name or query in flavors:
            found_teas.append(tea)
        if len(found_teas) == 30:
            break
    return found_teas


async def get_categories():
    """Возвращает названия категорий, которые есть в базе."""

    async with Session() as session:
        result = await session.execute(
            select(Tea.category).distinct().order_by(Tea.category)
        )
        return result.scalars().all()


async def get_teas_in_category(category):
    """Возвращает чаи выбранной категории."""

    async with Session() as session:
        result = await session.execute(
            select(Tea).where(Tea.category == category).order_by(Tea.name)
        )
        return result.scalars().all()


async def get_tea(tea_id):
    """Находит чай по его id."""

    async with Session() as session:
        return await session.get(Tea, tea_id)


async def is_favorite(user_id, tea_id):
    """Проверяет, добавлен ли чай в избранное пользователя."""

    async with Session() as session:
        result = await session.execute(
            select(Favorite.id).where(
                Favorite.telegram_id == user_id,
                Favorite.tea_id == tea_id,
            )
        )
        return result.scalars().first() is not None


async def change_favorite(user_id, tea_id):
    """Добавляет чай в избранное или удаляет его оттуда."""

    async with Session() as session:
        result = await session.execute(
            select(Favorite).where(
                Favorite.telegram_id == user_id,
                Favorite.tea_id == tea_id,
            )
        )
        favorite = result.scalars().first()
        if favorite is None:
            session.add(Favorite(telegram_id=user_id, tea_id=tea_id))
            answer = True
        else:
            await session.delete(favorite)
            answer = False
        await session.commit()
        return answer


async def get_favorite_teas(user_id):
    """Возвращает список чаёв в избранном."""

    async with Session() as session:
        result = await session.execute(
            select(Tea)
            .join(Favorite, Favorite.tea_id == Tea.id)
            .where(Favorite.telegram_id == user_id)
            .order_by(Tea.name)
        )
        return result.scalars().all()


def escape_text(text):
    """Заменяет символы, которые Telegram воспринимает как HTML-разметку."""

    text = str(text)
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    return text


def make_tea_card(tea):
    """Собирает текст карточки выбранного чая."""

    flavors = tea.flavors if tea.flavors else "не указаны"
    caffeine = tea.caffeine if tea.caffeine else "нет данных"
    body = tea.body if tea.body else "нет данных"
    chinese_name = tea.chinese_name if tea.chinese_name else "не указано"
    oxidation = round(tea.oxidation * 100)

    text = f"🍵 <b>{escape_text(tea.name)}</b>\n"
    text += f"Китайское название: {escape_text(chinese_name)}\n"
    text += f"Категория: {escape_text(tea.category)}\n"
    text += f"Окисление: {oxidation}%\n"
    text += f"Вкус: {escape_text(flavors)}\n"
    text += f"Кофеин: {escape_text(caffeine)}\n"
    text += f"Плотность вкуса: {escape_text(body)}\n\n"
    text += f"Температура: около {tea.temperature} °C\n"
    text += f"Первое настаивание: около {tea.steep_time} секунд\n"
    text += f"Количество проливов: примерно {tea.infusions}\n\n"
    text += f"<i>{DISCLAIMER}</i>"
    return text


def get_strength_factor(strength):
    """Возвращает коэффициент количества листа для выбранной крепости."""

    if strength == "мягкий":
        return 0.8
    if strength == "крепкий":
        return 1.2
    return 1.0


def calculate_grams(volume, strength="обычный"):
    """Считает примерную массу сухого чая по объёму и крепости."""

    grams = volume * GRAMS_FOR_100_ML / 100
    grams = grams * get_strength_factor(strength)
    return round(grams, 1)


def read_volume(text):
    """Проверяет ввод объёма и возвращает число или None."""

    match = re.fullmatch(r"\s*(\d{1,4})\s*(?:мл|ml)?\s*", text.lower())
    if match is None:
        return None

    volume = int(match.group(1))
    if volume < 30 or volume > 2000:
        return None
    return volume


def adjust_temperature(temperature, strength):
    """Меняет температуру воды с учётом выбранной крепости."""

    if strength == "мягкий":
        temperature -= 5
    elif strength == "крепкий":
        temperature += 3
    if temperature < 70:
        temperature = 70
    if temperature > 100:
        temperature = 100
    return temperature


def adjust_steep_time(steep_time, strength):
    """Меняет длительность первого пролива с учётом крепости."""

    if strength == "мягкий":
        steep_time = round(steep_time * 0.8)
    elif strength == "крепкий":
        steep_time = round(steep_time * 1.25)
    return max(1, steep_time)


def make_infusion_times(first_time, infusion_count):
    """Создаёт список времён проливов с шагом в пять секунд."""

    times = []
    count = min(infusion_count, 8)
    for number in range(count):
        times.append(first_time + number * 5)
    return times


def should_rinse(tea):
    """Проверяет, нужна ли промывка для выбранной категории чая."""

    rinse_categories = {"Пуэр", "Тёмный чай", "Улун"}
    return tea.category in rinse_categories


def make_infusion_schedule(times):
    """Формирует строки расписания для каждого пролива."""

    schedule = []
    for number, seconds in enumerate(times, start=1):
        schedule.append(f"{number}-й пролив — {seconds} сек")
    return schedule


def estimate_session_time(times, rinse):
    """Оценивает суммарное время проливов и промывки в секундах."""

    total = sum(times)
    if rinse:
        total += 5
    return total


def format_session_time(seconds):
    """Переводит секунды в понятную запись минут и секунд."""

    minutes = seconds // 60
    remaining = seconds % 60
    if minutes == 0:
        return f"около {remaining} сек"
    if remaining == 0:
        return f"около {minutes} мин"
    return f"около {minutes} мин {remaining} сек"


def build_brew_plan(tea, volume, strength):
    """Собирает пошаговый план заваривания для выбранного чая."""

    grams = calculate_grams(volume, strength)
    temperature = adjust_temperature(tea.temperature, strength)
    first_time = adjust_steep_time(tea.steep_time, strength)
    times = make_infusion_times(first_time, tea.infusions)
    rinse = should_rinse(tea)
    schedule = make_infusion_schedule(times)
    total_time = estimate_session_time(times, rinse)

    text = f"🫖 <b>План для чая «{escape_text(tea.name)}»</b>\n\n"
    text += f"Объём посуды: {volume} мл\n"
    text += f"Крепость: {escape_text(strength)}\n"
    text += f"Количество чая: {grams:g} г\n"
    text += f"Температура воды: {temperature} °C\n\n"
    if rinse:
        text += "Промывка: залейте чай на 5 сек и сразу слейте воду.\n\n"
    text += "Расписание проливов:\n"
    for item in schedule:
        text += item + "\n"
    text += f"\nВся сессия проливов займёт {format_session_time(total_time)}.\n\n"
    text += f"<i>{DISCLAIMER}</i>"
    return text, grams


def make_history_date():
    """Возвращает текущие дату и время для записи в историю."""

    return datetime.now().strftime("%d.%m.%Y %H:%M")


def get_wikipedia_summary(title):
    """Запрашивает краткое описание статьи по заголовку."""

    title = quote(title.replace(" ", "_"), safe="()'")
    url = "https://ru.wikipedia.org/api/rest_v1/page/summary/" + title
    headers = {"User-Agent": "TeaBot/1.0 (educational project)"}
    try:
        response = requests.get(url, headers=headers, timeout=7)
        if response.status_code != 200:
            return None
        data = response.json()
        return data.get("extract") or None
    except requests.RequestException:
        return None
    except ValueError:
        return None


def is_relevant_wikipedia_title(query, result_title):
    """Проверяет, похоже ли найденное название статьи на название чая."""

    query = " ".join(re.findall(r"[a-zа-яё0-9]+", query.casefold()))
    result_title = " ".join(
        re.findall(r"[a-zа-яё0-9]+", result_title.casefold())
    )
    if query and query in result_title:
        return True
    if query and query.replace(" ", "") in result_title.replace(" ", ""):
        return True
    if result_title and result_title.replace(" ", "") in query.replace(" ", ""):
        return True

    ignored_words = {"чай", "чая", "чае", "чаю", "для", "или", "the"}
    query_words = query.split()
    result_words = result_title.split()
    for word in query_words:
        if word in ignored_words or len(word) < 3:
            continue
        for result_word in result_words:
            if word == result_word:
                return True
            if len(word) >= 5 and word[:5] == result_word[:5]:
                return True
    return False


def make_search_queries(title):
    """Готовит несколько вариантов названия для поиска в Википедии."""

    match = re.search(r"\(([^()]*)\)", title)
    clean_title = re.sub(r"\s*\([^()]*\)", "", title).strip()
    queries = [clean_title]
    if match:
        queries.append(match.group(1).strip())
    if clean_title:
        queries.append(clean_title + " чай")

    unique_queries = []
    for query in queries:
        if query and query not in unique_queries:
            unique_queries.append(query)
    return unique_queries


def is_tea_text(text):
    """Отсекает статьи не про чай, например о взрывчатом порохе."""

    text = text.casefold()
    tea_words = r"\bчай\b|\bчая\b|\bчаю\b|\bчаем\b|\bчае\b|\bчаи\b|"
    tea_words += r"\bчаёв\b|\bчаев\b|\bчаями\b|\bчаях\b"
    return bool(re.search(tea_words, text)) or "улун" in text or "пуэр" in text


def search_wikipedia(query):
    """Возвращает до пяти заголовков из поиска Википедии."""

    url = "https://ru.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "format": "json",
        "srlimit": 5,
        "utf8": 1,
    }
    headers = {"User-Agent": "TeaBot/1.0 (educational project)"}
    try:
        response = requests.get(url, params=params, headers=headers, timeout=7)
        if response.status_code != 200:
            return []
        data = response.json()
        results = data.get("query", {}).get("search", [])
        titles = []
        for result in results:
            found_title = result.get("title", "")
            if found_title.casefold().endswith("(значения)"):
                continue
            if found_title:
                titles.append(found_title)
        return titles
    except requests.RequestException:
        return []
    except ValueError:
        return []


def is_general_title(title):
    """Проверяет, является ли заголовок общей статьёй о категории чая."""

    title = title.strip().casefold()
    for general_title in GENERAL_TITLES:
        if title == general_title.casefold():
            return True
    return False


def find_article(query):
    """Ищет сначала отдельную статью о сорте, затем общую статью."""

    results = search_wikipedia(query)
    specific_titles = []
    general_titles = []
    for title in results:
        if not is_relevant_wikipedia_title(query, title):
            continue
        if is_general_title(title):
            general_titles.append(title)
        else:
            specific_titles.append(title)

    for title in (specific_titles + general_titles)[:3]:
        text = get_wikipedia_summary(title)
        if text and is_tea_text(text):
            return text, title
    return None, None


def get_wikipedia_text(title, category):
    """Ищет отдельную статью о сорте и затем справку по его категории."""

    for query in make_search_queries(title):
        information, found_title = find_article(query)
        if information:
            return information, found_title

    category_title = WIKIPEDIA_CATEGORIES.get(category, category)
    information = get_wikipedia_summary(category_title)
    if information:
        return information, category_title
    return None, None


async def save_brew_history(user_id, tea_id, volume, grams, kind):
    """Сохраняет расчёт или план в базе вместе с датой."""

    async with Session() as session:
        record = BrewHistory(
            telegram_id=user_id,
            tea_id=tea_id,
            volume=volume,
            grams=grams,
            kind=kind,
            created_at=make_history_date(),
        )
        session.add(record)
        await session.commit()


async def show_tea_card(message, tea, user_id):
    """Отправляет карточку чая с кнопками действий."""

    favorite = await is_favorite(user_id, tea.id)
    await message.answer(
        make_tea_card(tea),
        parse_mode="HTML",
        reply_markup=make_card_keyboard(tea.id, favorite),
    )


async def ask_for_volume(message, state, tea):
    """Запоминает выбранный чай и спрашивает объём посуды."""

    await state.update_data(
        tea_id=tea.id,
    )
    await state.set_state(VolumeState.waiting_for_volume)
    await message.answer(
        f"Введите объём гайвани или чайника для «{escape_text(tea.name)}» в мл, "
        "например 120:"
    )


async def save_search(message):
    """Записывает пользователя и увеличивает счётчик реального поиска."""

    if message.from_user is None:
        return
    await get_or_create_user(message.from_user)
    await increase_search_count(message.from_user.id)


@dp.message(CommandStart())
async def start(message: Message):
    """Приветствует пользователя и показывает главное меню."""

    if message.from_user:
        await save_user(message)
    text = "Привет! Я помогу найти китайский чай и подобрать способ заваривания.\n\n"
    text += "Можно посмотреть каталог, рассчитать граммовку, собрать план и "
    text += "сохранить понравившиеся сорта в избранное."
    await message.answer(text, reply_markup=make_main_keyboard())


@dp.message(Command("help"))
async def help_command(message: Message):
    """Объясняет основные возможности бота."""

    text = "Как пользоваться ботом:\n"
    text += "• Найдите чай по названию или вкусу либо откройте категорию.\n"
    text += "• В карточке можно посмотреть справку, добавить чай в избранное "
    text += "или построить план заваривания.\n"
    text += "• В настройках выбирается мягкая, обычная или крепкая заварка.\n"
    text += "• Граммовка рассчитывается по объёму посуды.\n"
    text += f"По умолчанию используется норма {GRAMS_FOR_100_ML:g} г на 100 мл.\n"
    text += DISCLAIMER
    await message.answer(text)


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    """Отменяет текущий ввод пользователя."""

    await state.clear()
    await message.answer("Действие отменено.", reply_markup=make_main_keyboard())


@dp.message(Command("settings"))
@dp.message(F.text == "⚙️ Настройки")
async def show_settings(message: Message):
    """Показывает текущую крепость и варианты настройки."""

    strength = "обычный"
    if message.from_user:
        await save_user(message)
        strength = await get_user_strength(message.from_user.id)
    await message.answer(
        f"Текущая крепость: <b>{escape_text(strength)}</b>. Выберите новую:",
        parse_mode="HTML",
        reply_markup=make_strength_keyboard(),
    )


@dp.callback_query(F.data.startswith("strength:"))
async def change_strength(callback: CallbackQuery):
    """Сохраняет выбранную крепость заваривания."""

    strength = callback.data.split(":", 1)[1]
    if strength not in {"мягкий", "обычный", "крепкий"}:
        await callback.answer("Неизвестный вариант", show_alert=True)
        return
    if callback.from_user:
        await save_strength(callback.from_user.id, strength)
    await callback.answer("Настройка сохранена")
    await callback.message.answer(
        f"Теперь выбрана {strength} заварка. Она влияет на граммовку и план."
    )


@dp.message(F.text == "ℹ️ О боте")
async def about(message: Message):
    """Рассказывает о функциях бота и количестве чаёв в каталоге."""

    tea_count = await get_tea_count()
    text = "Это учебный проект — помощник по китайскому чаю.\n\n"
    text += f"В каталоге {tea_count} чаёв. Можно искать по названию и вкусу, "
    text += "строить план заваривания, рассчитывать граммовку, "
    text += "сохранять избранные сорта и выбирать крепость заваривания.\n\n"
    text += "Каталог хранится в SQLite через SQLAlchemy.\n\n"
    text += "Краткая справка о чае загружается из API Википедии.\n\n"
    text += DISCLAIMER
    await message.answer(text)


@dp.message(F.text == "📚 Категории")
async def show_categories(message: Message):
    """Показывает категории, которые есть в каталоге."""

    categories = await get_categories()
    if not categories:
        await message.answer("Категорий пока нет.")
        return
    await message.answer("Выберите категорию:", reply_markup=make_category_keyboard(categories))


@dp.callback_query(F.data.startswith("category:"))
async def choose_category(callback: CallbackQuery):
    """Показывает список чаёв выбранной категории."""

    category = callback.data.split(":", 1)[1]
    teas = await get_teas_in_category(category)
    await callback.answer()
    if not teas:
        await callback.message.answer("В этой категории пока нет чаёв.")
        return
    await callback.message.answer(
        "Чаи категории «" + escape_text(category) + "»:",
        reply_markup=make_tea_keyboard(teas),
    )


@dp.message(F.text == "🍵 Найти чай")
async def ask_tea_name(message: Message, state: FSMContext):
    """Просит пользователя ввести часть названия или вкуса чая."""

    await state.set_state(SearchState.waiting_for_name)
    await message.answer("Введите не меньше двух букв из названия или вкуса:")


@dp.message(SearchState.waiting_for_name, F.text)
async def find_tea(message: Message, state: FSMContext):
    """Ищет чай и обрабатывает команды меню во время ввода."""

    query = message.text.strip()
    if query in MENU_BUTTONS:
        await state.clear()
        await message.answer(
            "Поиск отменён. Выберите действие в меню.",
            reply_markup=make_main_keyboard(),
        )
        return

    if len(query) < 2:
        await message.answer("Введите хотя бы два символа для поиска.")
        return

    if message.from_user:
        await save_search(message)
    teas = await search_tea(query)
    await state.clear()
    if not teas:
        await message.answer("Ничего не найдено. Попробуйте другое название или вкус.")
        return
    await message.answer("Выберите чай:", reply_markup=make_tea_keyboard(teas))


@dp.message(SearchState.waiting_for_name)
async def search_non_text(message: Message):
    """Подсказывает прислать текст во время поиска."""

    await message.answer("Пришлите текстовое сообщение или /cancel для отмены.")


@dp.callback_query(F.data.startswith("tea:"))
async def show_tea(callback: CallbackQuery):
    """Показывает карточку выбранного чая."""

    tea_id = callback.data.split(":", 1)[1]
    tea = await get_tea(tea_id)
    await callback.answer()
    if tea is None:
        await callback.message.answer("Чай не найден в базе.")
        return
    if callback.from_user:
        await show_tea_card(callback.message, tea, callback.from_user.id)


@dp.callback_query(F.data.startswith("wiki:"))
async def show_wikipedia(callback: CallbackQuery):
    """Отправляет краткую справку из русской Википедии."""

    tea_id = callback.data.split(":", 1)[1]
    tea = await get_tea(tea_id)
    await callback.answer()
    if tea is None:
        await callback.message.answer("Чай не найден в базе.")
        return

    information, title = await asyncio.to_thread(
        get_wikipedia_text,
        tea.name,
        tea.category,
    )
    if information is None or title is None:
        await callback.message.answer("Справка не найдена или сервис недоступен")
        return

    await callback.message.answer(
        f"Справка: <b>{escape_text(title)}</b>\n\n" + escape_text(information),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("favorite:"))
async def toggle_favorite(callback: CallbackQuery):
    """Добавляет чай в избранное или убирает его оттуда."""

    tea_id = callback.data.split(":", 1)[1]
    tea = await get_tea(tea_id)
    if tea is None or callback.from_user is None:
        await callback.answer("Чай не найден", show_alert=True)
        return

    await get_or_create_user(callback.from_user)
    added = await change_favorite(callback.from_user.id, tea_id)
    if added:
        await callback.answer("Добавлено в избранное")
    else:
        await callback.answer("Убрано из избранного")
    await callback.message.edit_reply_markup(
        reply_markup=make_card_keyboard(tea.id, added)
    )


@dp.message(Command("favorites"))
@dp.message(F.text == "⭐ Избранное")
async def show_favorites(message: Message):
    """Показывает сохранённые пользователем сорта чая."""

    if message.from_user is None:
        await message.answer("Не удалось определить пользователя.")
        return
    teas = await get_favorite_teas(message.from_user.id)
    if not teas:
        await message.answer("Избранное пока пусто. Откройте карточку чая и нажмите ⭐.")
        return
    await message.answer("Ваши любимые чаи:", reply_markup=make_tea_keyboard(teas))


@dp.callback_query(F.data.startswith("plan:"))
async def ask_plan_volume(callback: CallbackQuery, state: FSMContext):
    """Начинает составление плана для выбранного чая."""

    tea_id = callback.data.split(":", 1)[1]
    tea = await get_tea(tea_id)
    await callback.answer()
    if tea is None:
        await callback.message.answer("Чай не найден в базе.")
        return
    await ask_for_volume(callback.message, state, tea)


@dp.message(VolumeState.waiting_for_volume, F.text)
async def calculate_portion(message: Message, state: FSMContext):
    """Проверяет объём и отправляет план заваривания."""

    text = message.text.strip()
    if text in MENU_BUTTONS:
        await state.clear()
        await message.answer(
            "Ввод объёма отменён. Выберите действие в меню.",
            reply_markup=make_main_keyboard(),
        )
        return

    volume = read_volume(text)
    if volume is None:
        await message.answer("Введите число от 30 до 2000, например 120.")
        return

    data = await state.get_data()
    tea_id = data.get("tea_id", "")
    strength = "обычный"
    if message.from_user:
        strength = await get_user_strength(message.from_user.id)

    tea = await get_tea(tea_id)
    if tea is None:
        await state.clear()
        await message.answer("Чай не найден в базе. Начните заново.")
        return

    plan, grams = build_brew_plan(tea, volume, strength)
    await message.answer(
        plan,
        parse_mode="HTML",
    )
    if message.from_user:
        await save_brew_history(
            message.from_user.id,
            tea_id,
            volume,
            grams,
            "план",
        )

    await state.clear()


@dp.message(VolumeState.waiting_for_volume)
async def volume_non_text(message: Message):
    """Подсказывает прислать текст во время ввода объёма."""

    await message.answer("Пришлите текстовое сообщение или /cancel для отмены.")


@dp.message(Command("stats"))
async def show_statistics(message: Message):
    """Показывает число чаёв в каждой категории через группировку SQL."""

    async with Session() as session:
        result = await session.execute(
            select(Tea.category, func.count(Tea.id))
            .group_by(Tea.category)
            .order_by(Tea.category)
        )
        rows = result.all()

    total = 0
    answer = "Количество чаёв по категориям:\n"
    for category, count in rows:
        answer += f"• {escape_text(category)}: {count}\n"
        total += count
    answer += f"\nВсего: {total}"
    await message.answer(answer, parse_mode="HTML")


@dp.message(Command("random"))
@dp.message(F.text == "🎲 Случайный чай")
async def show_random_tea(message: Message):
    """Предлагает случайный чай из каталога."""

    async with Session() as session:
        result = await session.execute(select(Tea))
        teas = result.scalars().all()
    if not teas:
        await message.answer("Каталог пока пуст.")
        return

    tea = random.choice(teas)
    if message.from_user:
        await show_tea_card(message, tea, message.from_user.id)


@dp.message(Command("history"))
async def show_history(message: Message):
    """Показывает последние записи с русскими названиями и датами."""

    if message.from_user is None:
        await message.answer("Не удалось определить пользователя.")
        return

    async with Session() as session:
        result = await session.execute(
            select(BrewHistory, Tea.name)
            .join(Tea, BrewHistory.tea_id == Tea.id)
            .where(BrewHistory.telegram_id == message.from_user.id)
            .order_by(BrewHistory.id.desc())
            .limit(10)
        )
        rows = result.all()

    if not rows:
        await message.answer("История пока пуста.")
        return

    answer = "Последние действия:\n"
    for record, tea_name in rows:
        answer += (
            f"• {escape_text(tea_name)} — {record.kind}, {record.volume} мл, "
            f"{record.grams:g} г. {record.created_at}\n"
        )
    await message.answer(answer, parse_mode="HTML")


@dp.message(F.text)
async def unknown_text(message: Message):
    """Подсказывает меню, если пользователь отправил неизвестную команду."""

    await message.answer(
        "Выберите действие в меню или отправьте /help.",
        reply_markup=make_main_keyboard(),
    )


@dp.message()
async def unknown_update(message: Message):
    """Подсказывает прислать текст или выбрать действие в меню."""

    await message.answer(
        "Пришлите текстовое сообщение или выберите действие в меню."
    )


async def main():
    """Подготавливает базу и запускает бота через long polling."""

    if not TOKEN:
        raise ValueError("Добавьте токен бота в файл .env")
    await prepare_database()
    bot = Bot(token=TOKEN)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
