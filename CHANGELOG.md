# Changelog

## 0.21.0 — Task execution metrics

- Show the model, reported reasoning effort, elapsed time, and input, output, cached and reasoning token counts in the task header.
- Show the execution directory, branch, permission mode, queue wait, first reported progress and call time limit in the call details.
- Include model and token information in the task receipt under `run_metrics`. Label requested values and reported values by source.

## 0.20.1 — Command details in the execution timeline

- Expand a command card to see the original command and recorded output. Display separate stdout and stderr when the CLI provides them.
- Load details on demand from the original logs and label truncated previews.
- Rebuild older task indexes so existing logs can supply command details.

## 0.20.0 — Live execution timeline and native session history

- Show the latest reported CLI activity, elapsed time and time since the last update.
- Display Codex, Claude Code and Antigravity tool calls in an expandable timeline. Updates with the same call ID stay on the same card. Collapsing the timeline keeps the step count and elapsed time visible.
- Store each attempt's rendered timeline locally. The browser can refresh it and request later updates by sequence.
- Load the bound native session's history separately, using Codex and Claude Code JSONL or Antigravity's exported transcript when available.

## 0.19.0 — Dispatch tasks from the local task page

- Submit tasks to a bound Claude Code, Codex CLI or Antigravity CLI session. The host can be any agent that can invoke the task commands.
- Share a persistent FIFO between the browser and task commands. View and cancel queued work, and explicitly retry failed calls in the original session and worktree.
- Resume a review result in its existing worktree, or start an independent task in a new worktree. Acceptance and application remain with the original host.
- Update the task viewer layout and add an explicit CLI-only host-operations option for authorized work in the project root.

## 0.18.3 — Windows ACL inheritance for task worktrees

- Inherit Windows ACLs when creating managed task and runtime directories.
- Re-enable inheritance on the existing worktree ancestors inside `.agent-meet` before task execution, including when resuming an existing Codex session.

## 0.18.2 — Git ignore rules in task snapshots

- Create task snapshots when the repository's `.gitignore` or `.git/info/exclude` ignores `.agent-meet/`.
- Remove `.agent-meet` from the temporary index before writing the snapshot, preserving the source files and original index.

## 0.18.1 — Explicit Codex task worktree permissions

- Register the task worktree explicitly as the working directory and writable root when starting or resuming a Codex implementation session.
- Keep Codex in workspace-write mode and grant only the task worktree as an additional writable root. This addresses the missing explicit root in the Windows worktree access report.

## 0.18.0 — Codex and Antigravity implementation workers

- Use Codex CLI or Antigravity CLI to edit and test code in an isolated Git worktree. Any capable agent can host and accept the result.
- Select an existing native session with `--session-id` for a standalone or in-meeting implementation task. Sessions from outside Agent-Meet can retain their original context through implementation and rework.
- Verify the requested Antigravity session before sending the task. Configure its sandbox to allow writes to the task worktree and deny writes to the source repository.

## 0.17.2 — Progress-aware discussion timeouts

- Keep the same discussion call running while the CLI reports progress. By default, end the call after 180 seconds without visible progress or 600 seconds total. Explicit call limits and room deadlines take precedence.
- Show elapsed wait time and distinguish idle, call, and CLI timeouts from other call failures.
- Launch compatible Antigravity CLIs without pinning their version. Validate the selected agent, completed response, and original conversation as before.

## 0.17.1 — Antigravity timeout recovery

- Retain Antigravity's conversation ID after it initializes, even when the first turn times out before producing a reply. An explicit retry resumes that conversation.
- Include the time budget and log paths in timeout errors, and save the native Antigravity log alongside each call.
- Use the read and web tool names supported by the pinned Antigravity CLI.

## 0.17.0 — Antigravity CLI and Windows desktop Codex discovery

- Add Antigravity CLI participants for discussions and read-only assignments, with conversation IDs preserved for follow-ups.
- Discover the Windows ChatGPT Desktop Codex CLI when the default Codex command is missing from PATH. Recheck the executable location after desktop updates.
- Keep Agent-Meet installation steps in the bilingual installation guides and describe CLI compatibility in the adapter reference.

## 0.16.0 — Hermes Agent and Qoder CLI

- Add Hermes and Qoder participants for discussions and read-only assignments. Resume each role's exact native session and accept only completed replies.
- Use configured native web tools when available. Hermes can assess evidence supplied in the meeting, and Qoder also has repository read and search tools.
- Include both backends in the local viewer and document their CLI configuration in Chinese and English.

## 0.15.0 — ZCode meeting participants

- Add the official ZCode app-server adapter for discussions and read-only assignments. Send prompts over stdio and retain the role's native session across processes.
- Use plan mode and the Read, Glob and Grep allowlist on session creation and recovery. Validate the session and current turn's completion before recording its reply.
- Accept official ZCode executables and explicit Node CLI bundles, with role-local session storage and separate documentation for version and provider setup.

## 0.14.0 — DeepSeek Harness and Qwen Code

- Add official headless DSH and Qwen Code adapters for meetings and read-only assignments, with independent native sessions and validated continuation across processes.
- Allow an individual DSH read-only task to search and fetch public web sources. Store the permission on the assignment and disable web tools when the role returns to the discussion.
- Add installation and version guidance in Chinese and English.

## 0.13.0 — In-meeting invitations and assignments

- Invite roles during the current round, with a host brief and selected evidence. Promote a managed consultation in place while preserving the room, event IDs and original peer session.
- Assign read-only work in a role's discussion session or implementation to a Claude role in an isolated worktree. Review the exact result, resume the corresponding session for rework, and explicitly apply accepted changes.
- Show invitations, task progress, results and reviews in the room. Resolve open tasks before proposing a conclusion and cite relevant task results in the assessment and conclusion.

## 0.12.0 — Skill update preflight

- Guide the current host to check published Agent-Meet versions before each operation, with a one-hour cache and explicit forced checks. Update the same installation when idle and unmodified, then re-read SKILL.md.
- Add verified package inventories, staged file replacement, complete backups, fast-forward-only Git updates, and cross-process installation leases. Preserve room data, native sessions, custom files and directory symlinks.
- Offline, unpublished, edited, pinned or busy installations defer instead of resetting state or interrupting active agents. Retained viewers pin loaded code/assets; their next start refreshes old services without resetting rooms. Existing pre-v0.12 skills require one initial upgrade.
- Add reproducible release inventory/package tooling and Chinese/English update documentation. Model CLIs and credentials are outside the update scope.

## 0.11.0 — Claude implementation tasks

- Delegate implementation, tests and code review to one Claude worker in an isolated Git worktree while the initiating conversation retains host context.
- Snapshot current source edits without staging or changing source HEAD; inspect real Git evidence, record host checks, review exact snapshots and resume the same native session for rework.
- Apply accepted changes without overwriting changed destination files or unrelated edits. Show task events, checks, reviews and application state in the existing local viewer.
- Task budgets default to 60 minutes and five worker attempts; extensions require the user's decision. Preserve partial work and native identity after failures.

## 0.10.2 — Incremental context after continuation

- Fixed group continuation replaying the entire transcript on every subsequent role call. Each role now receives a full replay once per extension, then only unseen events in the same native session.
- Preserve history replay for interrupted rounds, frozen round snapshots, native IDs, and complete stored/exported records. Successful retries cannot roll back the recorded history epoch.
- Added session-failure diagnosis and clarified that native compaction belongs to the CLI. An in-place native-session handoff is not implemented; user approval alone does not make it available.
- This reduces redundant prompt growth; it does not repair an already-failed Claude compaction or establish the cause of a particular CLI failure.

## 0.10.1 — Console-free Windows launches

- Centralized subprocess launch options for the viewer, optional background workers, agent calls, and CLI capability probes.
- Windows uses `CREATE_NO_WINDOW`, without the incompatible `DETACHED_PROCESS` flag; background launches retain their own process groups. POSIX foreground and background session behavior is unchanged.
- Documented direct host-tool invocation and closing/restarting older viewer services. The viewer remains available after discussions for reading and export.
- Added launch-policy regression checks and a native Python subprocess check. Actual Windows/macOS window behavior still needs verification on those systems.

## 0.10.0 — Final review reconciliation

- Accepted foreground drafts now wait for host reconciliation before closing.
- Added chat.py finalize, current-review coverage, quoted feedback points, per-point dispositions and an immutable final conclusion.
- Page, export and skill instructions use the saved final conclusion; clarification wording is labelled as host reconciliation, while substantive changes require re-review.
- Existing rooms/native sessions are retained. Original manual/background protocol behavior is unchanged.
- Reorganized README around scenarios and quick start; moved detailed commands and development notes into docs.

## 0.9.0 — Project-local discussions

- New consult/group rooms default to PROJECT/.agent-meet/TIMESTAMP-TOPIC-ID/discussion.sqlite.
- Added storage.py prepare so briefing, role inputs, follow-ups and exports can share the discussion directory.
- Each discussion gets a separate directory; local ignore rules keep new discussion data out of Git without changing project-root configuration.
- Init/status/reply/round return the absolute room path. Follow-ups still require an explicit room; existing paths and native sessions remain unchanged.

## 0.8.1 — Meet

- Extracted the standalone project from `golutra/skills/agent-chat`, preserving the nine skill commits.
- Product name: **Meet**. Repository, install folder and skill name: **agent-meet**.
- Updated the page, exports, installation examples and archive naming.
- Retained v0.8 behavior, room schemas, session sidecars, browser storage keys and the internal OpenCode discussion-agent identity.
- Existing rooms continue through their original paths and native sessions; no migration script or new room is needed.
- Previous `agent-chat` release archives remain unchanged for historical reference.

The original releases through v0.8.0 are recorded in the extracted commit history.
