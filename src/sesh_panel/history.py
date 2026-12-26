"""Read-only gate to sesh, which itself also deletes, moves and resumes sessions.

sesh runs outside the participant's sandbox, so it sees every session. The current
panel's own sessions are left out here: a participant that read them would repeat
another's answer, and that would look like agreement.
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from .gate import Handler as Base, serve

# Request fields allowed for each action, with the sesh option each becomes.
TEXT = {
    "project": "--project",
    "provider": "--provider",
    "since": "--since",
    "until": "--until",
}
FLAGS = {
    "tools": "--include-tools",
    "thinking": "--include-thinking",
    "summary": "--summary",
}
FIELDS = {
    "search": {"query", "limit", *TEXT},
    "sessions": {"limit", *TEXT},
    "messages": {"id", "limit", "offset", *FLAGS},
}


# sesh rewrites its index in place, so simultaneous lookups can read half of it.
BUSY = threading.Lock()


def run(*args):
    """One sesh command's JSON. Never the aggregate of other machines."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SESH_")}
    # Pi may have been started without the login shell's PATH. sesh search needs rg.
    extra = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    env["PATH"] = os.pathsep.join([env.get("PATH", os.defpath), *extra])
    program = shutil.which("sesh", path=env["PATH"])
    if not program:
        raise ValueError("sesh is not installed")
    # Without it sesh finds nothing and reports success, which would hide nothing.
    if not shutil.which("rg", path=env["PATH"]):
        raise ValueError("sesh needs ripgrep (rg)")
    try:
        done = subprocess.run(
            [program, *args], env=env, capture_output=True, text=True, timeout=60
        )
    except subprocess.TimeoutExpired:
        raise ValueError("sesh timed out. Narrow the request") from None
    if done.returncode:
        raise ValueError("sesh: " + (done.stderr.strip()[-300:] or "failed"))
    return json.loads(done.stdout)


def visible(ids):
    """Sessions unconnected to this panel, by ID. `ids` starts with the panel's own."""
    run("refresh")
    rows = run("sessions", "--ungrouped")
    # Also other conversations that name the panel, such as one discussing it.
    quoted = run("search", "--ungrouped", "--", "|".join(map(re.escape, ids)))
    # Each managed participant works in a folder named for the panel, so its session
    # is recognizable before the panel has recorded its ID.
    hidden = {*ids, *(x["id"] for x in quoted)}
    for x in rows:
        project = x.get("project_path") or ""
        # sesh gives this folder when Antigravity has not recorded the real one yet.
        if ids[0] in project or project.endswith("/antigravity-cli/brain"):
            hidden.add(x["id"])
    while True:  # A copy of a hidden session holds the same answers.
        forks = {x["id"] for x in rows if x.get("forked_from") in hidden} - hidden
        if not forks:
            break
        hidden |= forks
    return {x["id"]: x for x in rows if x["id"] not in hidden}


def number(request, field, default, low, high):
    value = request.get(field, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{field} must be a whole number from {low} to {high}")
    return value


def pattern(query):
    """sesh hands the query to ripgrep, where a leading dash would make it an option,
    and `--pre` runs a program. The brackets match the same dash."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("search needs a query")
    return "[-]" + query[1:] if query.startswith("-") else query


class Handler(Base):
    def answer(self, request):
        with BUSY:
            return self.look_up(request)

    def look_up(self, request):
        action = request.get("action")
        if not isinstance(action, str) or action not in FIELDS:
            raise ValueError("Read-only. Allowed actions: " + ", ".join(FIELDS))
        unknown = set(request) - FIELDS[action] - {"action"}
        if unknown:
            raise ValueError(
                f"Unknown fields: {', '.join(sorted(unknown))}. "
                f"{action} takes {', '.join(sorted(FIELDS[action]))}"
            )
        # One argument per value, so a value cannot become another option.
        options = []
        for field, option in TEXT.items():
            if field in request:
                if not isinstance(request[field], str):
                    raise ValueError(field + " must be text")
                options.append(f"{option}={request[field]}")
        for field, option in FLAGS.items():
            if request.get(field) is True:
                options.append(option)
        limit = number(request, "limit", 20, 1, 200)
        allowed = visible(self.server.ids())
        if action == "messages":
            # An exact match also rules out `last`, which could be this panel.
            sid = request.get("id")
            if not isinstance(sid, str) or sid not in allowed:
                raise ValueError("No such session. Use a full ID from search or sessions")
            offset = number(request, "offset", 0, 0, 10**9)
            provider = allowed[sid]["provider"]
            result = run(
                "messages", f"--provider={provider}", f"--limit={limit}",
                f"--offset={offset}", *options, "--", sid,
            )  # fmt: skip
        else:
            query = []
            if action == "search":
                query = ["--", pattern(request.get("query"))]
            # Limited after filtering, so hidden sessions do not use up the limit.
            rows = run(action, "--ungrouped", *options, *query)
            result = [x for x in rows if x["id"] in allowed][:limit]
        return json.dumps({"result": result, "error": None}).encode()


def gate(ids, port=None):
    """`ids()` returns the panel's ID, then those of its sessions so far."""
    return serve(Handler, port, ids=ids)
