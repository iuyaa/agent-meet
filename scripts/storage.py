#!/usr/bin/env python3
"""Prepare a project-local directory for a new Meet discussion."""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import chat
import processes


def _mkdir_managed(path, *, exist_ok=False):
    # On Windows, 0700 installs a protected ACL instead of inheriting the parent's ACL.
    if os.name == "nt":
        path.mkdir(exist_ok=exist_ok)
    else:
        path.mkdir(mode=0o700, exist_ok=exist_ok)


def ensure_windows_traversal(worktree, project):
    if os.name != "nt":
        return
    root = Path(project).resolve() / ".agent-meet"
    worktree = Path(worktree).resolve()
    if root not in worktree.parents:
        return
    # Use resolved paths so a symlink or junction cannot redirect icacls outside the managed tree.
    parents = list(worktree.parents)
    icacls = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe"
    for directory in reversed(parents[:parents.index(root) + 1]):
        try:
            result = subprocess.run([str(icacls), str(directory), "/inheritance:e"],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    errors="replace", timeout=10, **processes.launch_options())
        except (OSError, subprocess.TimeoutExpired) as exc:
            chat.fail(f"could not enable Windows ACL inheritance on {directory}: {exc}")
        if result.returncode:
            detail = (result.stderr or result.stdout).strip() or f"icacls exited with code {result.returncode}"
            chat.fail(f"could not enable Windows ACL inheritance on {directory}: {detail}")


def managed_root(cwd):
    project = Path(cwd).resolve()
    if not project.is_dir():
        chat.fail("project directory does not exist")
    root = project / ".agent-meet"
    if root.is_symlink():
        chat.fail(".agent-meet must be a project-local directory; use --room for custom storage")
    _mkdir_managed(root, exist_ok=True)
    ignore = root / ".gitignore"
    if ignore.is_symlink():
        chat.fail(".agent-meet/.gitignore must be a regular file")
    try:
        with ignore.open("x", encoding="utf-8") as handle:
            handle.write("# Local Meet discussion data, including this ignore file.\n*\n")
    except FileExistsError:
        current = ignore.read_text(encoding="utf-8-sig")
        if "*" not in current.splitlines():
            with ignore.open("a", encoding="utf-8") as handle:
                handle.write(("" if not current or current.endswith("\n") else "\n") + "*\n")
    return root


def prepare(cwd, topic):
    topic = chat.nonempty(topic, "topic")
    root = managed_root(cwd)
    slug = re.sub(r"[^\w-]+", "-", unicodedata.normalize("NFKC", topic)).strip("-_")[:32] or "discussion"
    timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    for _ in range(10):
        directory = root / (timestamp + "-" + slug + "-" + secrets.token_hex(3))
        try:
            _mkdir_managed(directory)
            break
        except FileExistsError:
            continue
    else:
        chat.fail("cannot allocate a unique discussion directory; retry explicitly")
    return {"room": str(directory / "discussion.sqlite"), "discussion_directory": str(directory),
            "briefing_file": str(directory / "briefing.json"), "roles_file": str(directory / "roles.json")}


def resolve_room(cwd, room, topic):
    if not room:
        return prepare(cwd, topic)["room"]
    target = Path(room).resolve()
    root = Path(cwd).resolve() / ".agent-meet"
    if root in target.parents:
        managed_root(cwd)
    return str(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--cwd", required=True, help="project directory")
    p.add_argument("--topic", required=True, help="used for the discussion folder label")
    args = parser.parse_args()
    try:
        print(json.dumps({"ok": True, **prepare(args.cwd, args.topic)}, ensure_ascii=False, indent=2))
        return 0
    except (chat.ChatError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
