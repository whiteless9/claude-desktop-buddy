#!/usr/bin/env python3
"""
PreToolUse hook: ask the buddy daemon for approve/deny via loopback HTTP,
fall back to Claude Code's native prompt if the daemon is unreachable.

Wire up in .claude/settings.local.json:
  {"hooks":{"PreToolUse":[{"matcher":"Bash|Write|Edit|MultiEdit|WebFetch|NotebookEdit",
    "hooks":[{"type":"command","command":"python E:/Work/claude-desktop-buddy/tools/cli_bridge/hook.py","timeout":30}]}]}}
"""
import json
import os
import re
import sys
from urllib import request, error

DAEMON_URL = "http://127.0.0.1:8765/approve"
DAEMON_TIMEOUT_S = int(os.environ.get("BUDDY_DAEMON_TIMEOUT", "30"))   # outer urlopen timeout
APPROVE_TIMEOUT_S = int(os.environ.get("BUDDY_APPROVE_TIMEOUT", "25")) # what we ask the device to wait
SENSITIVE = {"Bash", "Write", "Edit", "MultiEdit", "WebFetch", "NotebookEdit"}

FIELD_MAP = {
    "Bash": "command",
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "WebFetch": "url",
    "NotebookEdit": "notebook_path",
}


def load_whitelist(path: str) -> list:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def is_whitelisted(tool: str, tool_input: dict, rules: list) -> bool:
    field = FIELD_MAP.get(tool)
    if not field:
        return False
    value = (tool_input.get(field) or "").strip()
    for rule in rules:
        if rule.get("tool") != tool:
            continue
        pattern = rule.get("pattern", "")
        if pattern and re.search(pattern, value):
            return True
    return False


def summarize(tool: str, tool_input: dict) -> str:
    """30-ish chars, ASCII, suited to a 240px wide stick."""
    if tool == "Bash":
        cmd = (tool_input.get("command") or "").strip()
        # strip leading "cd /x && " / "export X=y && "
        while True:
            for prefix in ("cd ", "export ", "set "):
                if cmd.startswith(prefix):
                    parts = cmd.split("&&", 1)
                    if len(parts) == 2:
                        cmd = parts[1].strip()
                        break
            else:
                break
        return cmd[:48]
    if tool in ("Edit", "Write", "MultiEdit"):
        return os.path.basename(tool_input.get("file_path") or "")[:48] or tool
    if tool == "NotebookEdit":
        nb = os.path.basename(tool_input.get("notebook_path") or "")
        cell = (tool_input.get("cell_id") or "")[:8]
        return (f"{nb}:{cell}" if cell else nb)[:48]
    if tool == "WebFetch":
        url = tool_input.get("url") or ""
        try:
            from urllib.parse import urlparse
            host = urlparse(url).hostname or url
            return host[:48]
        except Exception:
            return url[:48]
    return tool


def to_ascii(s: str) -> str:
    return s.encode("ascii", "replace").decode("ascii")


def passthrough(reason: str = "") -> None:
    """No JSON on stdout = let Claude Code's native permission flow handle it."""
    if reason:
        sys.stderr.write(f"[buddy-bridge] {reason}\n")
    sys.exit(0)


def emit(decision: str, reason: str) -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }
    print(json.dumps(out), flush=True)
    sys.exit(0)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        passthrough("bad stdin json")

    tool = event.get("tool_name") or ""
    if tool not in SENSITIVE:
        sys.exit(0)  # silent passthrough for read-only tools

    whitelist = load_whitelist(os.path.join(os.path.dirname(__file__), "whitelist.json"))
    if is_whitelisted(tool, event.get("tool_input") or {}, whitelist):
        sys.exit(0)  # whitelisted: let CLI permission system handle it

    hint = to_ascii(summarize(tool, event.get("tool_input") or {}))

    body = json.dumps({"tool": tool, "hint": hint, "timeout": APPROVE_TIMEOUT_S}).encode("utf-8")
    req = request.Request(DAEMON_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with request.urlopen(req, timeout=DAEMON_TIMEOUT_S) as r:
            result = json.loads(r.read())
    except error.HTTPError as e:
        # 503 returned by daemon for busy/unavailable/timeout — body still has decision
        try:
            result = json.loads(e.read())
        except Exception:
            passthrough(f"daemon http {e.code}")
    except (error.URLError, ConnectionError, OSError, TimeoutError) as e:
        passthrough(f"daemon unreachable ({e})")
    except Exception as e:
        passthrough(f"daemon error ({e})")

    decision = result.get("decision")
    if decision == "once":
        emit("allow", "approved on hardware buddy")
    elif decision == "deny":
        emit("deny", "denied on hardware buddy")
    else:
        passthrough(f"{decision}, falling back to native prompt")


if __name__ == "__main__":
    main()
