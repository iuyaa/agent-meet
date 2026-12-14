"""Model and token information reported for one task attempt."""

import re

import transcript


AGY_TIER = re.compile(r"-(minimal|low|medium|high|xhigh|max)$")


def reported(value):
    return value if isinstance(value, str) and 0 < len(value) <= 160 and value.isprintable() else None


def counters(usage):
    if not isinstance(usage, dict):
        return {}
    fields = {
        "input": ("input_tokens",),
        "output": ("output_tokens",),
        "cached": ("cached_input_tokens", "cache_read_input_tokens", "cache_read_tokens"),
        "reasoning": ("reasoning_output_tokens", "thinking_tokens", "reasoning_tokens"),
    }
    return {name: usage[key] for name, keys in fields.items()
            if (key := next((key for key in keys if type(usage.get(key)) is int and usage[key] >= 0), None))}


def timing(info):
    return {key: info[key] for key in ("call_started_at", "first_progress_at", "call_finished_at") if key in info}


def collect(backend, session, area, directory, requested, *, running=False):
    model = effort = None
    source = ""
    usage = {}

    def native(row):
        nonlocal model, effort, source
        if backend == "codex" and row.get("type") == "turn_context":
            data = row.get("payload")
            if isinstance(data, dict) and (name := reported(data.get("model"))):
                model, effort, source = name, reported(data.get("effort")), "session"
        elif backend == "claude":
            data = row.get("message")
            if not row.get("isSidechain") and isinstance(data, dict) and data.get("role") == "assistant":
                if (name := reported(data.get("model"))) and not name.startswith("<"):
                    model, source = name, "session"

    def runner(row):
        nonlocal model, effort, source, usage
        if backend == "codex":
            if row.get("type") == "turn.completed":
                usage = counters(row.get("usage"))
        elif backend == "claude" and (row.get("type") == "result" or "structured_output" in row):
            usage = counters(row.get("usage"))
            models = row.get("modelUsage")
            if not model and isinstance(models, dict) and len(models) == 1 and (name := reported(next(iter(models)))):
                model, source = name, "cli"
        elif backend == "antigravity":
            init, result = row.get("init"), row.get("result")
            if row.get("event") == "init" and isinstance(init, dict) and (name := reported(init.get("model"))):
                model, source = name, "cli"
                effort = reported(init.get("effort")) or reported(init.get("thinking_level"))
            if row.get("event") == "result" and isinstance(result, dict):
                usage = counters(result.get("usage"))

    if directory and directory.is_dir():
        # The opening frame carries selection metadata. The tail carries
        # the final usage, or the most recent assistant or turn context.
        readers = {"native": native, "runner": runner} if backend in ("codex", "claude") else {"runner": runner}
        for origin, observe in readers.items():
            for from_start in (True, False):
                try:
                    transcript.read(backend, session, area, directory, source=origin, observe=observe,
                                    from_start=from_start, running=running)
                except (OSError, ValueError, TypeError, KeyError):
                    pass

    result = {"usage": usage}
    if name := reported(requested):
        result["requested_model"] = name
    if model:
        result["model"] = {"value": model, "source": source}
    if effort:
        result["effort"] = {"value": effort, "source": source}
    elif backend == "antigravity" and model and (match := AGY_TIER.search(model)):
        result["effort"] = {"value": match[1], "source": "model_tier"}
    return result
