import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

os.makedirs("images", exist_ok=True)

# 1. Загрузка данных 
df = pd.read_csv("tea_dataset_ru.csv", encoding="utf-8-sig")

print("Первые строки таблицы:")
print(df.head())

print("\nРазмер таблицы:", df.shape)

# Проверка на пропуски и дубликаты
print("\nПропущенные значения:")
print(df.isna().sum())
print("Полных дубликатов:", df.duplicated().sum())

# 2. Анализ категорий
category_count = df["category_ru"].value_counts()
print("\nКоличество сортов по категориям:")
print(category_count)

plt.figure(figsize=(10, 5))
plt.bar(category_count.index, category_count.values)
plt.title("Количество сортов чая по категориям")
plt.xlabel("Категория")
plt.ylabel("Количество сортов")
plt.xticks(rotation=30, ha='right')
plt.grid(axis="y")
plt.tight_layout()
plt.savefig("images/categories.png")
plt.show()

# 3. Параметры заваривания по категориям 
print("\nСредние параметры заваривания по категориям:")
stats = df.groupby("category_ru", as_index=False).agg(
    count=('id', 'count'),
    mean_temp=('water_temp', 'mean'),
    mean_time=('steep_time', 'mean'),
    mean_infusions=('infusions', 'mean')
)
stats = stats.sort_values("mean_temp", ascending=False)
print(stats.round(2))

plt.figure(figsize=(10, 5))
plt.bar(stats["category_ru"], stats["mean_temp"])
plt.title("Средняя температура заваривания по категориям")
plt.xlabel("Категория")
plt.ylabel("Температура, °C")
plt.xticks(rotation=30, ha='right')
plt.grid(axis="y")
plt.tight_layout()
plt.savefig("images/temperature.png")
plt.show()

plt.figure(figsize=(10, 5))
plt.bar(stats["category_ru"], stats["mean_time"])
plt.title("Среднее время заваривания по категориям")
plt.xlabel("Категория")
plt.ylabel("Время, секунды")
plt.xticks(rotation=30, ha='right')
plt.grid(axis="y")
plt.tight_layout()
plt.savefig("images/steeping_time.png")
plt.show()

# 4. Углублённый анализ температур
temps = df["water_temp"].to_numpy()
print("\n--- Анализ температур (NumPy) ---")
print("Среднее:", np.mean(temps))
print("Медиана:", np.median(temps))
print("Квартили (25%, 50%, 75%):", np.percentile(temps, [25, 50, 75]))
print("Сортов, требующих почти кипяток (>=95°C):", np.count_nonzero(temps >= 95))

plt.figure(figsize=(8, 5))
plt.hist(temps, bins=10, edgecolor="black")
plt.title("Распределение температуры заваривания")
plt.xlabel("Температура, °C")
plt.ylabel("Количество сортов")
plt.grid(axis="y")
plt.tight_layout()
plt.savefig("images/temp_distribution.png")
plt.show()

# 5. Зависимость температуры от степени окисления
plt.figure(figsize=(8, 5))
plt.scatter(df["oxidation_level"], df["water_temp"], alpha=0.7)
plt.title("Зависимость температуры от степени окисления")
plt.xlabel("Степень окисления")
plt.ylabel("Температура, °C")
plt.grid()
plt.tight_layout()
plt.savefig("images/oxidation_temperature.png")
plt.show()

# Корреляция
data_for_corr = df[["oxidation_level", "water_temp", "steep_time", "infusions"]].dropna().to_numpy()
correlation = np.corrcoef(data_for_corr, rowvar=False)

print("\nКорреляционная матрица:")
corr_df = pd.DataFrame(
    correlation,
    index=["Окисление", "Температура", "Время", "Проливы"],
    columns=["Окисление", "Температура", "Время", "Проливы"]
)
print(corr_df.round(2))

# 6. Число проливов по категориям
inf_stats = df.groupby("category_ru", as_index=False).agg(
    count=("id", "count"),
    mean_infusions=("infusions", "mean"),
)
inf_stats = inf_stats.sort_values("mean_infusions", ascending=False)
inf_labels = []
for category, count in zip(inf_stats["category_ru"], inf_stats["count"]):
    label = f"{category} (n={int(count)})"
    inf_labels.append(label)

plt.figure(figsize=(10, 5))
bars = plt.bar(inf_labels, inf_stats["mean_infusions"])
plt.title("Среднее число проливов по категориям")
plt.xlabel("Категория и размер группы")
plt.ylabel("Количество проливов")
plt.xticks(rotation=30, ha='right')
plt.grid(axis="y")
for bar, value in zip(bars, inf_stats["mean_infusions"]):
    plt.text(
        bar.get_x() + bar.get_width() / 2,
        bar.get_height(),
        f"{value:.1f}",
        ha='center',
        va="bottom",
    )
plt.tight_layout()
plt.savefig("images/infusions.png")
plt.show()

# 7. Разброс температуры по категориям
box_cats = []
for category in df["category_ru"].unique():
    if pd.notna(category):
        box_cats.append(category)

box_vals = []
for category in box_cats:
    values = df.loc[df["category_ru"] == category, "water_temp"].dropna()
    box_vals.append(values.to_numpy())

plt.figure(figsize=(10, 5))
plt.boxplot(box_vals)
plt.title("Разброс температуры заваривания по категориям")
plt.xlabel("Категория")
plt.ylabel("Температура, °C")
plt.xticks(range(1, len(box_cats) + 1), box_cats, rotation=30, ha='right')
plt.grid(axis="y")
plt.tight_layout()
plt.savefig("images/temp_boxplot.png")
plt.show()

# 8. Тепловая карта корреляций
correlation_labels = ["Окисление", "Температура", "Время", "Проливы"]
plt.figure(figsize=(8, 5))
heatmap = plt.imshow(correlation, cmap="coolwarm", vmin=-1, vmax=1)
plt.title("Корреляционная матрица")
plt.xticks(
    range(len(correlation_labels)),
    correlation_labels,
    rotation=30,
    ha='right',
)
plt.yticks(range(len(correlation_labels)), correlation_labels)
for row in range(len(correlation_labels)):
    for column in range(len(correlation_labels)):
        plt.text(
            column,
            row,
            f"{correlation[row, column]:.2f}",
            ha='center',
            va="center",
        )
plt.colorbar(heatmap)
plt.tight_layout()
plt.savefig("images/correlation.png")
plt.show()

# 9. Сводная статистика
lines = []
lines.append("АНАЛИЗ ДАННЫХ О ЧАЕ")
lines.append("")
lines.append("Статистика по категориям")
for category, group in df.groupby("category_ru"):
    group_size = len(group)
    share = group_size / len(df) * 100
    lines.append(f"\n{category}: n={group_size}, доля={share:.1f}%")
    for column, label in [
        ("water_temp", "Температура"),
        ("steep_time", "Время"),
        ("infusions", "Проливы"),
    ]:
        values = group[column].dropna()
        lines.append(
            f"{label}: среднее={values.mean():.2f}, "
            f"медиана={values.median():.2f}, "
            f"мин={values.min():.2f}, макс={values.max():.2f}"
        )

temperature_values = df["water_temp"].dropna()
temperature_quartiles = np.percentile(temperature_values, [25, 50, 75])
hot = int(np.count_nonzero(temperature_values >= 95))
hot_percent = hot / len(temperature_values) * 100
lines.append("\nОбщая статистика температуры")
lines.append(f"Среднее: {temperature_values.mean():.2f} °C")
lines.append(f"Медиана: {temperature_values.median():.2f} °C")
quartile_text = ", ".join(f"{value:.2f}" for value in temperature_quartiles)
lines.append(f"Квартили 25%, 50%, 75%: {quartile_text} °C")
lines.append(f"Сортов с температурой >=95 °C: {hot} ({hot_percent:.1f}%)")

lines.append("\nКорреляционная матрица")
lines.append(corr_df.round(2).to_string())

# 10. Проверка качества данных
lines.append("\nПропуски по столбцам")
for column, missing_count in df.isna().sum().items():
    lines.append(f"{column}: {int(missing_count)}")
lines.append(f"Полных дубликатов строк: {int(df.duplicated().sum())}")

same_ru = {}
for name, identifier in zip(df["name_ru"], df["id"]):
    if pd.notna(name):
        if name not in same_ru:
            same_ru[name] = []
        same_ru[name].append(identifier)
lines.append("\nОдинаковые русские названия (группы и id)")
ru_groups = 0
for name in sorted(same_ru):
    if len(same_ru[name]) > 1:
        ru_groups += 1
lines.append(f"Групп: {ru_groups}")
for name in sorted(same_ru):
    if len(same_ru[name]) > 1:
        identifiers = ", ".join(same_ru[name])
        lines.append(f"{name}: {identifiers}")

same_zh = {}
for name, identifier in zip(df["name_zh"], df["id"]):
    if pd.notna(name):
        if name not in same_zh:
            same_zh[name] = []
        same_zh[name].append(identifier)
lines.append("\nОдинаковые китайские названия (группы и id)")
zh_groups = 0
for name in sorted(same_zh):
    if len(same_zh[name]) > 1:
        zh_groups += 1
lines.append(f"Групп: {zh_groups}")
for name in sorted(same_zh):
    if len(same_zh[name]) > 1:
        identifiers = ", ".join(same_zh[name])
        lines.append(f"{name}: {identifiers}")

anomalies = df[
    (df["category_ru"] == "Ароматизированный чай")
    & (df["water_temp"] < 90)
    & (df["oxidation_level"] > 0.8)
]
lines.append("\nАномалии ароматизированного чая")
lines.append(f"Количество строк: {len(anomalies)}")
for name, temperature, oxidation in zip(
    anomalies["name_ru"],
    anomalies["water_temp"],
    anomalies["oxidation_level"],
):
    lines.append(
        f"{name}: температура={temperature} °C, окисление={oxidation:.2f}"
    )

lines.append("\nРаспределение кофеина")
for value, count in df["caffeine_ru"].value_counts(dropna=False).items():
    lines.append(f"{value}: {count}")

lines.append("\nРаспределение плотности вкуса")
for value, count in df["body_ru"].value_counts(dropna=False).items():
    lines.append(f"{value}: {count}")

flavors = {}
for flavor_text in df["flavors_ru"].dropna():
    for flavor in flavor_text.split(","):
        flavor = flavor.strip()
        if flavor != "":
            if flavor not in flavors:
                flavors[flavor] = 0
            flavors[flavor] += 1
flavors = sorted(flavors.items(), key=lambda item: item[1], reverse=True)
lines.append("\nСамые частые вкусовые профили")
flavor_number = 0
for flavor, count in flavors:
    if flavor_number < 10:
        lines.append(f"{flavor}: {count}")
        flavor_number += 1

lines.append("\nВыбросы температуры на boxplot (правило 1.5 IQR)")
for category in box_cats:
    values = (
        df.loc[df["category_ru"] == category, "water_temp"]
        .dropna()
        .to_numpy()
    )
    q1, q3 = np.percentile(values, [25, 75])
    iqr = q3 - q1
    lower_limit = q1 - 1.5 * iqr
    upper_limit = q3 + 1.5 * iqr
    outliers = []
    for value in values:
        if value < lower_limit or value > upper_limit:
            outliers.append(int(value))
    lines.append(f"{category}: {len(outliers)}; значения={outliers}")

lines.append("\nКвартили температуры по категориям")
for category in box_cats:
    values = (
        df.loc[df["category_ru"] == category, "water_temp"]
        .dropna()
        .to_numpy()
    )
    q1, median, q3 = np.percentile(values, [25, 50, 75])
    lines.append(
        f"{category}: Q1={q1:.2f}, медиана={median:.2f}, Q3={q3:.2f}"
    )

lines.append(f"\nВсего строк датасета: {len(df)}")
lines.append("Пуэр с окислением ниже 0.2 и температурой от 95 °C")
sheng_examples = df[
    (df["category_ru"] == "Пуэр")
    & (df["oxidation_level"] < 0.2)
    & (df["water_temp"] >= 95)
]
for name, oxidation, temperature in zip(
    sheng_examples["name_ru"],
    sheng_examples["oxidation_level"],
    sheng_examples["water_temp"],
):
    lines.append(
        f"{name}: окисление={oxidation:.2f}, температура={temperature} °C"
    )

with open("images/stats.txt", "w", encoding="utf-8") as stats_file:
    stats_file.write("\n".join(lines))

print("\nАнализ завершён. Графики сохранены в папку 'images'.")
