#!/usr/bin/env python3
"""A local, dependency-free viewer for one Meet discussion."""

import argparse
import hmac
import json
import mimetypes
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import chat
import consult
import group
import meeting  # A pair room can become a group while its viewer stays open.
import peer
import processes
import task  # Preload all installed protocol modules before releasing the viewer lease.
import taskqueue
import telemetry
import timeline
import transcript

WEB = Path(__file__).resolve().parent.parent / "web"
SKILL_VERSION = (WEB.parent / "VERSION").read_text(encoding="utf-8").strip()
VIEW_PROTOCOL = 7
ASSETS = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css",
          "/vendor/marked-17.0.5.js": "vendor/marked-17.0.5.js",
          "/vendor/dompurify-3.4.17.js": "vendor/dompurify-3.4.17.js"}


def directory(room):
    return Path(str(Path(room).resolve()) + ".view")


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def selected_room(room, selected):
    if not selected:
        return room
    _, row = taskqueue.lookup(taskqueue.binding(room), selected)
    if not row['room']:
        chat.fail('任务工作副本尚未创建。')
    return row['room']


def transcript_attempt(room):
    area = task.directory(room)
    with chat.database(room) as conn:
        value = task.config(conn)
        row = conn.execute("SELECT request_id, state FROM task_calls WHERE kind='run' ORDER BY rowid DESC LIMIT 1").fetchone()
    running = bool(row and row['state'] == 'running' and value['state'] == 'running')
    return area, value, task.run_directory(area, row['request_id']) if row else None, running


def task_command_details(room, query):
    step = query.get('step', [''])[0]
    attempt = query.get('attempt', [''])[0]
    if not step or len(step) > 128 or not attempt.isascii() or not attempt.isdecimal() or len(attempt) > 20:
        raise ValueError('invalid task step')
    _, value, directory, _ = transcript_attempt(room)
    if int(attempt) != value['attempts']:
        raise ValueError('task attempt changed')
    fields = timeline.command_details(value.get('backend', 'claude'), value['native_session_id'], directory, step)
    return {'fields': fields}


def task_transcript(room, query):
    scope = query.get('scope', ['run'])[0]
    after = query.get('after', [None])[0]
    before = query.get('before', [None])[0]
    cursor = query.get('cursor', [None])[0]
    if scope not in ('run', 'history') or (after is not None and before is not None):
        raise ValueError('invalid transcript scope or cursor')
    if any(value is not None and (not value.isascii() or not value.isdecimal() or len(value) > 20)
           for value in (after, before)) or (cursor is not None and len(cursor) != 40):
        raise ValueError('invalid transcript cursor')
    area, value, directory, running = transcript_attempt(room)
    options = {'after': int(after) if after else None, 'before': int(before) if before else None,
               'cursor': cursor, 'running': running}
    backend = value.get('backend', 'claude')
    if scope == 'history':
        data = transcript.read(backend, value['native_session_id'], area, directory, history=True, **options)
    else:
        data = timeline.read(backend, value['native_session_id'], area, directory, **options)
    return data or {'source': None, 'rows': [], 'closed': not running}


def snapshot(room):
    with chat.database(room) as conn:
        status = chat.state(conn)
        events = [chat.event(row) for row in conn.execute("SELECT * FROM events ORDER BY id")]
        if status.get("mode") == "task":
            value = task.config(conn)
            worker = {}
            area = task.directory(room)
            progress = {}
            if status["task_state"] == "running" or status.get("run_metrics") is None:
                try:
                    progress = peer.read_status(area)
                except (OSError, ValueError):
                    pass
            if progress.get("task_attempt") != status["attempts"]:
                progress = {}
            if status["task_state"] == "running" and status["phase"] != "closed":
                worker = {key: progress[key] for key in ("task_stage", "last_progress_at") if key in progress}
            if status.get("run_metrics") is None:
                call = conn.execute("SELECT request_id FROM task_calls WHERE kind='run' ORDER BY rowid DESC LIMIT 1").fetchone()
                directory = task.run_directory(area, call["request_id"]) if call else None
                status["run_metrics"] = telemetry.collect(status["backend"], value["native_session_id"], area, directory,
                                                          value.get("model"), running=status["task_state"] == "running")
                status["run_metrics"].update(telemetry.timing(progress))
            host_ops = value.get("host_ops")
            permissions = {"codex": "danger-full-access" if host_ops else "workspace-write",
                           "claude": "dontAsk",
                           "antigravity": "accept-edits + sandbox"}
            status["execution"] = {"cwd": value.get("worktree"), "branch": value.get("branch"),
                                   "mode": "host_ops" if host_ops else "worktree",
                                   "permission_mode": permissions.get(status["backend"])}
            # Local log filenames, CLI configuration and native IDs stay private.
            def public(value):
                if isinstance(value, dict):
                    return {k: public(v) for k, v in value.items() if k not in
                            ("stdout_file", "stderr_file", "logs", "log_directory", "diff_file")}
                if isinstance(value, list):
                    return [public(v) for v in value]
                return value
            return public({"status": status, "events": events, "main": status["main"],
                           "reviewer": status["participants"][1], "model": {}, "worker": worker, "briefing": None,
                           "task_queue": taskqueue.queue_state(value)})
        if status.get("mode") == "group":
            settings = group.config(conn)
            workers = {}
            for role in settings["roles"]:
                workers[role["id"]] = peer.public_status(peer.read_status(peer.paths(room, role["id"])))
            return {"status": status, "events": events, "briefing": settings["briefing"],
                    "main": settings["main"]["id"], "reviewer": None, "roles": status["roles"],
                    "workers": workers, "model": {}, "worker": {}}
    config = read_json(consult.directory(room) / "config.json")
    model = read_json(consult.directory(room) / "status.json")
    reviewer = config.get("reviewer", status["participants"][1])
    worker = peer.read_status(peer.paths(room, reviewer))
    # Expose progress and errors, never CLI arguments, native IDs or filesystem logs.
    return {"status": status, "events": events, "briefing": config.get("briefing"),
            "main": config.get("main", status["participants"][0]), "reviewer": reviewer,
            "model": peer.public_status(model), "worker": peer.public_status(worker)}


class Viewer(HTTPServer):
    allow_reuse_address = False

    def __init__(self, room):
        self.room = str(Path(room).resolve())
        self.token = secrets.token_urlsafe(32)
        self.closing = False
        # A retained viewer serves one consistent version even after code updates.
        self.assets = {url: ((mimetypes.guess_type(name)[0] or "application/octet-stream") + "; charset=utf-8",
                             (WEB / name).read_bytes()) for url, name in ASSETS.items()}
        super().__init__(("127.0.0.1", 0), Handler)
        self.timeout = 0.5
        self.origin = "http://127.0.0.1:" + str(self.server_port)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, body, content_type="application/json; charset=utf-8", **headers):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        for name, value in {
            "Content-Type": content_type, "Content-Length": str(len(body)),
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            **headers,
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if self.headers.get("Host") != self.server.origin.removeprefix("http://"):
            self.respond(403, {"error": "invalid host"})
            return False
        if self.headers.get("Origin") not in (None, self.server.origin):
            self.respond(403, {"error": "invalid origin"})
            return False
        if self.path.startswith("/api/") and not hmac.compare_digest(
                self.headers.get("Authorization", "").encode("utf-8"),
                ("Bearer " + self.server.token).encode("utf-8")):
            self.respond(401, {"error": "viewer token required; use the full local URL"})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        try:
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            selected = query.get('task', [None])[0]
            if url.path in ('/api/task/transcript', '/api/task/transcript/command'):
                try:
                    handler = task_command_details if url.path.endswith('/command') else task_transcript
                    self.respond(200, handler(selected_room(self.server.room, selected), query))
                except (chat.ChatError, ValueError):
                    self.respond(400, {'error': '当前页面无法读取该会话记录。'})
                return
            if url.query and (not selected or url.path not in ('/', '/api/state', '/api/export')):
                self.respond(404, {'error': 'not found'})
                return
            if url.path == "/api/state":
                self.respond(200, snapshot(selected_room(self.server.room, selected)))
            elif self.path == "/api/health":
                self.respond(200, {"ok": True, "pid": os.getpid()})
            elif url.path == "/api/export":
                with tempfile.TemporaryDirectory(prefix="agent-meet-export-") as temp:
                    output = Path(temp) / "report.md"
                    chat.export(argparse.Namespace(room=selected_room(self.server.room, selected), output=output))
                    self.respond(200, output.read_bytes(), "text/markdown; charset=utf-8",
                                 **{"Content-Disposition": 'attachment; filename="agent-meet-report.md"'})
            elif url.path in ASSETS:
                mime, content = self.server.assets[url.path]
                self.respond(200, content, mime)
            else:
                self.respond(404, {"error": "not found"})
        except (chat.ChatError, OSError, ValueError, sqlite3.Error) as exc:
            self.respond(500, {"error": str(exc)})

    def do_POST(self):
        if not self.allowed():
            return
        if self.path in ('/api/tasks', '/api/tasks/cancel', '/api/tasks/retry'):
            self.task_action()
            return
        # These actions have no request body and never accept arbitrary paths or commands.
        if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
            self.respond(400, {"error": "request body not accepted"})
            return
        try:
            url = urlsplit(self.path)
            if url.path == "/api/stop":
                selected = parse_qs(url.query).get('task', [None])[0]
                result = chat.stop(argparse.Namespace(room=selected_room(self.server.room, selected), reason="用户从讨论页面停止"))
                self.respond(200, result)
            elif self.path == "/api/shutdown":
                self.respond(200, {"ok": True})
                self.server.closing = True
            else:
                self.respond(404, {"error": "not found"})
        except (chat.ChatError, OSError, ValueError, sqlite3.Error) as exc:
            self.respond(500, {"error": str(exc)})

    def task_action(self):
        if self.headers.get('Origin') != self.server.origin or self.headers.get('Transfer-Encoding'):
            self.respond(403, {'error': '任务提交仅接受本地页面请求。'})
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 40000 or self.headers.get_content_type() != 'application/json':
                raise ValueError()
            self.connection.settimeout(3)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or not isinstance(body.get('id'), str):
                raise ValueError()
            base = self.server.room
            value = taskqueue.binding(base)
            if self.path == '/api/tasks/cancel':
                taskqueue.cancel(value, body['id'])
                self.respond(200, {'ok': True})
                return
            if self.path == '/api/tasks/retry':
                if not isinstance(body.get('previous'), str):
                    raise ValueError()
                self.respond(202, taskqueue.retry(value, body['previous'], body['id']))
                return
            selected = body.get('task')
            if selected is not None and not isinstance(selected, str):
                raise ValueError()
            result = taskqueue.submit(selected_room(base, selected), body.get('text'), body.get('kind'), body.get('snapshot'), body['id'])
            self.respond(202, result)
        except chat.ChatError as exc:
            self.respond(409, {'error': str(exc)})
        except (TypeError, ValueError):
            self.respond(400, {'error': '任务请求格式或大小无效。'})
        except (OSError, sqlite3.Error):
            self.respond(503, {'error': '暂时无法处理任务，请保留内容后重试。'})


def request(info, path, method="GET"):
    origin = info.get("origin", "")
    # Status files must not redirect the local control command to another host.
    from urllib.parse import urlsplit
    parts = urlsplit(origin)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port or parts.path:
        raise ValueError("invalid local viewer address")
    req = urllib.request.Request(origin + path, method=method,
                                 headers={"Authorization": "Bearer " + info["token"]})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                        NoRedirect())
    with opener.open(req, timeout=2) as response:
        return json.load(response)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def running(room):
    info = read_json(directory(room) / "status.json")
    if info.get("state") == "running":
        try:
            health = request(info, "/api/health")
            if health.get("pid") == info.get("pid"):
                return info
        except (OSError, ValueError, KeyError):
            pass
    return None


def serve(room, run_id):
    root = directory(room)
    with peer.participant_lock(root):
        snapshot(room)
        with Viewer(room) as server:
            # The viewer preloads its code and assets. Detached task runners take
            # their own lease. Legacy in-skill rooms keep the viewer lease because
            # copying a live SQLite file would be unsafe.
            if WEB.parent not in Path(room).resolve().parents and chat._installation_lease:
                chat._installation_lease.close()
            info = {"state": "running", "pid": os.getpid(), "origin": server.origin,
                    "token": server.token, "url": server.origin + "/#" + server.token,
                    "run_id": run_id, "skill_version": SKILL_VERSION, "protocol": VIEW_PROTOCOL}
            peer.write_json(root / "status.json", info)
            if os.name != "nt":
                (root / "status.json").chmod(0o600)
            try:
                while not server.closing:
                    server.handle_request()
            finally:
                peer.write_json(root / "status.json", {**info, "state": "closed"})
                if os.name != "nt":
                    (root / "status.json").chmod(0o600)


def start(args):
    state = snapshot(args.room)
    if state.get('task_queue') is not None:
        taskqueue.kick(args.room)
    root = directory(args.room)
    root.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        root.chmod(0o700)
    with peer.participant_lock(root / "launcher"):
        info = running(args.room)
        if info and (info.get("skill_version") != SKILL_VERSION or info.get("protocol") != VIEW_PROTOCOL):
            request(info, "/api/shutdown", "POST")
            until = time.monotonic() + 4
            while running(args.room) and time.monotonic() < until:
                time.sleep(0.05)
            if running(args.room):
                chat.fail("older viewer did not close; retry after it exits")
            info = None
        duplicate = bool(info)
        if not info:
            run_id = secrets.token_hex(12)
            with (root / "server.log").open("ab") as log:
                process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_serve",
                                            "--room", str(Path(args.room).resolve()), "--run-id", run_id],
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                           **processes.launch_options(background=True))
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    chat.fail("viewer failed to start; inspect " + str(root / "server.log"))
                info = running(args.room)
                if info and info.get("run_id") == run_id:
                    break
                time.sleep(0.1)
            else:
                process.terminate()
                process.wait(timeout=3)
                chat.fail("viewer startup timed out")
    result = {"url": info["url"], "pid": info["pid"], "duplicate": duplicate}
    if args.open:
        try:
            result["browser_opened"] = bool(webbrowser.open(info["url"]))
        except webbrowser.Error:
            result["browser_opened"] = False
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("start", "status", "close", "_serve"):
        p = sub.add_parser(command)
        p.add_argument("--room", required=True)
        if command == "start":
            p.add_argument("--open", action="store_true", help="open the local page in the default browser")
        if command == "_serve":
            p.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        if args.command == "start":
            result = start(args)
        elif args.command == "_serve":
            serve(args.room, args.run_id)
            return 0
        else:
            info = running(args.room)
            if info and args.command == "close":
                request(info, "/api/shutdown", "POST")
            result = {"running": bool(info) and args.command != "close"}
            if info and args.command == "status":
                result["url"] = info["url"]
        print(json.dumps({"ok": True, **result}, ensure_ascii=False))
        return 0
    except (chat.ChatError, peer.AlreadyRunning, OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
