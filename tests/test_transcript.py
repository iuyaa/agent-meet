import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import transcript
import timeline
import telemetry


SESSION = "12345678-1234-4321-8abc-123456781234"


def encode(row):
    return json.dumps(row, ensure_ascii=False).encode() + b"\n"


def codex_message(text):
    return {"type": "response_item", "payload": {
        "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}],
    }}


def claude_message(text):
    return {"type": "assistant", "sessionId": SESSION, "message": {
        "role": "assistant", "content": [{"type": "text", "text": text}],
    }}


def agy_message(text, step):
    return {"type": "PLANNER_RESPONSE", "step_index": step, "content": text}


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.area = self.root / "task"
        self.run = self.area / "run"
        self.run.mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {
            "CODEX_HOME": str(self.root / "codex"), "CLAUDE_CONFIG_DIR": str(self.root / "claude"),
            "GEMINI_HOME": str(self.root / "gemini"),
        })
        patch.start()
        self.addCleanup(patch.stop)
        transcript.LOOKUPS.clear()
        self.addCleanup(transcript.LOOKUPS.clear)

    def native_files(self):
        return (
            ("codex", self.root / "codex/sessions/2026/12/03" / f"rollout-date-{SESSION}.jsonl",
             {"type": "session_meta", "payload": {"id": SESSION}},
             codex_message),
            ("claude", self.root / "claude/projects/项目" / f"{SESSION}.jsonl", {},
             claude_message),
            ("antigravity", self.root / f"gemini/antigravity-cli/brain/{SESSION}/.system_generated/logs/transcript_full.jsonl", {},
             None),
        )

    def test_codex_metadata_uses_the_current_attempt_and_reported_token_counts(self):
        _, native, header, _ = self.native_files()[0]
        native.parent.mkdir(parents=True)
        native.write_bytes(encode(header) + encode({
            "type": "turn_context", "payload": {"model": "older-model", "effort": "low"},
        }))
        with transcript.capture(self.run, "codex", {"native_session_id": SESSION}, fresh=False):
            previous = telemetry.collect("codex", SESSION, self.area, self.run, "requested-model", running=True)
            self.assertNotIn("model", previous)
            self.assertNotIn("effort", previous)
            with native.open("ab") as stream:
                stream.write(encode({"type": "turn_context", "payload": {"model": "current-model", "effort": "high"}}))
            (self.run / "turn-001.result.json").write_bytes(encode({
                "type": "turn.completed", "usage": {"input_tokens": 19, "output_tokens": 0, "cached_input_tokens": 7},
            }))
        result = telemetry.collect("codex", SESSION, self.area, self.run, "requested-model")
        self.assertEqual(result["model"], {"value": "current-model", "source": "session"})
        self.assertEqual(result["effort"], {"value": "high", "source": "session"})
        self.assertEqual(result["usage"], {"input": 19, "output": 0, "cached": 7})

    def test_antigravity_reports_model_tier_and_final_usage_separately(self):
        path = self.run / "turn-001.result.json"
        path.write_bytes(encode({"event": "init", "init": {"model": "gemini-4-carbon-medium"}})
                         + encode({"event": "step_update", "step_update": {"usage": {"thinking_tokens": 100}}})
                         + encode({"event": "result", "result": {"usage": {"thinking_tokens": 8, "cache_read_tokens": 2}}}))
        result = telemetry.collect("antigravity", SESSION, self.area, self.run, None)
        self.assertEqual(result["model"], {"value": "gemini-4-carbon-medium", "source": "cli"})
        self.assertEqual(result["effort"], {"value": "medium", "source": "model_tier"})
        self.assertEqual(result["usage"], {"reasoning": 8, "cached": 2})

    def test_all_three_read_the_bound_session_and_keep_the_attempt_range(self):
        for backend, file, header, make_message in self.native_files():
            with self.subTest(backend=backend):
                info = {"native_session_id": SESSION}
                old, current, later = (
                    [make_message(text) for text in ("以前的记录", "本次的进展", "下一次调用")] if make_message
                    else [agy_message(text, step) for step, text in enumerate(("以前的记录", "本次的进展", "下一次调用"))]
                )
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(encode(header) + encode(old))
                with transcript.capture(self.run, backend, info, fresh=False):
                    first = transcript.read(backend, SESSION, self.area, self.run, running=True)
                    self.assertEqual(first["rows"], [])
                    with file.open("ab") as stream:
                        stream.write(encode(current)[:-1])
                    options = {"after": first["after"], "cursor": first["cursor"], "running": True}
                    partial = transcript.read(backend, SESSION, self.area, self.run, **options)
                    self.assertEqual(partial["rows"], [])
                    with file.open("ab") as stream:
                        stream.write(b"\n")
                    delta = transcript.read(backend, SESSION, self.area, self.run, **options)
                    self.assertTrue(delta["incremental"])
                    self.assertEqual([b["text"] for row in delta["rows"] for b in row["blocks"]], ["本次的进展"])
                with file.open("ab") as stream:
                    stream.write(encode(later))
                completed = transcript.read(backend, SESSION, self.area, self.run)
                self.assertEqual(len(completed["rows"]), 1)
                self.assertEqual(completed["rows"][0]["blocks"][0]["text"], "本次的进展")
                history = transcript.read(backend, SESSION, self.area, self.run, history=True)
                self.assertEqual([b["text"] for row in history["rows"] for b in row["blocks"]],
                                 ["以前的记录", "本次的进展", "下一次调用"])

    def test_uses_cli_fallback_and_omits_raw_tool_payloads(self):
        output = self.run / "turn-001.result.json"
        results = (
            ("codex", {"type": "item.started", "item": {
                "type": "command_execution", "command": "PRIVATE_ARG", "aggregated_output": "PRIVATE_OUTPUT",
            }}, "command_execution"),
            ("claude", {"structured_output": {"summary": "finished", "other": "PRIVATE_OUTPUT"}}, "finished"),
            ("antigravity", {"event": "step_update", "step_update": {
                "tool_name": "run_command", "state": "ACTIVE", "output": "PRIVATE_OUTPUT",
            }}, "run_command"),
        )
        for backend, record, fragment in results:
            with self.subTest(backend=backend):
                output.write_bytes(encode(record).rstrip(b"\n"))
                data = transcript.read(backend, SESSION, self.area, self.run)
                self.assertEqual(data["source"], "runner")
                self.assertIn(fragment, json.dumps(data))
                self.assertNotIn("PRIVATE_", json.dumps(data))

    def test_rewritten_native_export_does_not_include_older_messages_in_current_attempt(self):
        backend, file, _, _ = self.native_files()[2]
        file.parent.mkdir(parents=True)
        file.write_bytes(encode(agy_message("old", 0)))
        info = {"native_session_id": SESSION}
        with transcript.capture(self.run, backend, info, fresh=False):
            file.write_bytes(encode(agy_message("rewritten history", 0)) + encode(agy_message("new", 1)))
            (self.run / "turn-001.result.json").write_bytes(encode({
                "event": "step_update", "step_update": {"tool_name": "run_command", "state": "ACTIVE"},
            }))
            page = transcript.read(backend, SESSION, self.area, self.run, running=True)
        self.assertEqual(page["source"], "runner")
        self.assertNotIn("rewritten history", json.dumps(page))
        history = transcript.read(backend, SESSION, self.area, self.run, history=True)
        self.assertEqual(len(history["rows"]), 2)

    def test_interrupted_attempt_does_not_follow_later_native_activity(self):
        backend, file, _, make_message = self.native_files()[1]
        file.parent.mkdir(parents=True)
        file.write_bytes(encode(make_message("earlier")))
        saved = {"start": transcript.position(file), "fresh": False}
        (self.run / "transcript-range.json").write_text(json.dumps(saved))
        with file.open("ab") as stream:
            stream.write(encode(make_message("activity after the runner crashed")))
        result = transcript.read(backend, SESSION, self.area, self.run, running=True)
        self.assertIsNone(result)

    def test_pages_long_history_backwards_without_dropping_entries(self):
        output = self.root / "session.jsonl"
        output.write_bytes(b"".join(encode(claude_message(f"Message {index}")) for index in range(220)))
        cursor = transcript.page(output, "claude", origin="native", closed=True)
        seen = [r["blocks"][0]["text"] for r in cursor["rows"]]
        while cursor["before"] is not None:
            cursor = transcript.page(output, "claude", origin="native", before=cursor["before"],
                                     cursor=cursor["cursor"], closed=True)
            seen[:0] = [r["blocks"][0]["text"] for r in cursor["rows"]]
        self.assertEqual(seen, [f"Message {index}" for index in range(220)])

    def test_agy_updates_the_record_for_the_same_step(self):
        output = self.root / "agy.jsonl"
        output.write_bytes(encode(agy_message("draft", 1)) + encode(agy_message("complete", 1)))
        data = transcript.page(output, "antigravity", origin="native")
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["rows"][0]["id"], "step-1")
        self.assertEqual(data["rows"][0]["blocks"][0]["text"], "complete")

    def test_agy_runtime_output_deltas_keep_the_step_identity_across_polls(self):
        output = self.run / "turn-001.result.json"
        def delta(text):
            return encode({"event": "step_update", "step_update": {
                "step_type": "agent_response", "state": "ACTIVE", "step_index": 7, "text_delta": text,
            }})
        output.write_bytes(delta("正在") + delta(" 检查"))
        first = transcript.read("antigravity", SESSION, self.area, self.run, running=True)
        self.assertEqual(first["rows"][0]["blocks"][0]["text"], "正在 检查")
        with output.open("ab") as stream:
            stream.write(delta(" 文件"))
        page = transcript.read("antigravity", SESSION, self.area, self.run,
                               after=first["after"], cursor=first["cursor"], running=True)
        self.assertEqual(page["rows"][0]["id"], first["rows"][0]["id"])
        self.assertEqual(page["rows"][0]["blocks"][0]["text"], " 文件")

    def test_codex_timeline_replays_one_tool_card_across_start_and_failure(self):
        output = self.run / "turn-001.result.json"

        def command(event, **extra):
            return encode({"type": event, "item": {
                "id": "item_1", "type": "command_execution", "command": "PRIVATE_COMMAND", **extra,
            }})

        output.write_bytes(command("item.started") + command("item.updated"))
        first = timeline.read("codex", SESSION, self.area, self.run, running=True)
        self.assertEqual(first["steps"], 1)
        self.assertEqual(first["rows"][0]["blocks"][0]["status"], "started")
        with output.open("ab") as stream:
            stream.write(command("item.completed", exit_code=3, aggregated_output="x" * transcript.PAGE_BYTES))
            stream.write(command("item.updated"))
        delta = timeline.read("codex", SESSION, self.area, self.run, after=first["after"], cursor=first["cursor"])
        self.assertTrue(delta["incremental"])
        self.assertEqual(len(delta["rows"]), 1)
        self.assertEqual(delta["rows"][0]["id"], first["rows"][0]["id"])
        self.assertEqual(delta["rows"][0]["position"], first["rows"][0]["position"])
        self.assertEqual(delta["rows"][0]["blocks"][0], {
            "kind": "tool", "name": "command_execution", "status": "failed", "exit_code": 3, "command_details": True,
        })
        self.assertNotIn("PRIVATE_COMMAND", json.dumps(delta))
        details = timeline.command_details("codex", SESSION, self.run, delta["rows"][0]["id"])
        self.assertEqual(details["command"], {"text": "PRIVATE_COMMAND", "truncated": False})
        self.assertEqual(details["output"], {"text": "x" * timeline.DETAIL_LIMIT, "truncated": True})
        # The old v0.20.0 index has a saved cursor but no detail references.
        with sqlite3.connect(self.run / "timeline.sqlite") as conn:
            block = dict(delta["rows"][0]["blocks"][0])
            block.pop("command_details")
            conn.execute("UPDATE step SET block=?", (json.dumps(block),))
            conn.execute("PRAGMA user_version=0")
        backfilled = timeline.read("codex", SESSION, self.area, self.run,
                                   after=delta["after"], cursor=delta["cursor"])
        self.assertFalse(backfilled["incremental"])
        self.assertTrue(backfilled["rows"][0]["blocks"][0]["command_details"])
        for _ in range(3):
            if backfilled["closed"]:
                break
            backfilled = timeline.read("codex", SESSION, self.area, self.run,
                                       after=backfilled["after"], cursor=backfilled["cursor"])
        self.assertTrue(backfilled["closed"])
        self.assertEqual(timeline.command_details("codex", SESSION, self.run, delta["rows"][0]["id"]), details)
        backfilled = timeline.read("codex", SESSION, self.area, self.run)
        output.unlink()
        reloaded = timeline.read("codex", SESSION, self.area, self.run)
        self.assertEqual(reloaded["rows"], backfilled["rows"])
        self.assertEqual(timeline.command_details("codex", SESSION, self.run, delta["rows"][0]["id"]), {})
        self.assertTrue(reloaded["closed"])

    def test_forward_reader_keeps_records_that_cross_a_page_boundary(self):
        output = self.root / "session.jsonl"
        payload = [claude_message("Message " + str(index)) for index in range(5)]
        output.write_bytes(b"".join(encode(record) for record in payload))
        with mock.patch.object(transcript, "PAGE_BYTES", 240):
            offset = cursor = None
            seen = []
            for _ in payload:
                data = transcript.page(output, "claude", origin="native", after=offset, cursor=cursor,
                                       from_start=True, closed=True)
                seen.extend(row["blocks"][0]["text"] for row in data["rows"])
                offset, cursor = data["after"], data["cursor"]
                if offset == data["page_end"]:
                    break
        self.assertEqual(seen, [f"Message {index}" for index in range(5)])

    def test_claude_timeline_merges_native_tool_result_with_tool_use(self):
        _, file, _, _ = self.native_files()[1]
        file.parent.mkdir(parents=True)
        file.write_bytes(encode(claude_message("older history")))
        use = {"message": {"role": "assistant", "content": [{
            "type": "tool_use", "name": "Read", "id": "toolu_test", "input": {"file_path": "PRIVATE_PATH"},
        }]}}
        result = {"message": {"role": "user", "content": [{
            "type": "tool_result", "tool_use_id": "toolu_test", "content": "PRIVATE_RESULT",
        }]}}
        with transcript.capture(self.run, "claude", {"native_session_id": SESSION}, fresh=False):
            with file.open("ab") as stream:
                stream.write(encode(use))
            first = timeline.read("claude", SESSION, self.area, self.run, running=True)
            self.assertEqual(first["rows"][0]["blocks"][0]["status"], "started")
            with file.open("ab") as stream:
                stream.write(encode(result))
            second = timeline.read("claude", SESSION, self.area, self.run, running=True,
                                   after=first["after"], cursor=first["cursor"])
        self.assertEqual(second["steps"], 1)
        self.assertEqual(second["rows"][0]["id"], first["rows"][0]["id"])
        self.assertEqual(second["rows"][0]["blocks"][0]["name"], "Read")
        self.assertEqual(second["rows"][0]["blocks"][0]["status"], "finished")
        self.assertNotIn("PRIVATE_", json.dumps(second))
        self.assertEqual(timeline.command_details("claude", SESSION, self.run, second["rows"][0]["id"]), {})

    def test_claude_bash_reads_command_and_separate_output_streams(self):
        _, file, _, _ = self.native_files()[1]
        file.parent.mkdir(parents=True)
        file.write_bytes(b"")
        with transcript.capture(self.run, "claude", {"native_session_id": SESSION}, fresh=False):
            with file.open("ab") as stream:
                stream.write(encode({"message": {"role": "assistant", "content": [
                    {"type": "tool_use", "name": "Bash", "id": "shell-call", "input": {"command": "printf hello"}},
                ]}}))
                stream.write(encode({"message": {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "shell-call", "is_error": True, "content": "unused"},
                ]}, "toolUseResult": {"stdout": "hello", "stderr": "failed\n"}}))
            page = timeline.read("claude", SESSION, self.area, self.run, running=True)
        self.assertEqual(len(page["rows"]), 1)
        self.assertNotIn("printf", json.dumps(page))
        data = timeline.command_details("claude", SESSION, self.run, page["rows"][0]["id"])
        self.assertEqual(data["command"]["text"], "printf hello")
        self.assertEqual(data["stdout"]["text"], "hello")
        self.assertEqual(data["stderr"]["text"], "failed\n")

    def test_agy_timeline_replays_tool_and_accumulated_text_by_sequence(self):
        output = self.run / "turn-001.result.json"

        def update(index, state, **extra):
            return encode({"event": "step_update", "step_update": {"step_index": index, "state": state, **extra}})

        output.write_bytes(update(1, "ACTIVE", tool_name="run_command", tool_args={"CommandLine": "git status"}) +
                           update(2, "ACTIVE", step_type="agent_response", text_delta="开始"))
        first = timeline.read("antigravity", SESSION, self.area, self.run, running=True)
        with output.open("ab") as stream:
            stream.write(update(1, "DONE", step_type="tool", result={"stdout": "clean", "exit_code": 0}))
            stream.write(update(2, "DONE", step_type="agent_response", text_delta="完成"))
            stream.write(update(3, "ACTIVE", tool_name="view_file"))
        second = timeline.read("antigravity", SESSION, self.area, self.run, after=first["after"], cursor=first["cursor"])
        first_tool, text, unfinished_tool = [row["blocks"][0] for row in second["rows"]]
        self.assertEqual(first_tool["status"], "finished")
        self.assertEqual(text["text"], "开始完成")
        self.assertEqual(unfinished_tool["status"], "unreported")
        self.assertEqual(second["steps"], 2)
        data = timeline.command_details("antigravity", SESSION, self.run, second["rows"][0]["id"])
        self.assertEqual(data["command"]["text"], "git status")
        self.assertEqual(data["stdout"]["text"], "clean")
        repeat = timeline.read("antigravity", SESSION, self.area, self.run,
                               after=second["after"], cursor=second["cursor"])
        self.assertEqual(repeat["rows"], [])
