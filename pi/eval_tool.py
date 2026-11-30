from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict

BASE_GESTURES = ["open_palm", "fist", "point_up", "peace", "thumbs_up", "rgb_dial"]
EXTRA_PRED_COLUMNS = ["ambiguous", "unknown", "none"]


def summarize_csv(csv_path: str) -> str:
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return "No evaluation trials found."

    lines: list[str] = []
    total = len(rows)
    correct = sum(int(r.get("correct", 0)) for r in rows)
    lines.append(f"# Gesture Evaluation Summary ({total} trials)")
    lines.append(f"- **Overall Accuracy:** {correct}/{total} ({correct / total * 100:.1f}%)")

    # By lighting condition
    by_light: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in rows:
        by_light[r.get("lighting", "unknown")].append(r)

    lines.append("\n## Accuracy by Lighting Condition")
    lines.append("| Lighting | Trials | Correct | Accuracy (%) | Avg LDR Light (%) |")
    lines.append("| :--- | :---: | :---: | :---: | :---: |")
    for cond, subset in sorted(by_light.items()):
        c = sum(int(r.get("correct", 0)) for r in subset)
        light_vals = [
            float(r.get("light_pct") or r.get("light_adc", ""))
            for r in subset
            if (r.get("light_pct") or r.get("light_adc", "")) != ""
        ]
        avg_light = f"{sum(light_vals) / len(light_vals):.1f}%" if light_vals else "-"
        lines.append(f"| {cond} | {len(subset)} | {c} | {c / len(subset) * 100:.1f}% | {avg_light} |")

    # FPS by resolution
    by_res: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r.get("fps"):
            by_res[r.get("resolution", "unknown")].append(float(r["fps"]))

    lines.append("\n## FPS by Resolution")
    lines.append("| Resolution | Samples | Avg FPS | Min FPS | Max FPS |")
    lines.append("| :--- | :---: | :---: | :---: | :---: |")
    for res, vals in sorted(by_res.items()):
        lines.append(
            f"| {res} | {len(vals)} | {sum(vals) / len(vals):.1f} | {min(vals):.1f} | {max(vals):.1f} |"
        )

    # Latency
    latencies = [float(r["latency_ms"]) for r in rows if r.get("latency_ms", "") != ""]
    if latencies:
        lines.append("\n## Command Round-Trip Latency (Gesture Publish → Actuator Cmd)")
        lines.append(
            f"- Avg: **{sum(latencies) / len(latencies):.1f} ms** | "
            f"Min: {min(latencies):.1f} ms | Max: {max(latencies):.1f} ms"
        )

    # Confusion Matrix
    seen_expected = {r.get("expected_gesture", "") for r in rows}
    seen_predicted = {r.get("predicted_gesture", "") for r in rows}
    active_gestures = [g for g in BASE_GESTURES if g in seen_expected or g in seen_predicted or g in ("open_palm", "fist", "point_up", "peace", "thumbs_up")]
    pred_columns = active_gestures + [c for c in EXTRA_PRED_COLUMNS if c in seen_predicted or c in ("unknown", "none")]

    matrix: dict[str, Counter[str]] = {g: Counter() for g in active_gestures}
    for r in rows:
        exp = r.get("expected_gesture", "")
        pred = r.get("predicted_gesture", "none")
        if exp in matrix:
            matrix[exp][pred] += 1

    lines.append("\n## Confusion Matrix (Rows = Expected, Cols = Predicted)")
    header = "| Expected \\ Predicted | " + " | ".join(pred_columns) + " | Recall |"
    sep = "| :--- | " + " | ".join([":---:"] * len(pred_columns)) + " | :---: |"
    lines.append(header)
    lines.append(sep)
    for g in active_gestures:
        row_total = sum(matrix[g].values())
        recall = f"{matrix[g][g] / row_total * 100:.1f}%" if row_total else "-"
        counts = " | ".join(str(matrix[g][p]) for p in pred_columns)
        lines.append(f"| {g} | {counts} | {recall} |")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize eval_log.csv into Confusion Matrix & FPS report")
    parser.add_argument("csv_path", nargs="?", default="eval_log.csv", help="Path to eval_log.csv")
    args = parser.parse_args()
    print(summarize_csv(args.csv_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
