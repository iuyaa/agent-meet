"""Persist the latest renderable state of each step in a task attempt."""

from contextlib import closing
import hashlib
import json
import os
import sqlite3

import transcript


SCHEMA = """
CREATE TABLE IF NOT EXISTS step (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL UNIQUE,
    seq INTEGER NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    block TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feed (
    source TEXT PRIMARY KEY,
    offset INTEGER NOT NULL,
    cursor TEXT NOT NULL,
    resets INTEGER NOT NULL
);
"""
PAGE_ROWS = 80
DETAIL_LIMIT = 24000
TERMINAL_TOOL = {"finished", "failed", "unreported"}


def write_step(conn, key, block, seq, previous):
    seq += 1
    encoded = json.dumps(block, ensure_ascii=False)
    if previous:
        conn.execute("UPDATE step SET seq=?, block=? WHERE id=?", (seq, encoded, key))
    else:
        conn.execute("INSERT INTO step VALUES (?,?,?,?,?)", (key, seq, seq, block["kind"], encoded))
    return seq


def apply_block(conn, key, block, seq, incremental):
    previous = conn.execute("SELECT block FROM step WHERE id=?", (key,)).fetchone()
    prior = json.loads(previous[0]) if previous else None
    if block.pop("update_only", False) and not prior:
        return seq
    if prior and block["kind"] == "tool":
        previous_refs = prior.get("command_refs", {})
        incoming_refs = block.get("command_refs", {})
        if prior["status"] in TERMINAL_TOOL and block["status"] == "started":
            block = dict(prior)
            refs = {**incoming_refs, **previous_refs}
        else:
            refs = {**previous_refs, **incoming_refs}
            if "stdout" in incoming_refs or "stderr" in incoming_refs:
                refs.pop("output", None)
            elif "output" in incoming_refs:
                refs.pop("stdout", None)
                refs.pop("stderr", None)
            block["name"] = block["name"] or prior["name"]
        if refs:
            block["command_refs"] = refs
    if prior and block["kind"] == "output_delta" and incremental:
        text = prior["text"] + block["text"]
        block["text"] = text[-transcript.TEXT_LIMIT:]
        block["truncated"] = prior["truncated"] or block["truncated"] or len(text) > transcript.TEXT_LIMIT
    if block == prior:
        return seq
    return write_step(conn, key, block, seq, previous)


def consume(conn, source, backend, session, area, directory, running, seq):
    feed = conn.execute("SELECT offset, cursor, resets FROM feed WHERE source=?", (source,)).fetchone()
    page = transcript.read(backend, session, area, directory, source=source, from_start=True, running=running,
                           after=feed["offset"] if feed else None, cursor=feed["cursor"] if feed else None)
    if page is None:
        return seq, False, not running
    resets = feed["resets"] if feed else 0
    if feed and not page["incremental"]:
        # Rebuild a replaced input independently of the other source. The
        # public cursor changes so reconnecting clients replace their old cards.
        conn.execute("DELETE FROM step WHERE id GLOB ?", (source + ":*",))
        resets += 1
    for row in page["rows"]:
        for index, data in enumerate(row["blocks"]):
            block = dict(data)
            call = block.pop("call", None)
            key = f"{source}:tool:{call}" if call else f"{source}:{row['id']}:{index}"
            if backend == "claude" and source == "runner" and block["kind"] == "assistant":
                last = conn.execute("SELECT block FROM step WHERE kind='assistant' ORDER BY position DESC LIMIT 1").fetchone()
                if last and json.loads(last[0]) == block:
                    continue
            seq = apply_block(conn, key, block, seq, page["incremental"])
    position = (page["after"], page["cursor"], resets)
    if not feed or tuple(feed) != position:
        conn.execute("""INSERT INTO feed VALUES (?,?,?,?)
            ON CONFLICT(source) DO UPDATE SET offset=excluded.offset, cursor=excluded.cursor, resets=excluded.resets""",
                     (source, *position))
    return seq, True, page["closed"] and page["after"] == page["page_end"]


def public_block(encoded):
    block = json.loads(encoded)
    references = block.pop("command_refs", None)
    if block.get("kind") == "tool" and block["name"] in transcript.COMMAND_TOOLS and references:
        block["command_details"] = True
    return block


def snapshot(conn, latest, key, after, before, cursor, closed):
    forward = cursor == key and after is not None and 0 <= after <= latest
    older = cursor == key and before is not None and 0 < before <= latest
    if forward:
        rows = conn.execute("SELECT * FROM step WHERE seq>? ORDER BY seq LIMIT ?", (after, PAGE_ROWS)).fetchall()
        newest = rows[-1]["seq"] if rows else after
    else:
        rows = conn.execute("SELECT * FROM step WHERE position<? ORDER BY position DESC LIMIT ?",
                            (before if older else latest + 1, PAGE_ROWS)).fetchall()[::-1]
        newest = latest
    left = rows[0]["position"] if rows and not forward else None
    has_older = left and conn.execute("SELECT 1 FROM step WHERE position<? LIMIT 1", (left,)).fetchone()
    steps = conn.execute("SELECT count(*) FROM step WHERE kind='tool'").fetchone()[0]
    return {"source": "timeline", "rows": [{"id": row["id"], "position": row["position"], "seq": row["seq"],
                                             "blocks": [public_block(row["block"])]} for row in rows],
            "after": newest, "before": left if has_older else None, "cursor": key,
            "incremental": forward or older, "page_end": latest, "closed": closed, "steps": steps}


def read(backend, session, area, directory, *, running=False, after=None, before=None, cursor=None):
    if not directory or not directory.is_dir():
        return None
    filename = directory / "timeline.sqlite"
    with closing(sqlite3.connect(filename, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
                # Earlier viewers saved the card state without log references.
                # Invalidate their cursors so available source logs are re-read.
                conn.execute("UPDATE feed SET cursor=''")
                conn.execute("PRAGMA user_version=1")
            latest = conn.execute("SELECT coalesce(max(seq),0) FROM step").fetchone()[0]
            if backend == "claude":
                latest, native, native_drained = consume(conn, "native", backend, session, area, directory, running, latest)
                # Give a completed native transcript time to catch up before
                # adding a structured CLI summary for the same reply.
                if not native or native_drained:
                    latest, _, runner_drained = consume(conn, "runner", backend, session, area, directory, running, latest)
                else:
                    runner_drained = False
                drained = (not native or native_drained) and runner_drained
            else:
                latest, runner, drained = consume(conn, "runner", backend, session, area, directory, running, latest)
                if not runner or (drained and not latest):
                    latest, _, drained = consume(conn, "native", backend, session, area, directory, running, latest)
            closed = not running and drained
            if closed:
                for row in conn.execute("SELECT id, block FROM step WHERE kind='tool' ORDER BY position").fetchall():
                    block = json.loads(row["block"])
                    if block["status"] == "started":
                        block["status"] = "unreported"
                        latest = write_step(conn, row["id"], block, latest, True)
            info = filename.stat()
            revision = conn.execute("SELECT coalesce(sum(resets),0) FROM feed").fetchone()[0]
            key = hashlib.sha256(os.fsencode(filename) +
                                 f":{info.st_dev}:{info.st_ino}:{revision}".encode()).hexdigest()[:40]
            return snapshot(conn, latest, key, after, before, cursor, closed)


def command_details(backend, session, directory, step):
    if not directory:
        return {}
    filename = directory / "timeline.sqlite"
    if not filename.is_file():
        return {}
    with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        row = conn.execute("SELECT block FROM step WHERE id=? AND kind='tool'", (step,)).fetchone()
    block = json.loads(row[0]) if row else {}
    if block.get("name") not in transcript.COMMAND_TOOLS or not block.get("command_refs"):
        return {}
    origin = step.partition(":")[0]
    if origin == "runner":
        path = directory / "turn-001.result.json"
    elif origin == "native":
        path = transcript.native_source(backend, session)
    else:
        return {}
    if not path or not path.is_file():
        return {}
    fields = {}
    frames = {}
    try:
        with path.open("rb") as handle:
            for name, reference in block["command_refs"].items():
                if name not in ("command", "stdout", "stderr", "output"):
                    continue
                offset, length, digest, call = reference
                if offset < 0 or not 0 < length <= transcript.MAX_FRAME_BYTES:
                    continue
                key = (offset, length, digest, call)
                if key not in frames:
                    handle.seek(offset)
                    raw = handle.read(length)
                    value = transcript.decode(raw) if hashlib.sha256(raw).hexdigest() == digest else {}
                    frames[key] = transcript.command_fields(backend, origin, value, call)
                value = frames[key].get(name)
                if isinstance(value, str):
                    text = value[:DETAIL_LIMIT] if name == "command" else value[-DETAIL_LIMIT:]
                    fields[name] = {"text": text, "truncated": len(value) > DETAIL_LIMIT}
    except OSError:
        pass
    # A later event may provide split streams after an earlier combined preview.
    if "stdout" in fields or "stderr" in fields:
        fields.pop("output", None)
    return fields
