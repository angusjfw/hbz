#!/usr/bin/env python3
"""Forward Antigravity CLI lifecycle hooks to `agent-status event`.

Antigravity hooks send camelCase payloads on stdin and require a valid JSON
object on stdout. Translate into the snake_case Claude Code event shape that
`agent-status` reads, and always emit `{}` so hooks never fail parsing.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

BIN = Path.home() / ".local/bin/agent-status"


def main():
    try:
        raw = sys.stdin.read()
        hook = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        hook = {}

    # Always respond with valid empty JSON before/regardless of forwarding.
    # Ignore subagent lifecycle hooks so nested turns don't overwrite pane state.
    cid = hook.get("conversationId") or ""
    root = os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID") or ""
    is_subagent = bool(root and cid and root != cid)
    if not is_subagent and os.environ.get("TMUX") and os.environ.get("TMUX_PANE") and BIN.is_file():
        event = hook.get("hookEventName", "")
        mapped = None
        if event == "SessionStart":
            mapped = "SessionStart"
        elif event == "PreInvocation":
            # PreInvocation fires before every model call in a turn; only
            # mark working at the start of the turn.
            if hook.get("invocationNum", 0) == 0:
                mapped = "UserPromptSubmit"
        elif event == "PostToolUse":
            mapped = "PostToolUse"
        elif event == "Stop":
            mapped = "Stop"

        if mapped:
            payload = json.dumps({
                "hook_event_name": mapped,
                "session_id": hook.get("conversationId") or "unknown",
                "cwd": hook.get("cwd") or os.getcwd(),
            })
            try:
                subprocess.run(
                    [str(BIN), "event"],
                    input=payload,
                    text=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except (subprocess.SubprocessError, OSError):
                pass

    print("{}")


if __name__ == "__main__":
    main()
