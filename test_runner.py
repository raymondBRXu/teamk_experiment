"""Run the CLI offline against temporary inputs and simulated Responses."""

import base64
import csv
import io
import json
import shutil
import tempfile
import time
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import runner


PNG = {
    "plot": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==",
    "revised": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg==",
}
TRACEBACK = "Traceback (most recent call last):\nValueError: broken axis"


def artifacts(container, stem, partial=False):
    return f"print('{stem}')".encode(), base64.b64decode(PNG[stem])


class RunnerTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for name in ("data", "results", "prompts"):
            shutil.copytree(runner.ROOT / name, root / name)
        shutil.copy(runner.ROOT / "task.md", root)
        for name in ("A", "B"):
            (root / "prompts" / f"{name}.md").write_text(f"PROMPT_{name}")
        self.out = root / "outputs" / "test"
        self.log = io.StringIO()
        self.tracebacks = {}
        stack.enter_context(patch.object(runner, "ROOT", root))
        self.api = stack.enter_context(patch.object(runner, "API")).return_value
        self.api.create_container.side_effect = (f"cntr_{i}" for i in range(1, 97))
        self.api.upload.return_value = "/mnt/data/mpg_frozen.csv"
        self.api.download.side_effect = artifacts
        self.api.respond.side_effect = self.respond

    def respond(self, payload):
        container = payload["tools"][0]["container"]
        text = "Files ready."
        output = [{"type": "code_interpreter_call", "status": "completed", "container_id": container}]
        stage = "validation" if "text" in payload else "generation"
        if "text" in payload:
            fields = payload["text"]["format"]["schema"]["properties"]["defects"]["properties"]
            defects = dict.fromkeys(fields, False)
            defects["label_defect"] = container == "cntr_4"
            text = json.dumps({"defects": defects, "notes": "Checked the draft."})
            if not any(defects.values()) and container not in self.tracebacks:
                output.clear()
        if self.tracebacks.get(container) == stage:
            output[0]["outputs"] = [{"type": "logs", "logs": TRACEBACK}]
            if stage == "validation":
                output[0]["status"] = "failed"
        output.append({"type": "reasoning", "encrypted_content": "opaque_reasoning"})
        output.append({"type": "message", "content": [{"type": "output_text", "text": text}]})
        return {
            "id": "resp_test", "model": payload["model"], "status": "completed",
            "usage": {
                "input_tokens": 100, "output_tokens": 60,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 20},
            },
            "output": output,
        }, {"openai-processing-ms": "1250"}

    def execute(self, limit=None, *options):
        args = ["--output", "test", *options]
        if limit is not None:
            args += ["--limit", str(limit)]
        with redirect_stdout(self.log), redirect_stderr(self.log):
            return runner.main(args)

    def rows(self):
        with (self.out / "results.csv").open() as f:
            return list(csv.DictReader(f))

    def test_task_order_before_start_and_limit(self):
        status = self.execute(3, "--tasks", "2", "3", "01", "--replicate", "2",
                              "--start-at", "r059", "--concurrency", "2")
        self.assertEqual(status, 0, self.log.getvalue())
        runs = {p.parent.name for p in self.out.glob("*/record.json")}
        self.assertEqual(runs, {"r059", "r060", "r049"})
        self.assertEqual(self.api.respond.call_count, 4)
        last = json.loads((self.out / "r049" / "record.json").read_text())
        self.assertEqual(self.api.respond.call_args.args[0]["tools"][0]["container"], last["container_id"])

    def test_invalid_task_selections_make_no_calls(self):
        for options in (("1", "13"), ("01", "1"), ("2", "--start-at", "r001")):
            with self.subTest(options=options):
                self.assertEqual(self.execute(1, "--tasks", *options), 1)
                self.assertFalse(self.out.exists())
                self.api.create_container.assert_not_called()
                self.api.respond.assert_not_called()

    def test_four_treatments(self):
        self.assertEqual(self.execute(4), 0, self.log.getvalue())
        requests = [call.args[0] for call in self.api.respond.call_args_list]
        self.assertEqual(len(requests), 6)
        data = (runner.ROOT / "data" / "mpg_frozen.csv").read_bytes().decode()
        for request, prompt in zip(requests, ("", "", "B", "A", "A", "B")):
            content = request["input"][0]["content"]
            self.assertIn(data, content[0]["text"])
            context = json.dumps(content)
            self.assertIn("average highway mpg", context)
            self.assertEqual("PROMPT_A" in context, prompt == "A")
            self.assertEqual("PROMPT_B" in context, prompt == "B")
            self.assertEqual(PNG["plot"] in context, prompt == "B")
            self.assertEqual("print('plot')" in context, prompt == "B")
            self.assertEqual(request["prompt_cache_options"]["mode"], "explicit")
        sent = iter(requests)
        for row, count in zip(self.rows(), (1, 2, 1, 2)):
            folder = self.out / row["run_id"]
            saved = (folder / "record.json").read_text()
            for raw in ("encrypted_content", "opaque_reasoning", data.splitlines()[0],
                        PNG["plot"], "print('plot')", "Checked the draft."):
                self.assertNotIn(raw, saved)
            self.assertFalse((folder / "mpg_frozen.csv").exists())
            record = json.loads(saved)
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["concurrency"], 1)
            self.assertEqual(len(record["rounds"]), count)
            for entry in record["rounds"]:
                payload = next(sent)
                self.assertEqual(record["model"], payload["model"])
                self.assertEqual(record["reasoning_effort"], payload["reasoning"]["effort"])
                self.assertEqual(record["max_output_tokens"], payload["max_output_tokens"])
                content = payload["input"][0]["content"]
                expected = ["[data/mpg_frozen.csv]", content[1]["text"]]
                if content[2]["text"].startswith("PROMPT_"):
                    expected.append(content[2]["text"])
                if "text" in payload:
                    expected.extend(["[draft.py]", "[draft.png]"])
                expected.append(content[-1]["text"])
                self.assertEqual(entry["input"], expected)
                self.assertFalse({"request", "response", "review"}.intersection(entry))
                self.assertEqual(entry["metrics"]["runtime"], 1.25)
            totals = record["totals"]
            self.assertEqual(totals["input_tokens"], count * 100)
            self.assertEqual(totals["output_tokens"], count * 60)
            self.assertEqual(totals["reasoning_tokens"], count * 20)
            self.assertEqual(totals["container_count"], 1)
            self.assertEqual(totals["code_interpreter_calls"], 2 if row["run_id"] == "r004" else 1)
            self.assertEqual(totals["runtime"], count * 1.25)
            self.assertEqual((row["runtime"], row["api_cost"], row["label_defect"]), ("", "", ""))
            stem = "revised" if row["run_id"] == "r004" else "plot"
            for ext, expected in zip(("py", "png"), artifacts(None, stem)):
                self.assertEqual((folder / f"plot.{ext}").read_bytes(), expected)
            if count == 2:
                self.assertEqual(record["revised"], stem == "revised")
                self.assertEqual((folder / "draft.png").read_bytes(), base64.b64decode(PNG["plot"]))

    def test_only_selected_runs_are_overwritten(self):
        self.assertEqual(self.execute(2), 0, self.log.getvalue())
        rows = self.rows()
        rows[0]["final_defect"] = rows[1]["final_defect"] = "1"
        rows[0]["runtime"] = rows[1]["runtime"] = "5"
        with (self.out / "results.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        record = self.out / "r002" / "record.json"
        saved = record.read_bytes()
        self.assertEqual(self.execute(1), 0, self.log.getvalue())
        self.assertEqual([r["final_defect"] for r in self.rows()[:2]], ["", "1"])
        self.assertEqual([r["runtime"] for r in self.rows()[:2]], ["", "5"])
        self.assertEqual(record.read_bytes(), saved)

    def test_http_400_fails_only_the_current_run_in_either_round(self):
        barrier = Barrier(3, timeout=5)

        def respond(payload):
            if payload["tools"][0]["container"] != "cntr_4":  # First task, runs B, A and AB.
                if "text" not in payload:
                    barrier.wait()
                if payload["input"][0]["content"][2]["text"] != "PROMPT_A":
                    raise runner.APIError(400, "responses", "invalid_prompt")
            return self.respond(payload)

        self.api.respond.side_effect = respond
        self.assertEqual(self.execute(4, "--start-at", "r002", "--concurrency", "3"), 1)
        self.assertEqual(self.api.respond.call_count, 5)
        for key, rounds in (("r002", 1), ("r004", 2)):
            folder = self.out / key
            record = json.loads((folder / "record.json").read_text())
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["http_status"], 400)
            self.assertEqual(len(record["rounds"]), rounds)
            self.assertIn("invalid_prompt", (folder / "error.txt").read_text())
        for name in ("draft.py", "draft.png"):
            self.assertTrue((self.out / "r004" / name).is_file())
        for key in ("r003", "r005"):
            self.assertEqual(json.loads((self.out / key / "record.json").read_text())["status"], "completed")

    def test_http_429_stops_execution_and_preserves_draft(self):
        def fail_validation(payload):
            if "text" in payload:
                raise runner.APIError(429, "responses", "Test API error")
            return self.respond(payload)

        self.api.respond.side_effect = fail_validation
        self.assertEqual(self.execute(4), 1)
        self.assertEqual(self.api.respond.call_count, 3)
        folder = self.out / "r002"
        self.assertIn("Test API error", (folder / "error.txt").read_text())
        self.assertIn("Test API error", self.log.getvalue())
        self.assertIn("r002", self.log.getvalue())
        self.assertTrue((folder / "draft.py").is_file())
        self.assertTrue((folder / "draft.png").is_file())
        record = json.loads((folder / "record.json").read_text())
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["rounds"][0]["metrics"]["input_tokens"], 100)
        self.assertFalse((self.out / "r003").exists())
        self.api.respond.side_effect = self.respond
        self.assertEqual(self.execute(1, "--start-at", "r002"), 0, self.log.getvalue())
        self.assertFalse((folder / "error.txt").exists())
        self.assertTrue((folder / "plot.png").is_file())

    def test_tracebacks_fail_only_affected_runs(self):
        self.tracebacks = {"cntr_1": "generation", "cntr_2": "validation"}
        self.assertEqual(self.execute(5), 1)
        self.assertEqual(self.api.respond.call_count, 7)
        for i in range(1, 6):
            folder = self.out / f"r{i:03}"
            record = json.loads((folder / "record.json").read_text())
            self.assertEqual(record["status"], "failed" if i <= 2 else "completed")
            if i <= 2:
                self.assertIn(TRACEBACK, (folder / "error.txt").read_text())
                self.assertEqual(record["rounds"][-1]["status"], "failed")
                self.assertEqual(record["totals"]["input_tokens"], 100 * i)

    def test_validation_repairs_failed_generation_with_available_draft(self):
        self.tracebacks = {"cntr_2": "generation", "cntr_4": "generation"}

        def download(container, stem, partial=False):
            code, png = artifacts(container, stem)
            if partial and container == "cntr_2":
                png = b""
            return code, png

        self.api.download.side_effect = download
        self.assertEqual(self.execute(4), 0, self.log.getvalue())
        self.assertEqual(self.api.respond.call_count, 6)
        for i, call_index in ((2, 2), (4, 5)):
            folder = self.out / f"r{i:03}"
            record = json.loads((folder / "record.json").read_text())
            payload = self.api.respond.call_args_list[call_index].args[0]
            self.assertEqual(payload["tools"][0]["container"], record["container_id"])
            self.assertEqual(payload["tool_choice"], "required")
            content = payload["input"][0]["content"]
            text = "\n".join(part.get("text", "") for part in content)
            for expected in (TRACEBACK, "PROMPT_B", "print('plot')", "revised.py"):
                self.assertIn(expected, text)
            self.assertEqual(any(p["type"] == "input_image" for p in content), i == 4)
            self.assertEqual((folder / "draft.png").exists(), i == 4)
            self.assertIn(TRACEBACK, (folder / "error.txt").read_text())
            self.assertEqual(record["status"], "completed")
            self.assertEqual([r["status"] for r in record["rounds"]], ["failed", "completed"])
            self.assertEqual(record["totals"]["runtime"], 2.5)
            self.assertEqual(record["totals"]["input_tokens"], 200)
            self.assertTrue(record["revised"])
            self.assertEqual((folder / "plot.png").read_bytes(), base64.b64decode(PNG["revised"]))

    def test_missing_revision_fails_only_the_recovery_run(self):
        self.tracebacks = {"cntr_1": "generation"}
        self.api.download.side_effect = [(b"", b""), FileNotFoundError("Missing revised.png"),
                                         artifacts(None, "plot")]
        self.assertEqual(self.execute(2, "--start-at", "r002"), 1)
        folder = self.out / "r002"
        self.assertEqual(json.loads((folder / "record.json").read_text())["status"], "failed")
        self.assertIn("Missing revised.png", (folder / "error.txt").read_text())
        self.assertTrue((self.out / "r003" / "plot.png").exists())

    def test_full_replicates_and_new_defect(self):
        self.assertEqual(self.execute(), 0, self.log.getvalue())
        self.assertEqual(self.api.respond.call_count, 72)
        table = self.out / "results.csv"
        fields, rows = runner.read_table(table)
        rows["r048"]["final_defect"] = "1"
        runner.write_table(table, fields, rows)
        template = runner.ROOT / "results/results.csv"
        fields, rows = runner.read_table(template)
        runner.write_table(template, fields + ["scale_defect"], rows)
        self.assertEqual(self.execute(None, "--replicate", "2"), 0, self.log.getvalue())
        self.assertEqual(self.api.respond.call_count, 144)
        self.assertEqual(self.api.create_container.call_count, 96)
        self.assertTrue(all(r["runtime"] == "" for r in self.rows()))
        self.assertEqual(self.rows()[47]["final_defect"], "1")
        last = json.loads((self.out / "r096" / "record.json").read_text())
        self.assertIn("scale_defect", last["rounds"][1]["defect_types"])

    def test_empty_prompt_and_dry_run_make_no_calls(self):
        (runner.ROOT / "prompts" / "B.md").write_text("")
        self.assertEqual(self.execute(4, "--dry-run", "--concurrency", "3"), 0)
        for invalid in ("0", "13"):
            with self.assertRaises(SystemExit):
                self.execute(4, "--dry-run", "--concurrency", invalid)
        self.assertEqual(self.execute(4), 1)
        self.api.create_container.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_baselines_can_run_all_twelve_tasks_in_parallel(self):
        barrier = Barrier(12, timeout=5)

        def respond(payload):
            self.assertNotIn("text", payload)
            barrier.wait()
            return self.respond(payload)

        self.api.respond.side_effect = respond
        status = self.execute(None, "--baseline-only", "--concurrency", "12")
        self.assertEqual(status, 0, self.log.getvalue())
        self.assertEqual(self.api.respond.call_count, 12)
        folders = sorted(p for p in self.out.iterdir() if p.is_dir())
        self.assertEqual([p.name for p in folders], [f"r{i:03}" for i in range(1, 49, 4)])
        for i, folder in enumerate(folders, 1):
            record = json.loads((folder / "record.json").read_text())
            self.assertEqual(record["task_id"], f"t{i:02}")
            self.assertEqual(record["treatment"], "baseline")
            self.assertEqual(record["concurrency"], 12)
            self.assertEqual([r["stage"] for r in record["rounds"]], ["generation"])

    def test_parallel_runs_finish_one_task_before_starting_the_next(self):
        self.check_parallel_batches(4)

    def test_twelve_parallel_runs_finish_three_tasks_before_the_fourth(self):
        self.check_parallel_batches(12)

    def check_parallel_batches(self, workers):
        barrier = Barrier(workers, timeout=5)
        last_task = Barrier(4, timeout=5)
        limit = workers + 4

        def respond(payload):
            if "text" not in payload:
                container = payload["tools"][0]["container"]
                if int(container.removeprefix("cntr_")) <= workers:
                    barrier.wait()
                else:
                    for i in range(1, workers + 1):
                        record = json.loads((self.out / f"r{i:03}" / "record.json").read_text())
                        self.assertEqual(record["status"], "completed")
                    last_task.wait()
            return self.respond(payload)

        self.api.respond.side_effect = respond
        self.assertEqual(self.execute(limit, "--concurrency", str(workers)), 0, self.log.getvalue())
        calls = {}
        for call in self.api.respond.call_args_list:
            payload = call.args[0]
            container = payload["tools"][0]["container"]
            calls.setdefault(container, []).append("validation" if "text" in payload else "generation")
        self.assertEqual(len(calls), limit)
        for row in self.rows()[:limit]:
            record = json.loads((self.out / row["run_id"] / "record.json").read_text())
            expected = ["generation", "validation"] if row["validation"] == "1" else ["generation"]
            self.assertEqual(calls[record["container_id"]], expected)
            self.assertEqual([entry["stage"] for entry in record["rounds"]], expected)
            self.assertEqual(record["concurrency"], workers)
            self.assertEqual(record["totals"]["runtime"], len(expected) * 1.25)
            self.assertEqual(record["totals"]["input_tokens"], len(expected) * 100)

    def test_parallel_failure_skips_validation_and_preserves_unstarted_runs(self):
        self.assertEqual(self.execute(1, "--start-at", "r004"), 0, self.log.getvalue())
        untouched = self.out / "r004" / "record.json"
        saved = untouched.read_bytes()
        table = self.out / "results.csv"
        fields, rows = runner.read_table(table)
        rows["r004"]["final_defect"] = "1"
        runner.write_table(table, fields, rows)
        self.api.respond.reset_mock()
        barrier = Barrier(2, timeout=5)

        def respond(payload):
            barrier.wait()
            if payload["input"][0]["content"][2]["text"] == "PROMPT_A":
                raise RuntimeError("Test parallel error")
            deadline = time.monotonic() + 5
            while not (self.out / "r003" / "error.txt").exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("Waiting for r003 to fail")
                time.sleep(0.005)
            return self.respond(payload)

        self.api.respond.side_effect = respond
        self.assertEqual(self.execute(4, "--start-at", "r002", "--concurrency", "2"), 1)
        self.assertEqual(self.api.respond.call_count, 2)
        self.assertIn("Test parallel error", self.log.getvalue())
        folder = self.out / "r002"
        record = json.loads((folder / "record.json").read_text())
        self.assertEqual(record["status"], "cancelled")
        self.assertEqual(len(record["rounds"]), 1)
        self.assertEqual(record["totals"]["runtime"], 1.25)
        self.assertTrue((folder / "draft.py").exists())
        self.assertTrue((folder / "draft.png").exists())
        self.assertEqual(untouched.read_bytes(), saved)
        self.assertEqual(self.rows()[3]["final_defect"], "1")
        self.assertFalse((self.out / "r005").exists())
