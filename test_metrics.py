import unittest

from metrics import measure, total


class MetricsTests(unittest.TestCase):
    def test_two_rounds(self):
        call = {"type": "code_interpreter_call", "container_id": "cntr_1", "status": "completed"}
        response = {
            "usage": {
                "input_tokens": 100, "output_tokens": 80,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 50},
            },
            "created_at": 100, "completed_at": 102,
            "output": [call, {"type": "message"}],
        }
        first = measure(response, {"OpenAI-Processing-Ms": "1983"})
        second = measure(response, {})
        self.assertEqual(first["runtime_source"], "openai-processing-ms")
        self.assertEqual(second["runtime_resolution_s"], 1)
        self.assertEqual(first["code_interpreter_statuses"], ["completed"])
        self.assertEqual(total([first, second]), {
            "input_tokens": 200, "output_tokens": 160, "reasoning_tokens": 100,
            "cached_tokens": 0, "cache_write_tokens": 0, "runtime": 3.983,
            "code_interpreter_calls": 2, "container_ids": ["cntr_1"], "container_count": 1,
        })

    def test_missing_data(self):
        first = measure({"usage": {"input_tokens": 2}}, {"openai-processing-ms": "0"})
        second = measure({"created_at": 10, "completed_at": None, "usage": None}, {})
        self.assertEqual(first["runtime"], 0)
        summary = total([first, second])
        self.assertIsNone(summary["runtime"])
        self.assertIsNone(summary["input_tokens"])
        self.assertIsNone(summary["reasoning_tokens"])
        self.assertEqual(summary["code_interpreter_calls"], 0)


if __name__ == "__main__":
    unittest.main()
