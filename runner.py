"""Run the Team K chart experiment with Python 3.10+."""

import argparse
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import sys
from threading import Event

from api import API, APIError
from metrics import measure, total
from protocol import check_response, record_input, request, review


ROOT = Path(__file__).resolve().parent
DATA_HASH = "d3b426489bc03bbb96c9376cb1869a6166963d18b7bb7f6583388aa05b27725e"
IDENTITY = ("run_id", "replicate", "task_id", "guidance", "validation")


def treatment(row):
    return {"00": "baseline", "10": "A", "01": "B", "11": "AB"}[
        row["guidance"] + row["validation"]
    ]


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = {}
        for row in reader:
            key = row["run_id"]
            if not re.fullmatch(r"r\d+", key) or key in rows:
                raise ValueError(f"Invalid or duplicate run_id in {path}: {key}")
            rows[key] = row
        return reader.fieldnames, rows


def write_table(path, fields, rows):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fields)
        writer.writeheader()
        writer.writerows(rows.values())
    temp.replace(path)


def has_png_markers(png):
    return png.startswith(b"\x89PNG\r\n\x1a\n") and png[-8:-4] == b"IEND"


def save_pair(folder, stem, files):
    code, png = files
    if not code.strip() or not has_png_markers(png):
        raise ValueError(f"Missing Python code or invalid PNG for {stem}.")
    compile(code, f"{stem}.py", "exec")  # Syntax check only. Never execute locally.
    (folder / f"{stem}.py").write_bytes(code)
    (folder / f"{stem}.png").write_bytes(png)


def save_partial_draft(folder, files):
    # Broken Python can help validation. Never submit a truncated PNG as an image.
    code, png = files
    if code:
        (folder / "draft.py").write_bytes(code)
    if has_png_markers(png):
        (folder / "draft.png").write_bytes(png)
        return code, png
    return code, b""


def run(api, args, folder, row, task, data, prompts, defects, stop):
    arm = treatment(row)
    record = {
        "run_id": row["run_id"], "replicate_id": int(row["replicate"]),
        "task_id": row["task_id"], "treatment": arm,
        "guidance": int(row["guidance"]), "validation": int(row["validation"]),
        "model": args.model, "reasoning_effort": args.reasoning_effort,
        "max_output_tokens": args.max_output_tokens, "concurrency": args.concurrency,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "data_sha256": DATA_HASH, "container_memory_limit": "1g",
        "status": "running", "rounds": [],
    }

    def checkpoint():
        record["totals"] = total([r["metrics"] for r in record["rounds"] if "metrics" in r])
        (folder / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    def log_error(detail):
        message = f"{row['run_id']} ({stage}, round {number}): {detail}"
        if entry is not None:
            entry.update(status="failed", error=detail)
        with (folder / "error.txt").open("a", encoding="utf-8") as log:
            print(message, file=log)
        return message

    stage, number, entry = "setup", 0, None
    generation_error = ""
    try:
        for name in ("plot.py", "plot.png", "draft.py", "draft.png", "error.txt"):
            (folder / name).unlink(missing_ok=True)
        if stop.is_set():
            raise CancelledError
        container = record["container_id"] = api.create_container()
        if stop.is_set():
            raise CancelledError
        csv_path = api.upload(container, data)
        files = None
        stages = [("generation", prompts["A"] if "A" in arm else "")]
        if "B" in arm:
            stages.append(("validation", prompts["B"]))
        for number, (stage, prompt) in enumerate(stages, 1):
            entry = None
            payload = request(args, container, csv_path, data, task, prompt, defects, files,
                              execution_error=generation_error)
            entry = {"round": number, "stage": stage, "status": "running", **record_input(payload)}
            record["rounds"].append(entry)
            checkpoint()
            if stop.is_set():
                record["rounds"].pop()  # This request was never sent.
                raise CancelledError
            response, headers = api.respond(payload)
            entry["request_id"] = headers.get("x-request-id")
            entry["metrics"] = measure(response, headers)
            traceback = check_response(response, entry["metrics"])
            if traceback:
                message = log_error(traceback)
                print(message, file=sys.stderr, flush=True)
                if number == len(stages):
                    record.update(status="failed", error=message)
                    return "failed"
                generation_error = traceback
                files = save_partial_draft(folder, api.download(container, "plot", partial=True))
                continue
            if number == 1:
                if not entry["metrics"]["code_interpreter_calls"]:
                    raise RuntimeError("Generation returned no Code Interpreter call.")
                files = api.download(container, "plot")
                if "B" in arm:
                    save_pair(folder, "draft", files)
            else:
                report = review(response, defects)
                record["revised"] = bool(generation_error) or any(report["defects"].values())
                if record["revised"]:
                    files = api.download(container, "revised")
            if number == len(stages):
                save_pair(folder, "plot", files)
            entry["status"] = "completed"
        record["status"] = "completed"
        if generation_error:
            print(f"{row['run_id']}: recovered during validation.", flush=True)
    except CancelledError:
        record["status"] = "cancelled"
        print(f"{row['run_id']}: cancelled before {stage} finished.", file=sys.stderr)
    except (Exception, KeyboardInterrupt) as exc:
        if isinstance(exc, APIError):
            record["http_status"] = exc.status
            run_only = exc.status == 400
        else:
            run_only = (generation_error and stage == "validation"
                        and isinstance(exc, (FileNotFoundError, ValueError, SyntaxError)))
        if not run_only:
            stop.set()
        message = log_error(f"{type(exc).__name__}: {exc}")
        record.update(status="failed", error=message)
        if run_only:
            print(message, file=sys.stderr, flush=True)
            return "failed"
        raise RuntimeError(message) from exc
    finally:
        checkpoint()


def execute(args):
    fields, rows = read_table(ROOT / "results/results.csv")
    defects = [k for k in fields if k.endswith("_defect") and k != "final_defect"]
    if not defects:
        raise ValueError("No defect subtype columns in the results template.")
    tasks = {key.lower(): text.strip() for key, text in re.findall(
        r"\|\s*\*\*(T\d+)\*\*\s*\|(.+)\|", (ROOT / "task.md").read_text(encoding="utf-8")
    )}
    data = (ROOT / "data/mpg_frozen.csv").read_bytes()
    if sha256(data).hexdigest() != DATA_HASH:
        raise ValueError("The frozen CSV has changed.")

    ids = [key for key, row in rows.items() if row["replicate"] == str(args.replicate)]
    if args.baseline_only:
        ids = [key for key in ids if treatment(rows[key]) == "baseline"]
        if len(ids) != len(tasks) or {rows[key]["task_id"] for key in ids} != set(tasks):
            raise ValueError("Expected one baseline run per task in the selected replicate.")
    if args.tasks:
        if len(args.tasks) != len(set(args.tasks)):
            raise ValueError("List each task number only once.")
        by_task = {}
        for key in ids:
            by_task.setdefault(rows[key]["task_id"], []).append(key)
        ids = []
        for number in args.tasks:
            task_id = f"t{number:02d}"
            if task_id not in by_task:
                raise ValueError(f"Unknown task number {number} for replicate {args.replicate}.")
            ids.extend(by_task[task_id])
    if args.start_at:
        if args.start_at not in ids:
            raise ValueError(f"{args.start_at} is outside the selected runs for replicate {args.replicate}.")
        ids = ids[ids.index(args.start_at):]
    ids = ids[:args.limit]
    prompts = {}
    for key in ids:
        row = rows[key]
        if row["task_id"] not in tasks:
            raise ValueError(f"{key}: unknown task {row['task_id']}.")
        for letter in ("A", "B"):
            if letter in treatment(row) and letter not in prompts:
                path = ROOT / "prompts" / f"{letter}.md"
                prompts[letter] = path.read_text(encoding="utf-8")
                if not prompts[letter].strip():
                    message = f"{key} requires a non-empty {path}."
                    if not args.dry_run:
                        raise ValueError(message)
                    print("Warning:", message)

    count = sum(1 + int(rows[key]["validation"]) for key in ids)
    print(f"Replicate {args.replicate}: {len(ids)} runs, {count} model requests, concurrency {args.concurrency}.")
    if args.dry_run:
        for key in ids:
            print(key, rows[key]["task_id"], treatment(rows[key]))
        return

    out = ROOT / "outputs" / args.output
    results = out / "results.csv"
    if results.exists():
        old_fields, previous = read_table(results)
        fields += [k for k in old_fields if k not in fields]
        for key, old in previous.items():
            if any(rows[key][k] != old[k] for k in IDENTITY):
                raise ValueError(f"{key}: saved run identity differs from the template.")
            rows[key].update(old)

    api = API()
    stop = Event()

    def start(index, key):
        if stop.is_set():
            return
        row = rows[key]
        folder = out / key
        print(f"[{index}/{len(ids)}] {key} {row['task_id']} {treatment(row)}", flush=True)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for field in fields:
                if field not in IDENTITY:
                    row[field] = ""
            status = run(api, args, folder, row, tasks[row["task_id"]], data, prompts, defects, stop)
            if status == "failed":
                return key
        except Exception:
            stop.set()
            raise

    # Group by selected task order, even when --start-at or --limit cuts a task short.
    task_order = dict.fromkeys(rows[key]["task_id"] for key in ids)
    tasks_per_batch = 1 if args.concurrency <= 4 else 3
    batches = {task: i // tasks_per_batch for i, task in enumerate(task_order)}

    def batch_key(pair):
        return None if args.baseline_only else batches[rows[pair[1]]["task_id"]]

    failed = []
    for _, group in groupby(enumerate(ids, 1), key=batch_key):
        try:
            with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
                try:
                    futures = [pool.submit(start, index, key) for index, key in group]
                    for future in as_completed(futures):
                        if error := future.exception():
                            print(f"Error: {error}", file=sys.stderr, flush=True)
                        elif key := future.result():
                            failed.append(key)
                except KeyboardInterrupt:
                    stop.set()
                    print("Stopping after in-flight requests finish.", file=sys.stderr)
        finally:
            write_table(results, fields, rows)
        if stop.is_set():
            raise RuntimeError("Batch stopped. Check the run records before restarting.")
    if failed:
        raise RuntimeError(f"Finished all selected runs. Failed: {', '.join(sorted(failed))}. Results: {results}")
    print(f"Completed. Results: {results}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Folder name under outputs/")
    parser.add_argument("--replicate", type=int, choices=(1, 2), default=1)
    parser.add_argument("--tasks", type=int, nargs="+", metavar="N",
                        help="Run only these task numbers in the given order, e.g. --tasks 01 04")
    parser.add_argument("--baseline-only", action="store_true",
                        help="Select only baseline runs and allow concurrency across tasks")
    parser.add_argument("--limit", type=int, help="Maximum number of runs")
    parser.add_argument("--concurrency", type=int, choices=range(1, 13), default=1,
                        help="Maximum simultaneous runs (default: 1). Above 4, regular batches span three tasks.")
    parser.add_argument("--start-at", help="Start at this run ID, inclusive")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--reasoning-effort", default="medium")
    parser.add_argument("--max-output-tokens", type=int, default=32768)
    parser.add_argument("--dry-run", action="store_true", help="Preview without API calls or writes")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[\w-][\w.-]*", args.output):
        parser.error("--output must be a single folder name.")
    if (args.limit is not None and args.limit < 1) or args.max_output_tokens < 1:
        parser.error("--limit and --max-output-tokens must be positive.")
    try:
        execute(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
