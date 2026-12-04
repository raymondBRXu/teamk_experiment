"""Fill api_cost (USD) and runtime (seconds) from experiment run records."""

import argparse
import csv
from decimal import Decimal
import io
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
# GPT-6 Luna standard prices in USD per million tokens.
INPUT_PRICE = Decimal("0.10")
OUTPUT_PRICE = Decimal("0.50")


def run_metrics(path: Path, run_id: str) -> tuple[str, str]:
    record = json.loads(path.read_bytes(), parse_float=Decimal)
    if record.get("run_id") != run_id or record.get("model") != "gpt-6-luna":
        raise ValueError(f"{path}: expected run_id {run_id} and model gpt-6-luna")

    # Totals include every measured round. Output already includes reasoning.
    totals = record.get("totals") or {}
    for key in ("input_tokens", "output_tokens"):
        if type(totals.get(key)) is not int or totals[key] < 0:
            raise ValueError(f"{path}: missing or invalid totals.{key}")
    runtime = totals.get("runtime")
    if type(runtime) not in (int, Decimal) or runtime < 0:
        raise ValueError(f"{path}: missing or invalid totals.runtime")

    cost = (totals["input_tokens"] * INPUT_PRICE + totals["output_tokens"] * OUTPUT_PRICE) / 1_000_000
    return f"{cost:.7f}", str(runtime)


def replace_fields(raw: str, values: dict[int, str], width: int) -> str:
    # Keep original quoting, whitespace and line endings, even in multiline cells.
    # A trailing delimiter lets the pattern capture an empty last field.
    body = raw.rstrip("\r\n")
    fields = re.findall(r'("(?:[^"]|"")*"|[^,\r\n]*),', body + ",")
    if len(fields) != width or ",".join(fields) != body:
        raise ValueError("Cannot preserve the original CSV row format")
    for column, value in values.items():
        fields[column] = value
    return ",".join(fields) + raw[len(body):]


def update(folder: Path) -> int:
    path = folder / "results.csv"
    original = path.read_bytes()
    records = {p.parent.name: p for p in folder.glob("*/record.json")}
    if not records:
        raise ValueError(f"No run records in {folder}")

    text = original.decode("utf-8")
    stream = io.StringIO(text, newline="")
    if text.startswith("\ufeff"):
        stream.seek(1)
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    for name in ("run_id", "api_cost", "runtime"):
        if header.count(name) != 1:
            raise ValueError(f"{path}: expected exactly one {name} column")
    id_col = header.index("run_id")
    cost_col = header.index("api_cost")
    time_col = header.index("runtime")

    offset = stream.tell()
    parts = [text[:offset]]
    seen = set()
    for row in reader:
        raw = text[offset:stream.tell()]
        offset = stream.tell()
        if row:
            if len(row) != len(header):
                raise ValueError(f"{path}: wrong column count at line {reader.line_num}")
            run_id = row[id_col]
            if not run_id or run_id in seen:
                raise ValueError(f"{path}: missing or duplicate run_id at line {reader.line_num}")
            seen.add(run_id)
            if run_id in records:
                cost, runtime = run_metrics(records[run_id], run_id)
                raw = replace_fields(raw, {cost_col: cost, time_col: runtime}, len(header))
        parts.append(raw)

    missing = records.keys() - seen
    if missing:
        raise ValueError(f"Run IDs missing from {path}: {', '.join(sorted(missing))}")

    updated = "".join(parts).encode("utf-8")
    if updated != original:
        with TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / path.name
            staged.write_bytes(updated)
            shutil.copymode(path, staged)
            if path.read_bytes() != original:
                raise ValueError(f"{path} changed during processing. Run the script again.")
            staged.replace(path)
    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("outputs/rep1"),
                        help="Name under outputs/ or a folder path (default: outputs/rep1)")
    args = parser.parse_args()
    folder = ROOT / args.folder
    if len(args.folder.parts) == 1 and not folder.is_dir():
        folder = ROOT / "outputs" / args.folder
    try:
        count = update(folder)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")
    print(f"Processed {count} runs in {folder / 'results.csv'}")


if __name__ == "__main__":
    main()
