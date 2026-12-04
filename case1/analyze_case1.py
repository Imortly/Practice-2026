# Кейс 1 ЭЛМА: поиск аномалий в журнале students.csv (версия с pandas)
import pandas as pd

CUTOFF = pd.Timestamp('2026-07-01 00:00:00+03:00')

def work_hours(start, end):
    total = 0.0
    day = start.normalize()
    while day < end:
        if day.weekday() < 5:
            day_start = day.replace(hour=9)
            day_end = day.replace(hour=18)
            left = start
            if day_start > left:
                left = day_start
            right = end
            if day_end < right:
                right = day_end
            if right > left:
                total = total + (right - left).total_seconds() / 3600
        day = day + pd.Timedelta(days=1)
    return total

# 1. Читаю журнал 
df = pd.read_csv('students.csv', encoding='utf-8-sig')
df['ts'] = pd.to_datetime(df['Timestamp'])

df = df.sort_values(['ProcessInstanceId', 'EventIndex'])

anomalies = []  

def add(pid, kind, text):
    anomalies.append({'ProcessInstanceId': pid, 'AnomalyType': kind, 'Explanation': text})

# 2. Длительность заданий 
created = df[df['EventType'] == 'task_created'][['TaskId', 'ActivityName', 'ts']]
closed = df[df['EventType'] == 'task_completed'][['ProcessInstanceId', 'TaskId', 'ts']]
tasks = closed.merge(created, on='TaskId', suffixes=('_end', '_start'))

tasks['calendar'] = (tasks['ts_end'] - tasks['ts_start']).dt.total_seconds() / 3600
work_list = []
for i in range(len(tasks)):
    work_list.append(work_hours(tasks['ts_start'].iloc[i], tasks['ts_end'].iloc[i]))
tasks['work'] = work_list

# 3. Долгие задания 
medians = tasks.groupby('ActivityName')['work'].median()
tasks['median'] = tasks['ActivityName'].map(medians)
long_tasks = tasks[tasks['work'] > 5 * tasks['median']]

for i in range(len(long_tasks)):
    row = long_tasks.iloc[i]
    text = ("Этап '" + row['ActivityName'] + "' занял " + format(row['work'], '.1f') +
            " рабочих ч (" + format(row['calendar'], '.1f') + " календарных), обычно медиана " +
            format(row['median'], '.1f') + " ч, порог " + format(5 * row['median'], '.1f') + " ч.")
    add(row['ProcessInstanceId'], 'Долгое задание', text)

# 4. Незавершённые процессы 
finished = set(df[df['EventType'] == 'process_completed']['ProcessInstanceId'])
last_events = df.groupby('ProcessInstanceId').tail(1)  
unfinished = []
for i in range(len(last_events)):
    row = last_events.iloc[i]
    pid = row['ProcessInstanceId']
    if pid not in finished:
        unfinished.append(pid)
        waiting = work_hours(row['ts'], CUTOFF)
        text = ("Нет process_completed на срез. Остановился на этапе '" + row['ActivityName'] +
                "', ждёт не меньше " + format(waiting, '.0f') + " рабочих ч.")
        add(pid, 'Незавершённый процесс', text)

# 5. События после среза 
late = df[df['ts'] >= CUTOFF]
for pid, group in late.groupby('ProcessInstanceId'):
    text = ("Событий позже 1 июля 00:00: " + str(len(group)) + " (первое " +
            group['ts'].iloc[0].strftime('%Y-%m-%d %H:%M') +
            "), хотя по описанию журнала их быть не должно.")
    add(pid, 'События после среза', text)

# 6. Редкие маршруты 
done = df[df['EventType'] == 'task_completed']
routes = done.groupby('ProcessInstanceId')['ActivityName'].agg(' -> '.join)

route_counts = routes.value_counts()  # сколько заявок идёт по каждому маршруту
usual_route = route_counts.index[0]   # самый частый маршрут
usual_count = route_counts.iloc[0]
total = df['ProcessInstanceId'].nunique()

for pid, route in routes.items():
    if pid in unfinished:
        continue
    if route_counts[route] <= 5:
        text = ("Заявок с таким маршрутом: " + str(route_counts[route]) + " из " + str(total) +
                ". Маршрут: " + route + ". Самый частый маршрут (" + str(usual_count) +
                " заявок): " + usual_route + ".")
        add(pid, 'Редкий маршрут', text)

# 7. Записываю anomalies.csv 
result = pd.DataFrame(anomalies)
result.to_csv('anomalies.csv', index=False, encoding='utf-8-sig')

print('Всего строк:', len(result))
print(result['AnomalyType'].value_counts())