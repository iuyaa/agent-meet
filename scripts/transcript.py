"""Read-only session history and bounded, per-attempt transcript slices."""

from collections import OrderedDict
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid

import adapters
import peer


PAGE_BYTES = 256 * 1024
MAX_FRAME_BYTES = 1024 * 1024
TEXT_LIMIT = 6000
COMMAND_TOOLS = {"command_execution", "Bash", "run_command", "run_shell_command"}
LOOKUPS = OrderedDict()
TOOL_NAME = re.compile(r"[a-zA-Z0-9_.:-]{1,70}\Z")
PAGE_ROWS = 80
TASK_PROMPTS = (
    "You are the implementation worker for the original host's task.",
    "You are the authorized host/operations worker for the original host's task.",
)


def child_dirs(path):
    if path.is_dir() and path.resolve() == path:
        for child in path.iterdir():
            if child.is_dir() and child.resolve() == child:
                yield child


def sources(backend, session):
    home = Path.home()
    if backend == "codex":
        root = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser().resolve()
        for directory, depth in (("sessions", "*/*/*/"), ("sessions", ""), ("archived_sessions", "")):
            for file in (root / directory).glob(depth + "rollout-*-" + session + ".jsonl"):
                yield root, file
    elif backend == "claude":
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser().resolve() / "projects"
        for project in child_dirs(root):
            yield root, project / (session + ".jsonl")
    elif backend == "antigravity":
        default = Path(os.environ.get("GEMINI_HOME") or home / ".gemini").expanduser().resolve()
        profiles = (home / ".cc-switch" / "agy").resolve()
        roots = [default / name / "brain" for name in ("antigravity-cli", "antigravity", "antigravity-ide", "antigravity-acp")]
        roots.extend(profile / "antigravity-cli" / "brain" for profile in child_dirs(profiles))
        for root in roots:
            yield root, root / session / ".system_generated" / "logs" / "transcript_full.jsonl"


def decode(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def native_source(backend, session):
    try:
        if str(uuid.UUID(session)) != session:
            return None
    except (TypeError, ValueError, AttributeError):
        return None
    key = (backend, session)
    now = time.monotonic()
    cached = LOOKUPS.pop(key, None)
    if cached:
        path, retry_at = cached
        try:
            if (path and path.is_file() and path.resolve() == path) or (path is None and now < retry_at):
                LOOKUPS[key] = cached
                return path
        except (OSError, RuntimeError):
            pass
    path = None
    try:
        for root, candidate in sources(backend, session):
            if not candidate.is_file() or candidate.resolve() != candidate or root not in candidate.parents:
                continue
            if backend == "codex":
                with candidate.open("rb") as handle:
                    header = decode(handle.readline(PAGE_BYTES))
                meta = header.get("payload")
                if header.get("type") != "session_meta" or not isinstance(meta, dict) or meta.get("id") != session:
                    continue
            path = candidate
            break
    except (OSError, RuntimeError):
        pass
    LOOKUPS[key] = (path, now + 3)
    if len(LOOKUPS) > 128:
        LOOKUPS.popitem(last=False)
    return path


def marker(handle, offset):
    start = max(0, offset - 128)
    handle.seek(start)
    return hashlib.sha256(handle.read(offset - start)).hexdigest()[:16]


def position(path):
    if not path:
        return None
    with path.open("rb") as handle:
        info = os.fstat(handle.fileno())
        return {"device": info.st_dev, "inode": info.st_ino, "offset": info.st_size,
                "mark": marker(handle, info.st_size)}


def checkpoint(file, value):
    try:
        peer.write_json(file, value)
    except OSError:
        pass


@contextmanager
def capture(directory, backend, info, fresh):
    with ExitStack() as locks:
        try:
            locks.enter_context(peer.participant_lock(directory / "transcript-live"))
        except (OSError, peer.AlreadyRunning):
            yield
            return
        file = directory / "transcript-range.json"
        session = info["native_session_id"]
        try:
            start = None if fresh else position(native_source(backend, session))
        except OSError:
            start = None
        value = {"fresh": fresh, "start": start}
        checkpoint(file, value)
        try:
            yield
        finally:
            try:
                end = position(native_source(backend, info["native_session_id"]))
            except OSError:
                end = None
            checkpoint(file, {**value, "end": end})


def capture_active(directory):
    try:
        with peer.participant_lock(directory / "transcript-live"):
            return False
    except peer.AlreadyRunning:
        return True
    except OSError:
        return False


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part["text"][:TEXT_LIMIT] for part in content[:16] if isinstance(part, dict)
                         and part.get("type") in ("text", "output_text", "input_text") and isinstance(part.get("text"), str))
    return ""


def message(role, content):
    if role not in ("user", "assistant"):
        return []
    text = text_of(content).strip()
    if not text:
        return []
    if role == "user" and (text.startswith(("<environment_context>", *TASK_PROMPTS)) or
                           text.startswith("Return ONLY one JSON object matching this schema") and
                           any(prompt in text[:2000] for prompt in TASK_PROMPTS)):
        return []
    if role == "assistant" and text.startswith("{"):
        output = decode(text)
        if output.get("status") in ("ready_for_review", "blocked") and isinstance(output.get("summary"), str):
            text = output["summary"].strip()
    return [{"kind": role, "text": text[:TEXT_LIMIT], "truncated": len(text) > TEXT_LIMIT}] if text else []


def tool_call_key(call):
    if isinstance(call, str) and 0 < len(call) <= 256:
        return hashlib.sha256(call.encode("utf-8", errors="replace")).hexdigest()[:24]
    return None


def tool(name=None, *, status="", call=None):
    block = {"kind": "tool", "name": name if isinstance(name, str) and TOOL_NAME.fullmatch(name) else "", "status": status}
    if key := tool_call_key(call):
        block["call"] = key
    return [block]


def shell_fields(record, *, combined="output"):
    fields = {key: record[key] for key in ("stdout", "stderr") if isinstance(record.get(key), str)}
    if not fields and isinstance(record.get(combined), str):
        fields["output"] = record[combined]
    return fields


def command_fields(backend, origin, row, call):
    if backend == "codex" and origin == "runner":
        item = row.get("item")
        if not isinstance(item, dict) or item.get("type") != "command_execution":
            return {}
        fields = shell_fields(item, combined="aggregated_output")
        if isinstance(item.get("command"), str):
            fields["command"] = item["command"]
        return fields
    if backend == "claude" and origin == "native" and call:
        msg = row.get("message")
        parts = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(parts, list):
            return {}
        results = [p for p in parts if isinstance(p, dict) and p.get("type") == "tool_result"]
        for part in parts:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == "Bash" and tool_call_key(part.get("id")) == call:
                params = part.get("input")
                if isinstance(params, dict) and isinstance(params.get("command"), str):
                    return {"command": params["command"]}
            if part.get("type") == "tool_result" and tool_call_key(part.get("tool_use_id")) == call:
                result = row.get("toolUseResult")
                if len(results) == 1 and isinstance(result, dict) and (fields := shell_fields(result)):
                    return fields
                content = part.get("content")
                if isinstance(content, str):
                    return {"output": content}
                if isinstance(content, list):
                    texts = [p["text"] for p in content if isinstance(p, dict) and
                             p.get("type") == "text" and isinstance(p.get("text"), str)]
                    if texts:
                        return {"output": "\n".join(texts)}
        return {}
    if backend == "antigravity" and origin == "runner":
        step = row.get("step_update")
        if not isinstance(step, dict) or step.get("tool_name") not in (None, "", "run_command", "run_shell_command"):
            return {}
        fields = shell_fields(step)
        result = step.get("result", step.get("output"))
        if isinstance(result, dict):
            fields.update(shell_fields(result))
        elif isinstance(result, str) and not fields:
            fields["output"] = result
        command = step.get("command")
        if not isinstance(command, str):
            for key in ("tool_args", "args", "input"):
                params = step.get(key)
                if isinstance(params, dict):
                    command = params.get("CommandLine", params.get("command"))
                    if isinstance(command, str):
                        break
        if isinstance(command, str):
            fields["command"] = command
        return fields
    return {}


def codex(row):
    payload = row.get("payload")
    if row.get("type") == "response_item" and isinstance(payload, dict):
        kind = payload.get("type")
        if kind == "message":
            return message(payload.get("role"), payload.get("content"))
        if kind in ("function_call", "custom_tool_call"):
            return tool(payload.get("name"))
        if kind == "web_search_call":
            return tool("web_search")
        if kind == "local_shell_call":
            return tool("command")
    if row.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") == "item_completed":
        item = payload.get("item")
        if isinstance(item, dict) and item.get("type") in ("FileChange", "file_change"):
            return tool("file_change", status="failed" if item.get("status") == "failed" else "finished")
    return []


def claude(row):
    msg = row.get("message")
    if not isinstance(msg, dict) or row.get("isMeta") or row.get("isSidechain"):
        return []
    role = msg.get("role")
    content = msg.get("content")
    if not isinstance(content, list):
        return message(role, content)
    blocks = []
    for part in content[:16]:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "tool_use" and role == "assistant":
            blocks.extend(tool(part.get("name"), status="started", call=part.get("id")))
        elif kind == "tool_result" and role == "user":
            blocks.extend(tool(status="failed" if part.get("is_error") else "finished", call=part.get("tool_use_id")))
        elif kind == "text":
            blocks.extend(message(role, part.get("text")))
    return blocks


def antigravity(row):
    kind = row.get("type")
    if kind == "USER_INPUT":
        text = text_of(row.get("content"))
        if "<USER_REQUEST>" in text and "</USER_REQUEST>" in text:
            text = text.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0]
        return message("user", text)
    if kind == "PLANNER_RESPONSE" or row.get("source") == "MODEL":
        blocks = message("assistant", row.get("content"))
        calls = row.get("tool_calls")
        if isinstance(calls, list):
            for call in calls[:15]:
                if isinstance(call, dict):
                    function = call.get("function")
                    blocks.extend(tool(call.get("name") or (function.get("name") if isinstance(function, dict) else None)))
        return blocks
    if kind in ("ERROR_MESSAGE", "GENERIC"):
        return tool(status="failed" if kind == "ERROR_MESSAGE" or row.get("error") else "finished")
    return []


NATIVE = {"codex": codex, "claude": claude, "antigravity": antigravity}


def runner(backend, row):
    if backend == "codex":
        item = row.get("item")
        kind = row.get("type")
        if not isinstance(item, dict) or kind not in ("item.started", "item.updated", "item.completed"):
            return []
        item_type = item.get("type")
        if item_type == "agent_message" and kind == "item.completed":
            return message("assistant", item.get("text"))
        if item_type in ("command_execution", "file_change", "mcp_tool_call", "web_search"):
            failed = item.get("status") == "failed" or isinstance(item.get("exit_code"), int) and item["exit_code"] != 0
            terminal = kind == "item.completed" or item.get("status") in ("completed", "failed")
            stage = ("failed" if failed else "finished") if terminal else "started"
            blocks = tool(item_type, status=stage, call=item.get("id"))
            if terminal and type(item.get("exit_code")) is int:
                blocks[0]["exit_code"] = item["exit_code"]
            return blocks
    elif backend == "claude" and not row.get("is_error"):
        output = row.get("structured_output")
        if isinstance(output, dict):
            return message("assistant", output.get("summary"))
    elif backend == "antigravity":
        if row.get("event") == "step_update":
            step = row.get("step_update")
            if isinstance(step, dict) and step.get("state") in ("ACTIVE", "DONE", "ERROR", "FAILED"):
                index = step.get("step_index")
                state = step["state"]
                name = step.get("tool_name")
                # A terminal update can omit the name. The timeline will accept
                # unnamed updates only when that tool step was already observed.
                if name or type(index) is int and state != "ACTIVE" and step.get("step_type") not in ("agent_response", "agent_thought"):
                    call = f"step:{index}" if type(index) is int and index >= 0 else None
                    stage = {"ACTIVE": "started", "DONE": "finished", "ERROR": "failed", "FAILED": "failed"}[state]
                    blocks = tool(name, status=stage, call=call)
                    result = step.get("result")
                    code = step.get("exit_code", result.get("exit_code") if isinstance(result, dict) else None)
                    if stage != "started" and type(code) is int and name in (None, "", "run_command", "run_shell_command"):
                        blocks[0]["exit_code"] = code
                        if code:
                            blocks[0]["status"] = "failed"
                    if not name:
                        blocks[0]["update_only"] = True
                    return blocks
                delta = step.get("text_delta")
                if step.get("step_type") == "agent_response" and isinstance(delta, str) and delta:
                    return [{"kind": "output_delta", "text": delta[-TEXT_LIMIT:], "truncated": len(delta) > TEXT_LIMIT}]
        if row.get("event") == "result":
            result = row.get("result")
            if isinstance(result, dict) and result.get("status") == "SUCCESS":
                return message("assistant", result.get("response"))
    return []


def matches(handle, info, bound):
    return (info.st_dev == bound.get("device") and info.st_ino == bound.get("inode") and
            0 <= bound["offset"] <= info.st_size and marker(handle, bound["offset"]) == bound.get("mark"))


def page(path, backend, *, origin, bounds=None, after=None, before=None, cursor=None, closed=False,
         session=None, from_start=False, observe=None):
    """Read a bounded window. The boundary hash detects in-place export rewrites."""
    with path.open("rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None
        start, end = 0, info.st_size
        if bounds is not None:
            lower, upper = bounds
            if lower is not None:
                if not matches(handle, info, lower):
                    return None
                start = lower["offset"]
            if upper is not None:
                if not matches(handle, info, upper):
                    return None
                end = upper["offset"]
        if start > end:
            return None
        key = hashlib.sha256(os.fsencode(path) + f":{info.st_dev}:{info.st_ino}:{start}:{origin}".encode()).hexdigest()[:24]
        if after is not None and (not start <= after <= end or cursor != key + marker(handle, after)):
            after = None
        if before is not None:
            if not start <= before <= end or not cursor or not cursor.startswith(key):
                before = None
            else:
                end = before
        offset = after if after is not None else start if from_start else max(start, end - PAGE_BYTES)
        handle.seek(max(0, offset - 1))
        aligned = offset == start or handle.read(1) == b"\n"
        handle.seek(offset)
        data = handle.read(min(end - offset, PAGE_BYTES))
        first = offset
        if not aligned:
            tail = data.find(b"\n") + 1
            if not tail:
                tail = len(data)
            data = data[tail:]
            offset += tail
        window_start = offset
        if from_start and len(data) == PAGE_BYTES and b"\n" not in data and offset + len(data) < end:
            remaining = min(MAX_FRAME_BYTES - len(data), end - offset - len(data))
            data += handle.readline(remaining)
        first = offset if data else first
        rows = OrderedDict()
        for raw in data.splitlines(keepends=True):
            if not raw.endswith(b"\n") and not (closed and offset + len(raw) == end and before is None):
                if offset == window_start and len(data) >= PAGE_BYTES and offset + len(data) < end:
                    offset += len(raw)
                break
            value = decode(raw)
            if session and value.get("sessionId") not in (None, session):
                blocks = []
            elif observe:
                observe(value)
                blocks = []
            else:
                blocks = NATIVE[backend](value) if origin == "native" else runner(backend, value)
            if blocks:
                if from_start:
                    for block in blocks:
                        if block["kind"] == "tool":
                            fields = command_fields(backend, origin, value, block.get("call"))
                            if fields:
                                frame = [offset, len(raw), hashlib.sha256(raw).hexdigest(), block.get("call")]
                                block["command_refs"] = dict.fromkeys(fields, frame)
                idx = value.get("step_index")
                delta = blocks[0]["kind"] == "output_delta"
                if delta:
                    idx = value["step_update"].get("step_index")
                row_id = ("step-" + str(idx) if backend == "antigravity" and (origin == "native" or delta) and
                          type(idx) is int and idx >= 0 else "row-" + str(offset))
                if row_id not in rows and len(rows) == PAGE_ROWS:
                    if after is not None or from_start:
                        break
                    rows.popitem(last=False)
                    first = next(iter(rows.values()), (offset, None))[0]
                prior_offset, prior = rows.get(row_id, (offset, None))
                if delta and prior:
                    last = prior["blocks"][0]
                    text = last["text"] + blocks[0]["text"]
                    blocks[0].update(text=text[-TEXT_LIMIT:],
                                     truncated=last["truncated"] or blocks[0]["truncated"] or len(text) > TEXT_LIMIT)
                rows[row_id] = (prior_offset, {"id": row_id, "blocks": blocks})
            offset += len(raw)
        return {"source": origin, "rows": [row for _, row in rows.values()], "after": offset,
                "before": first if first > start else None, "cursor": key + marker(handle, offset),
                "incremental": after is not None or before is not None,
                "page_end": end, "closed": closed}


def read(backend, session, area, directory, *, history=False, after=None, before=None, cursor=None,
         running=False, source=None, from_start=False, observe=None):
    if backend not in NATIVE:
        return None
    from_path = directory / "turn-001.result.json" if directory else None
    meta = {}
    if directory:
        try:
            meta = decode((directory / "transcript-range.json").read_bytes())
        except OSError:
            pass
    if not session and from_path:
        started = getattr(adapters.get(backend), "started_session", None)
        if started:
            session = started(from_path, area, {"task_mode": True})
    live = running and bool(meta) and "end" not in meta and capture_active(directory)
    options = {"after": after, "before": before, "cursor": cursor, "from_start": from_start, "observe": observe}
    native_page = None
    try:
        native = native_source(backend, session) if source != "runner" else None
        if native and history:
            return page(native, backend, origin="native", closed=not running, session=session, **options)
        if native and (meta.get("fresh") or meta.get("start")):
            if live or meta.get("end"):
                native_page = page(native, backend, origin="native", bounds=(meta.get("start"), meta.get("end")),
                                   closed=not live, session=session, **options)
                if native_page and (native_page["rows"] or native_page["incremental"]):
                    return native_page
    except (OSError, TypeError, KeyError):
        pass
    if not history and from_path and source != "native":
        try:
            runner_page = page(from_path, backend, origin="runner",
                               closed=not running or bool(meta) and not live, **options)
            if runner_page and (runner_page["rows"] or runner_page["incremental"] or native_page is None):
                return runner_page
        except OSError:
            pass
    return native_page
