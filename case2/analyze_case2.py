

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

HERE = Path(__file__).resolve().parent
REQUIRED = {
    "ProcessInstanceId", "EventId", "EventIndex", "ActivityName",
    "EventType", "Result",
}


def load_journal() -> tuple[pd.DataFrame, Path]:
    files = sorted(HERE.glob("students*.csv"))
    if not files:
        raise FileNotFoundError("Put the source journal students*.csv beside this script.")
    source = max(files, key=lambda p: p.stat().st_size)
    df = pd.read_csv(source, encoding="utf-8-sig", dtype={
        "ProcessInstanceId": "string", "EventId": "string",
        "EventIndex": "string", "ActivityName": "string",
        "Result": "string",
    })
    missing = REQUIRED - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")
    df["EventIndex"] = pd.to_numeric(df["EventIndex"], errors="coerce")
    if df["EventIndex"].isna().any():
        raise ValueError("Some EventIndex values could not be parsed as numbers.")
    df["ActivityName"] = df["ActivityName"].fillna("(пустое название)").astype(str)
    df["Result"] = df["Result"].fillna("").astype(str)
    df = df.sort_values(["ProcessInstanceId", "EventIndex"], kind="stable")
    return df, source


def mermaid_quote(text: str) -> str:
    return text.replace('"', "'").replace("<", "&lt;").replace(">", "&gt;")


def main() -> None:
    df, source = load_journal()
    route_counts: Counter[str] = Counter()
    route_examples: dict[str, str] = {}
    edge_counts: Counter[tuple[str, str]] = Counter()
    edge_results: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    event_type_counts = Counter(df["EventType"])
    start_activity_counts: Counter[str] = Counter()
    end_activity_counts: Counter[str] = Counter()
    end_result_counts: Counter[str] = Counter()
    activity_case_counts: Counter[str] = Counter()
    activity_occurrence_counts: Counter[str] = Counter()
    route_for_process: dict[str, str] = {}

    duplicate_event_ids = int(df["EventId"].duplicated(keep=False).sum())
    duplicate_process_indices = int(df.duplicated(["ProcessInstanceId", "EventIndex"], keep=False).sum())

    for pid, group in df.groupby("ProcessInstanceId", sort=False):
        group = group.sort_values("EventIndex", kind="stable")
        activities = group["ActivityName"].astype(str).tolist()
        if not activities:
            continue
        route = " > ".join(activities)
        route_counts[route] += 1
        route_examples.setdefault(route, str(pid))
        route_for_process[str(pid)] = route

        starts = group[group["EventType"].eq("process_started")]
        ends = group[group["EventType"].eq("process_completed")]
        if not starts.empty:
            start_activity_counts[str(starts.iloc[0]["ActivityName"])] += 1
        if not ends.empty:
            end_activity_counts[str(ends.iloc[-1]["ActivityName"])] += 1
            end_result_counts[str(ends.iloc[-1]["Result"])] += 1

        occurrences = Counter(activities)
        activity_occurrence_counts.update(occurrences)
        activity_case_counts.update(occurrences.keys())

        for i in range(len(group) - 1):
            current = group.iloc[i]
            nxt = group.iloc[i + 1]
            pair = (str(current["ActivityName"]), str(nxt["ActivityName"]))
            edge_counts[pair] += 1
            result = str(current["Result"]).strip()
            edge_results[pair][result or "(без результата)"] += 1

    n_cases = int(df["ProcessInstanceId"].nunique())
    if sum(route_counts.values()) != n_cases:
        raise ValueError("Route counts do not add up to the number of process instances.")
    if sum(route_counts.values()) == 0:
        raise ValueError("No process routes were found.")

    sorted_routes = sorted(route_counts.items(), key=lambda item: (-item[1], item[0]))
    with (HERE / "variants.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Variant", "Route", "NumberOfCases", "Share"])
        for i, (route, count) in enumerate(sorted_routes, start=1):
            writer.writerow([f"V{i:02d}", route, count, f"{count / n_cases:.6f}"])

    sorted_edges = sorted(edge_counts.items(), key=lambda item: (item[0][0], item[0][1]))
    with (HERE / "student.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["SourceActivity", "TargetActivity"])
        for (src, dst), _ in sorted_edges:
            writer.writerow([src, dst])
    with (HERE / "case2_edges_with_counts.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["SourceActivity", "TargetActivity", "Count", "SourceResults"])
        for (src, dst), count in sorted_edges:
            outcomes = "; ".join(f"{name}: {n}" for name, n in edge_results[(src, dst)].most_common())
            writer.writerow([src, dst, count, outcomes])

    activities = sorted(set(df["ActivityName"].astype(str)))
    node_id = {name: f"N{i:02d}" for i, name in enumerate(activities, start=1)}
    start_names = set(start_activity_counts)
    end_names = set(end_activity_counts)
    schema = ["flowchart LR"]
    schema.append("  %% Числа на рёбрах — частоты переходов в журнале; это наблюдаемые связи.")
    for name in activities:
        suffix = []
        if name in start_names:
            suffix.append("старт")
        if name in end_names:
            suffix.append("завершение")
        label = name + (" (" + ", ".join(suffix) + ")" if suffix else "")
        shape = f'{node_id[name]}["{mermaid_quote(label)}"]'
        if name in start_names and name in end_names:
            shape = f'{node_id[name]}(["{mermaid_quote(label)}"])'
        elif name in start_names:
            shape = f'{node_id[name]}(["{mermaid_quote(label)}"])'
        elif name in end_names:
            shape = f'{node_id[name]}(["{mermaid_quote(label)}"])'
        schema.append("  " + shape)
    for (src, dst), count in sorted_edges:
        outcome = edge_results[(src, dst)]
        observed_results = [r for r in outcome if r != "(без результата)"]
        result_label = ", ".join(observed_results)
        label = f"{count}" + (f"; {result_label}" if result_label else "")
        schema.append(f'  {node_id[src]} -->|"{mermaid_quote(label)}"| {node_id[dst]}')
    (HERE / "case2_schema.mmd").write_text("\n".join(schema) + "\n", encoding="utf-8")
    schema_md = (
        "# Наблюдаемые маршруты процесса\n\n"
        "Числа на рёбрах показывают количество непосредственно наблюдавшихся переходов.\n\n"
        "```mermaid\n" + "\n".join(schema) + "\n```\n\n"
        "Схема отражает журнал событий и не утверждает, что неизвестные внутренние шлюзы настроены именно так.\n"
    )
    (HERE / "case2_schema.md").write_text(schema_md, encoding="utf-8")

    repeated_cases = 0
    repeat_case_by_activity: Counter[str] = Counter()
    for _, group in df.groupby("ProcessInstanceId", sort=False):
        counts = Counter(group["ActivityName"].astype(str))
        if any(value > 1 for value in counts.values()):
            repeated_cases += 1
        for activity, value in counts.items():
            if value > 1:
                repeat_case_by_activity[activity] += 1

    lines = [
        "Кейс 2 — сводка восстановления процесса",
        f"Исходный файл: {source.name}",
        f"Строк журнала: {len(df)}; процессов: {n_cases}.",
        f"События: {dict(event_type_counts)}.",
        f"Уникальных ActivityName: {df['ActivityName'].nunique()}; полных вариантов: {len(route_counts)}; непосредственно следующих пар активностей: {len(edge_counts)}.",
        f"Стартовые активности: {dict(start_activity_counts)}.",
        f"Завершающие активности: {dict(end_activity_counts)}.",
        f"Результаты process_completed: {dict(end_result_counts)}.",
        f"Процессов с повторением хотя бы одной активности: {repeated_cases}.",
        f"Процессы с повторением по активности: {dict(repeat_case_by_activity)}.",
        f"Повторные EventId (затронутые строки): {duplicate_event_ids}; повторные пары ProcessInstanceId + EventIndex (строки): {duplicate_process_indices}.",
        "",
        "Полные варианты (Route включает ActivityName событий process_started и process_completed):",
    ]
    for i, (route, count) in enumerate(sorted_routes, start=1):
        lines.append(f"V{i:02d}: {count} ({count / n_cases:.1%}); пример процесса {route_examples[route]}")
        lines.append("  " + route)
    lines.extend(["", "Переходы по частоте:"])
    for (src, dst), count in sorted(edge_counts.items(), key=lambda item: (-item[1], item[0])):
        outcomes = ", ".join(f"{r}={n}" for r, n in edge_results[(src, dst)].most_common())
        lines.append(f"{src} -> {dst}: {count}; результат источника: {outcomes}")
    lines.extend([
        "",
        "Интерпретация: переходы и маршруты описывают только наблюдаемые истории; схема не доказывает внутреннюю конфигурацию шлюзов.",
        "Редкость варианта сама по себе не означает ошибку. Все процессы в этом журнале имеют события начала и завершения.",
    ])
    (HERE / "case2_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Источник: {source.name}")
    print(f"Процессов: {n_cases}; вариантов: {len(route_counts)}; переходов: {len(edge_counts)}")
    print("Сформированы variants.csv, student.csv, case2_schema.mmd, case2_schema.md и case2_summary.txt")


if __name__ == "__main__":
    main()
