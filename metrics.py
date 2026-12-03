"""Server-side response times and usage for one experiment run."""


def measure(response: dict, headers: dict) -> dict:
    usage = response.get("usage") or {}
    inputs = usage.get("input_tokens_details") or {}
    outputs = usage.get("output_tokens_details") or {}

    headers = {name.lower(): value for name, value in headers.items()}
    ms = headers.get("openai-processing-ms")
    start, end = response.get("created_at"), response.get("completed_at")
    if ms is not None:
        runtime, source, resolution = float(ms) / 1000, "openai-processing-ms", 0.001
    elif start is not None and end is not None:
        runtime, source, resolution = end - start, "completed_at - created_at", 1
    else:
        runtime = source = resolution = None

    calls = [item for item in response.get("output", []) if item["type"] == "code_interpreter_call"]
    ids = sorted({item["container_id"] for item in calls if item.get("container_id")})
    return {
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),  # Includes reasoning tokens.
        "reasoning_tokens": outputs.get("reasoning_tokens"),
        "cached_tokens": inputs.get("cached_tokens"),
        "cache_write_tokens": inputs.get("cache_write_tokens"),
        "runtime": runtime,
        "runtime_source": source,
        "runtime_resolution_s": resolution,
        "code_interpreter_calls": len(calls),
        "code_interpreter_statuses": [item.get("status") for item in calls],
        "container_ids": ids,
        "container_count": len(ids),
    }


def total(metrics: list[dict]) -> dict:
    """Sum each reported quantity only if it is known for every round."""
    ids = sorted({cid for m in metrics for cid in m["container_ids"]})
    result = {
        "container_ids": ids,
        "container_count": len(ids),
        "code_interpreter_calls": sum(m["code_interpreter_calls"] for m in metrics),
    }
    for key in ("input_tokens", "output_tokens", "reasoning_tokens",
                "cached_tokens", "cache_write_tokens", "runtime"):
        values = [m[key] for m in metrics]
        result[key] = sum(values) if values and None not in values else None
    if result["runtime"] is not None:
        result["runtime"] = round(result["runtime"], 6)
    return result
