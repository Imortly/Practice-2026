
# Кейс 2. Восстановление процесса по журналу событий
# Запуск: python analyze_case2.py
# Файл students.csv должен лежать рядом с программой.

import csv

# Читаю журнал и группирую события по заявкам.
processes = {}

with open("students.csv", encoding="utf-8-sig", newline="") as file:
    reader = csv.DictReader(file)

    for event in reader:
        pid = event["ProcessInstanceId"]

        if pid not in processes:
            processes[pid] = []

        event["EventIndex"] = int(event["EventIndex"])
        processes[pid].append(event)

# Сортирую события внутри каждой заявки.
for pid in processes:
    processes[pid].sort(key=lambda event: event["EventIndex"])

# Считаю варианты маршрутов и переходы между активностями.
variants = {}
transitions = []

# Дополнительно считаю количество выполнений каждой активности.
activities = {}

for pid in processes:
    events = processes[pid]
    route = []

    for event in events:
        name = event["ActivityName"]
        route.append(name)

        if name not in activities:
            activities[name] = 0

        activities[name] = activities[name] + 1

    # Полный маршрут одной заявки.
    route = tuple(route)

    if route not in variants:
        variants[route] = 0

    variants[route] = variants[route] + 1

    # Переходы между соседними активностями.
    for i in range(len(events) - 1):
        source = events[i]["ActivityName"]
        target = events[i + 1]["ActivityName"]
        pair = (source, target)

        if pair not in transitions:
            transitions.append(pair)

# Сортирую варианты по количеству заявок.
sorted_variants = sorted(
    variants.items(),
    key=lambda item: item[1],
    reverse=True
)

# Сохраняю полные варианты процесса.
with open("variants.csv", "w", encoding="utf-8-sig", newline="") as file:
    writer = csv.writer(file)

    writer.writerow([
        "Variant",
        "Route",
        "NumberOfCases",
        "Share"
    ])

    number = 1

    for route, count in sorted_variants:
        share = count / len(processes)

        writer.writerow([
            "V" + str(number).zfill(2),
            " > ".join(route),
            count,
            format(share, ".3f")
        ])

        number = number + 1

# Сохраняю уникальные переходы.
with open("student_transitions.csv", "w", encoding="utf-8-sig", newline="") as file:
    writer = csv.writer(file)

    writer.writerow([
        "SourceActivity",
        "TargetActivity"
    ])

    for source, target in transitions:
        writer.writerow([source, target])

# Вывожу основные результаты.
print("Всего заявок:", len(processes))

events_count = 0

for pid in processes:
    events_count = events_count + len(processes[pid])

print("Всего событий:", events_count)
print("Различных вариантов:", len(variants))
print("Уникальных переходов:", len(transitions))

print()
print("Количество выполнений активностей:")

for name in activities:
    print(name, "-", activities[name])

print()
print("Таблицы variants.csv и student_transitions.csv сохранены.")
