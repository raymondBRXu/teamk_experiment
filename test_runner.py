"""Run the CLI offline against temporary inputs and simulated Responses."""

import base64
import csv
import io
import json
import shutil
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import runner


PNG = {
    "plot": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==",
    "revised": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg==",
}


def artifacts(container, stem):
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
        if "text" in payload:
            fields = payload["text"]["format"]["schema"]["properties"]["defects"]["properties"]
            defects = dict.fromkeys(fields, False)
            defects["label_defect"] = container == "cntr_4"
            text = json.dumps({"defects": defects, "notes": "Checked the draft."})
            if not any(defects.values()):
                output.clear()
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
            record = json.loads((folder / "record.json").read_text())
            self.assertEqual(record["status"], "completed")
            self.assertEqual(len(record["rounds"]), count)
            for entry in record["rounds"]:
                self.assertEqual(entry["request"], next(sent))
            totals = record["totals"]
            self.assertEqual(totals["input_tokens"], count * 100)
            self.assertEqual(totals["output_tokens"], count * 60)
            self.assertEqual(totals["reasoning_tokens"], count * 20)
            self.assertEqual(totals["container_count"], 1)
            self.assertEqual(totals["code_interpreter_calls"], 2 if row["run_id"] == "r004" else 1)
            self.assertEqual(float(row["runtime"]), count * 1.25)
            self.assertEqual((row["api_cost"], row["label_defect"]), ("", ""))
            stem = "revised" if row["run_id"] == "r004" else "plot"
            for ext, expected in zip(("py", "png"), artifacts(None, stem)):
                self.assertEqual((folder / f"plot.{ext}").read_bytes(), expected)
            if count == 2:
                self.assertEqual((folder / "draft.png").read_bytes(), base64.b64decode(PNG["plot"]))

    def test_only_selected_runs_are_overwritten(self):
        self.assertEqual(self.execute(2), 0, self.log.getvalue())
        rows = self.rows()
        rows[0]["final_defect"] = rows[1]["final_defect"] = "1"
        with (self.out / "results.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        record = self.out / "r002" / "record.json"
        saved = record.read_bytes()
        self.assertEqual(self.execute(1), 0, self.log.getvalue())
        self.assertEqual([r["final_defect"] for r in self.rows()[:2]], ["", "1"])
        self.assertEqual(record.read_bytes(), saved)

    def test_validation_error_stops_execution_and_preserves_draft(self):
        def fail_validation(payload):
            if "text" in payload:
                raise RuntimeError("Test API error")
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
        self.assertTrue(all(r["runtime"] for r in self.rows()))
        self.assertEqual(self.rows()[47]["final_defect"], "1")
        last = json.loads((self.out / "r096" / "record.json").read_text())
        self.assertIn("scale_defect", last["rounds"][1]["review"]["defects"])

    def test_empty_prompt_and_dry_run_make_no_calls(self):
        (runner.ROOT / "prompts" / "B.md").write_text("")
        self.assertEqual(self.execute(4, "--dry-run"), 0)
        self.assertEqual(self.execute(4), 1)
        self.api.create_container.assert_not_called()
        self.assertFalse(self.out.exists())
