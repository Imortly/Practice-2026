

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd


HERE = Path(__file__).resolve().parent
CUTOFF = pd.Timestamp("2026-07-01 00:00:00+03:00")
MIN_BASELINE_N = 20
RARE_ROUTE_MAX_CASES = 3

REQUIRED_COLUMNS = {
    "ProcessInstanceId", "EventId", "EventIndex", "EventType",
    "ActivityName", "TaskId", "Timestamp", "Role", "Result",
    "RequestType",
}

EXPECTED_ROLE = {
    "Проверка заявки": "specialist",
    "Согласование руководителем": "manager",
    "Согласование бюджета": "finance",
    "Проверка договора": "legal",
    "Доработка заявки": "requester",
    "Исполнение заявки": "procurement",
    "Внеплановая проверка": "auditor",
}


def business_hours(start: pd.Timestamp, end: pd.Timestamp) -> float:
    """Elapsed hours within Mon-Fri 09:00-18:00; holidays/lunch are not modeled."""
    if pd.isna(start) or pd.isna(end) or end <= start:
        return 0.0
    total_seconds = 0.0
    day = start.normalize()
    last_day = end.normalize()
    while day <= last_day:
        if day.weekday() < 5:
            opening = day + pd.Timedelta(hours=9)
            closing = day + pd.Timedelta(hours=18)
            left = max(start, opening)
            right = min(end, closing)
            if right > left:
                total_seconds += (right - left).total_seconds()
        day += pd.Timedelta(days=1)
    return total_seconds / 3600.0


def read_input() -> tuple[pd.DataFrame, Path]:
    candidates = sorted(HERE.glob("students*.csv"))
    if not candidates:
        raise FileNotFoundError(
            "No students*.csv found. Put the source journal beside this script."
        )
    source = max(candidates, key=lambda p: p.stat().st_size)
    df = pd.read_csv(source, encoding="utf-8-sig", dtype={
        "ProcessInstanceId": "string", "EventId": "string", "TaskId": "string",
        "EventIndex": "string",
    })
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")
    df["EventIndex"] = pd.to_numeric(df["EventIndex"], errors="coerce")
    df["ts"] = pd.to_datetime(df["Timestamp"], errors="coerce", utc=True)
    df["ts"] = df["ts"].dt.tz_convert("Europe/Moscow")
    df["RequestType"] = df["RequestType"].fillna("unknown").astype(str)
    df["ActivityName"] = df["ActivityName"].fillna("(пустое название)").astype(str)
    df["Role"] = df["Role"].fillna("").astype(str)
    df["Result"] = df["Result"].fillna("").astype(str)
    df = df.sort_values(["ProcessInstanceId", "EventIndex", "ts"], kind="stable")
    return df, source


def robust_limit(values: pd.Series) -> tuple[float | None, str]:
    """Return Q3 + 3*IQR only for a sufficiently large comparison group."""
    clean = pd.to_numeric(values, errors="coerce").dropna()
    if len(clean) < MIN_BASELINE_N:
        return None, f"недостаточно наблюдений для порога (n={len(clean)})"
    q1 = float(clean.quantile(0.25))
    q3 = float(clean.quantile(0.75))
    iqr = q3 - q1
    return q3 + 3.0 * iqr, f"Q3 + 3×IQR; n={len(clean)}, Q3={q3:.2f}, IQR={iqr:.2f}"


def main() -> None:
    df, source = read_input()
    findings: list[dict[str, str]] = []
    seen_findings: set[tuple[str, str, str]] = set()

    def add(pid: Any, kind: str, explanation: str) -> None:
        if pd.isna(pid) or not str(pid).strip():
            return
        key = (str(pid), kind, explanation)
        if key not in seen_findings:
            findings.append({
                "ProcessInstanceId": str(pid),
                "AnomalyType": kind,
                "Explanation": explanation,
            })
            seen_findings.add(key)

    duplicate_event_ids = int(df["EventId"].duplicated(keep=False).sum()) if "EventId" in df else 0
    duplicate_process_index = int(df.duplicated(["ProcessInstanceId", "EventIndex"], keep=False).sum())
    invalid_timestamp = int(df["ts"].isna().sum())
    after_cutoff = df[df["ts"] >= CUTOFF]
    for pid, group in after_cutoff.groupby("ProcessInstanceId", sort=False):
        first = group.sort_values("ts").iloc[0]
        add(pid, "Событие после среза",
            f"В журнале есть событие {first['EventType']} ({first['ActivityName']}) "
            f"в {first['ts'].isoformat()}, не раньше среза {CUTOFF.isoformat()}; "
            "проверьте исходную выгрузку и часовой пояс.")
    starts = df[df["EventType"].eq("task_created")].copy()
    ends = df[df["EventType"].eq("task_completed")].copy()
    task_key = ["ProcessInstanceId", "TaskId"]
    starts_ok = starts[starts["TaskId"].notna() & starts["TaskId"].ne("")]
    ends_ok = ends[ends["TaskId"].notna() & ends["TaskId"].ne("")]
    start_counts = starts_ok.groupby(task_key, dropna=False).size()
    end_counts = ends_ok.groupby(task_key, dropna=False).size()
    duplicate_start_keys = set(start_counts[start_counts > 1].index.tolist())
    duplicate_end_keys = set(end_counts[end_counts > 1].index.tolist())

    start_unique = starts_ok[~starts_ok.set_index(task_key).index.isin(duplicate_start_keys)]
    end_unique = ends_ok[~ends_ok.set_index(task_key).index.isin(duplicate_end_keys)]
    pairs = start_unique.merge(
        end_unique,
        on=task_key,
        how="outer",
        suffixes=("_start", "_end"),
        indicator=True,
        validate="one_to_one",
    )
    for _, row in pairs[pairs["_merge"].eq("left_only")].iterrows():
        add(row["ProcessInstanceId"], "Задание без закрытия",
            f"Для задания {row['TaskId']} ({row['ActivityName_start']}) есть task_created, "
            "но нет однозначного task_completed. Проверьте незакрытую задачу и границу выгрузки.")
    for _, row in pairs[pairs["_merge"].eq("right_only")].iterrows():
        add(row["ProcessInstanceId"], "Закрытие без создания",
            f"Для задания {row['TaskId']} ({row['ActivityName_end']}) есть task_completed, "
            "но нет однозначного task_created; проверьте полноту журнала.")
    for key in duplicate_start_keys | duplicate_end_keys:
        pid, task_id = key
        add(pid, "Неоднозначные события задания",
            f"Для TaskId {task_id} найдено повторное событие создания или закрытия; "
            "длительность не рассчитывалась до ручной проверки.")

    paired = pairs[pairs["_merge"].eq("both")].copy()
    paired = paired[paired["ts_start"].notna() & paired["ts_end"].notna()].copy()
    paired["calendar_hours"] = (paired["ts_end"] - paired["ts_start"]).dt.total_seconds() / 3600
    paired["work_hours"] = [business_hours(a, b) for a, b in zip(paired["ts_start"], paired["ts_end"])]
    paired = paired[paired["calendar_hours"] >= 0]
    duration_groups: dict[tuple[str, str], pd.Series] = {}
    activity_groups: dict[str, pd.Series] = {}
    for (activity, req_type), grp in paired.groupby(["ActivityName_start", "RequestType_start"], dropna=False):
        duration_groups[(str(activity), str(req_type))] = grp["work_hours"]
    for activity, grp in paired.groupby("ActivityName_start", dropna=False):
        activity_groups[str(activity)] = grp["work_hours"]
    for _, row in paired.iterrows():
        activity = str(row["ActivityName_start"])
        req_type = str(row["RequestType_start"])
        group = duration_groups.get((activity, req_type), pd.Series(dtype=float))
        label = f"этап «{activity}», тип {req_type}"
        if len(group.dropna()) < MIN_BASELINE_N:
            group = activity_groups.get(activity, pd.Series(dtype=float))
            label = f"этап «{activity}» (все типы заявок; подгруппа {req_type} мала)"
        limit, rule = robust_limit(group)
        if limit is not None and float(row["work_hours"]) > limit:
            cal = float(row["calendar_hours"])
            add(row["ProcessInstanceId"], "Длительное задание — кандидат",
                f"Задание {row['TaskId']} на {label} длилось {row['work_hours']:.1f} рабочих ч "
                f"({cal:.1f} календарных ч); порог {limit:.1f} рабочих ч ({rule}). "
                "Длительность включает ожидание и требует проверки контекста.")
    process_rows: list[dict[str, Any]] = []
    for pid, grp in df.groupby("ProcessInstanceId", sort=False):
        grp = grp.sort_values(["EventIndex", "ts"], kind="stable")
        previous_completion = None
        previous_activity = None
        for _, event in grp.iterrows():
            if event["EventType"] == "task_created" and previous_completion is not None:
                start_event = previous_completion
                end_event = event
                if pd.notna(start_event["ts"]) and pd.notna(end_event["ts"]):
                    wait = business_hours(start_event["ts"], end_event["ts"])
                    process_rows.append({
                        "pid": str(pid), "target": str(event["ActivityName"]),
                        "request_type": str(event["RequestType"]), "wait": wait,
                        "from_activity": previous_activity,
                        "to_activity": str(event["ActivityName"]),
                        "from_ts": start_event["ts"], "to_ts": end_event["ts"],
                    })
            if event["EventType"] == "task_completed":
                previous_completion = event
                previous_activity = str(event["ActivityName"])
    waits = pd.DataFrame(process_rows)
    if not waits.empty:
        for _, row in waits.iterrows():
            mask = (waits["target"] == row["target"]) & (waits["request_type"] == row["request_type"])
            baseline = waits.loc[mask, "wait"]
            group_label = f"этап «{row['target']}», тип {row['request_type']}"
            if baseline.dropna().size < MIN_BASELINE_N:
                mask = waits["target"] == row["target"]
                baseline = waits.loc[mask, "wait"]
                group_label = f"этап «{row['target']}» (все типы заявок)"
            limit, rule = robust_limit(baseline)
            if limit is not None and row["wait"] > max(limit, 9.0):
                add(row["pid"], "Длительное ожидание — кандидат",
                    f"Между закрытием «{row['from_activity']}» ({row['from_ts'].isoformat()}) "
                    f"и созданием «{row['to_activity']}» ({row['to_ts'].isoformat()}) прошло "
                    f"{row['wait']:.1f} рабочих ч; ориентир для {group_label}: "
                    f"{limit:.1f} ч ({rule}). Интервал включает очередь и не равен времени работы.")
    process_routes: dict[str, tuple[str, str]] = {}
    process_records: dict[str, dict[str, Any]] = {}
    for pid, grp in df.groupby("ProcessInstanceId", sort=False):
        grp = grp.sort_values(["EventIndex", "ts"], kind="stable")
        tasks = grp[grp["EventType"].eq("task_completed")]
        names = tasks["ActivityName"].astype(str).tolist()
        req = str(grp["RequestType"].iloc[0])
        route = " > ".join(names)
        process_routes[str(pid)] = (req, route)
        process_records[str(pid)] = {
            "group": grp, "names": names, "request_type": req,
            "has_completion": grp["EventType"].eq("process_completed").any(),
            "completion_result": next(iter(grp.loc[grp["EventType"].eq("process_completed"), "Result"]), ""),
        }
        for _, task in tasks.iterrows():
            expected = EXPECTED_ROLE.get(str(task["ActivityName"]))
            actual = str(task["Role"])
            if expected and actual and actual != expected:
                add(pid, "Несовпадение роли — проверить",
                    f"Для этапа «{task['ActivityName']}» ожидаемая по описанию роль «{expected}», "
                    f"а в событии {task['EventId']} указана «{actual}». Уточните делегирование и справочник ролей.")
        if req == "contract" and "Исполнение заявки" in names and "Проверка договора" not in names:
            add(pid, "Договор без юридической проверки — проверить",
                "В договорной заявке наблюдается «Исполнение заявки», но не найден этап "
                "«Проверка договора»; проверьте историю процесса и полноту событий.")
        completion_result = process_records[str(pid)]["completion_result"]
        if completion_result == "fulfilled" and "Исполнение заявки" not in names:
            add(pid, "Несогласованный результат завершения — проверить",
                "Процесс завершён с Result=fulfilled, но среди закрытых человеческих заданий "
                "нет «Исполнение заявки».")
        if completion_result == "rejected" and not any(
            r["ActivityName"] == "Согласование руководителем" and r["Result"] == "reject"
            for _, r in tasks.iterrows()
        ):
            add(pid, "Несогласованный отказ — проверить",
                "Процесс завершён с Result=rejected, но в журнале не найдено отклонение "
                "на этапе «Согласование руководителем».")
        for i, (_, task) in enumerate(tasks.iterrows()):
            if task["ActivityName"] == "Согласование руководителем" and task["Result"] == "return":
                following = tasks.iloc[i + 1: i + 4]["ActivityName"].astype(str).tolist()
                expected_prefix = ["Доработка заявки", "Проверка заявки", "Согласование руководителем"]
                has_process_end = grp["EventType"].eq("process_completed").any()
                observed_mismatch = following != expected_prefix[:len(following)]
                truncated_before_expected_loop = has_process_end and len(following) < len(expected_prefix)
                if observed_mismatch or truncated_before_expected_loop:
                    add(pid, "Нетипичный маршрут после возврата — проверить",
                        f"После возврата руководителем наблюдается последовательность {following!r}; "
                        "ожидаемые следующие действия по описанию: доработка, повторная проверка, повторное согласование. "
                        "Проверьте, не является ли это допустимой особенностью процесса или неполной историей.")
    complete_pids = [pid for pid, rec in process_records.items() if rec["has_completion"]]
    route_counts = Counter(process_routes[pid] for pid in complete_pids)
    for pid in complete_pids:
        req, route = process_routes[pid]
        count = route_counts[(req, route)]
        if count <= RARE_ROUTE_MAX_CASES:
            add(pid, "Редкий маршрут — ручная проверка",
                f"Маршрут типа {req} встречается в завершённых заявках {count} раз(а): {route}. "
                "Редкость сама по себе не означает нарушение; сопоставьте с бизнес-контекстом.")

    result = pd.DataFrame(findings, columns=["ProcessInstanceId", "AnomalyType", "Explanation"])
    result.to_csv(HERE / "anomalies.csv", index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    type_counts = result["AnomalyType"].value_counts().to_dict() if not result.empty else {}
    completed_processes = set(df.loc[df["EventType"].eq("process_completed"), "ProcessInstanceId"].astype(str))
    all_processes = set(df["ProcessInstanceId"].dropna().astype(str))
    open_process_count = len(all_processes - completed_processes)
    created_keys = set(zip(starts_ok["ProcessInstanceId"].astype(str), starts_ok["TaskId"].astype(str)))
    closed_keys = set(zip(ends_ok["ProcessInstanceId"].astype(str), ends_ok["TaskId"].astype(str)))
    open_task_keys = created_keys - closed_keys
    closure_without_create = closed_keys - created_keys

    summary = [
        "Кейс 1 — сводка воспроизводимого анализа",
        f"Исходный файл: {source.name}",
        f"Строк журнала: {len(df)}",
        f"Уникальных процессов: {df['ProcessInstanceId'].nunique()}",
        f"События по типам: {df['EventType'].value_counts().to_dict()}",
        f"Завершённых процессов: {len(completed_processes)}; открытых на срезе: {open_process_count}.",
        "Открытые процессы не помечаются автоматически как аномалии.",
        f"Незакрытые/несопоставленные ключи задач: {len(open_task_keys)}; закрытия без создания: {len(closure_without_create)}.",
        f"Повторные EventId (число затронутых строк): {duplicate_event_ids}.",
        f"Повторные пары ProcessInstanceId + EventIndex (строк): {duplicate_process_index}.",
        f"Нераспознанные Timestamp: {invalid_timestamp}; событий не раньше среза: {len(after_cutoff)}.",
        f"Пары заданий с обеими временными точками и неотрицательной длительностью: {len(paired)}.",
        "Длительность задачи — время от создания до закрытия, включая ожидание; рабочие часы: Пн-Пт, 09:00-18:00, без праздников и обеда.",
        f"Порог длительности/ожидания: Q3 + 3×IQR для сравнимой группы (минимум {MIN_BASELINE_N} наблюдений); ожидание также должно превышать 9 рабочих часов.",
        f"Редкий маршрут: не более {RARE_ROUTE_MAX_CASES} завершённых случаев внутри RequestType; это только повод для ручной проверки.",
        "Все строки anomalies.csv — кандидаты для проверки, не автоматически доказанные нарушения.",
        "",
        "Кандидаты по типам:",
    ]
    if type_counts:
        summary.extend(f"- {kind}: {count}" for kind, count in sorted(type_counts.items()))
    else:
        summary.append("- кандидатов по выбранным правилам не найдено")
    (HERE / "case1_summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")

    print(f"Источник: {source.name}")
    print(f"Процессы: {len(all_processes)}; кандидаты на ручную проверку: {len(result)}")
    print(f"Записаны: {HERE / 'anomalies.csv'} и {HERE / 'case1_summary.txt'}")
    if type_counts:
        for kind, count in sorted(type_counts.items()):
            print(f"  {kind}: {count}")


if __name__ == "__main__":
    main()
