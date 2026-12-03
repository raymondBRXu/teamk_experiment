"""Build independent generation and validation requests for the four treatments."""

import base64
import json


def request(args, container_id, csv_path, data, task, prompt, defects, draft=None):
    content = [
        {"type": "input_text", "text": f"mpg_frozen.csv\n{data.decode()}"},
        {"type": "input_text", "text": task},
    ]
    if prompt:
        content.append({"type": "input_text", "text": prompt})

    payload = {
        "model": args.model,
        "reasoning": {"effort": args.reasoning_effort},
        "max_output_tokens": args.max_output_tokens,
        "service_tier": "default",
        "stream": False,
        "store": False,
        "prompt_cache_options": {"mode": "explicit"},  # No cache breakpoints.
        "tools": [{"type": "code_interpreter", "container": container_id}],
        "include": ["code_interpreter_call.outputs"],
        "input": [{"role": "user", "content": content}],
    }
    instructions = (
        f"The original CSV is available at {csv_path} in Code Interpreter. "
        "Write standalone Python with English comments. Locate *mpg_frozen.csv "
        "beside the script and save the PNG beside the script with the same stem "
        "(Path(__file__).with_suffix('.png')). Run the saved script to produce the PNG. "
    )
    if draft is None:
        payload["tool_choice"] = "required"
        instructions += (
            "Save /mnt/data/plot.py and /mnt/data/plot.png and link both files. "
        )
    else:
        code, png = draft
        content += [
            {"type": "input_text", "text": "Draft Python code:\n" + code.decode()},
            {"type": "input_image", "detail": "high",
             "image_url": "data:image/png;base64," + base64.b64encode(png).decode()},
        ]
        instructions += (
            "Inspect the attached draft PNG and code against the task and the validation "
            "instructions. Report a boolean for each defect in the DRAFT. If all are "
            "false, keep the original files unchanged. If any are true, correct the "
            "defects in one revision, saving /mnt/data/revised.py and /mnt/data/revised.png. "
            "In notes, briefly explain each finding, any changes and remaining issues "
            "in English, and link the selected files. "
        )
        payload["text"] = {"format": {
            "type": "json_schema", "name": "validation", "strict": True,
            "schema": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "defects": {
                        "type": "object", "additionalProperties": False,
                        "properties": {key: {"type": "boolean"} for key in defects},
                        "required": defects,
                    },
                    "notes": {"type": "string"},
                },
                "required": ["defects", "notes"],
            },
        }}
    content.append({"type": "input_text", "text": instructions + "\ngive the final code and png plot"})
    return payload


def record_input(payload):
    """Keep the assembled text in order and reference files stored separately."""
    parts = payload["input"][0]["content"]
    blocks = ["[data/mpg_frozen.csv]"]
    for part in parts[1:]:
        if part["type"] == "input_image":
            blocks.append("[draft.png]")
        elif part["text"].startswith("Draft Python code:\n"):
            blocks.append("[draft.py]")
        else:
            blocks.append(part["text"])
    result = {"input": blocks}
    if "text" in payload:
        schema = payload["text"]["format"]["schema"]
        result["defect_types"] = schema["properties"]["defects"]["required"]
    return result


def check_response(response, metrics):
    if response.get("error") or response["status"] != "completed":
        detail = response.get("error") or response.get("incomplete_details")
        raise RuntimeError(f"Response {response['status']}: {detail}")
    if metrics["cached_tokens"] or metrics["cache_write_tokens"]:
        raise RuntimeError("Unexpected prompt cache usage. See record.json.")
    for item in response["output"]:
        if item["type"] == "code_interpreter_call":
            if item["status"] != "completed":
                logs = "\n".join(o["logs"] for o in item.get("outputs") or [] if "logs" in o)
                raise RuntimeError(f"Code Interpreter {item['status']}: {logs}")
            for output in item.get("outputs") or []:
                if "Traceback (most recent call last)" in output.get("logs", ""):
                    raise RuntimeError(output["logs"])
        if item["type"] == "message":
            for part in item["content"]:
                if part["type"] == "refusal":
                    raise RuntimeError(part["refusal"])


def review(response, defects):
    messages = [item for item in response["output"] if item["type"] == "message"]
    if not messages:
        raise ValueError("No validation report returned.")
    report = json.loads("".join(p["text"] for p in messages[-1]["content"] if p["type"] == "output_text"))
    if set(report["defects"]) != set(defects):
        raise ValueError("Validation did not cover the configured defect types.")
    return report
