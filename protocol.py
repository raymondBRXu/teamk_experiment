"""Build independent generation and validation requests for the four treatments."""

import base64
import json


def request(args, container_id, csv_path, data, task, prompt, defects, draft=None, execution_error=""):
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
        if code:
            source = code.decode(errors="replace" if execution_error else "strict")
            content.append({"type": "input_text", "text": "Draft Python code:\n" + source})
        if png:
            content.append({"type": "input_image", "detail": "high",
                            "image_url": "data:image/png;base64," + base64.b64encode(png).decode()})
        if execution_error:
            payload["tool_choice"] = "required"
            content.append({"type": "input_text", "text": "Draft execution logs:\n" + execution_error})
            if not code:
                instructions += "Draft Python code is missing. "
            if not png:
                instructions += "Draft PNG is missing. "
            instructions += (
                "Apply the validation instructions to the original task, execution logs and "
                "available draft files. Report a boolean for each defect in the DRAFT. "
                "The execution failed, so a revision is required even if all flags are false. "
                "Create /mnt/data/revised.py, run it in Code Interpreter to produce "
                "/mnt/data/revised.png and verify both files. "
            )
        else:
            instructions += (
                "Inspect the attached draft PNG and code against the task and the validation "
                "instructions. Report a boolean for each defect in the DRAFT. If all are "
                "false, keep the original files unchanged. If any are true, correct the "
                "defects in one revision, saving /mnt/data/revised.py and /mnt/data/revised.png. "
            )
        instructions += (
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
    """Return Python tracebacks for the runner to handle. Other errors are fatal."""
    if response.get("error") or response["status"] != "completed":
        detail = response.get("error") or response.get("incomplete_details")
        raise RuntimeError(f"Response {response['status']}: {detail}")
    if metrics["cached_tokens"] or metrics["cache_write_tokens"]:
        raise RuntimeError("Unexpected prompt cache usage. See record.json.")
    tracebacks = []
    for item in response["output"]:
        if item["type"] == "code_interpreter_call":
            logs = "\n".join(o["logs"] for o in item.get("outputs") or [] if "logs" in o)
            if "Traceback (most recent call last)" in logs:
                tracebacks.append(logs)
            elif item["status"] != "completed":
                raise RuntimeError(f"Code Interpreter {item['status']}: {logs}")
        if item["type"] == "message":
            for part in item["content"]:
                if part["type"] == "refusal":
                    raise RuntimeError(part["refusal"])
    return "\n".join(tracebacks)


def review(response, defects):
    messages = [item for item in response["output"] if item["type"] == "message"]
    if not messages:
        raise ValueError("No validation report returned.")
    report = json.loads("".join(p["text"] for p in messages[-1]["content"] if p["type"] == "output_text"))
    if set(report["defects"]) != set(defects):
        raise ValueError("Validation did not cover the configured defect types.")
    return report
