"""Independent native CLI turns. Never read the providers' token stores."""

from dataclasses import dataclass
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import time

PROVIDERS = ("pi", "claude", "codex", "agy")


def environment():
    allowed = (
        "HOME",
        "USER",
        "LOGNAME",
        "TMPDIR",
        "LANG",
        "TERM",
        "SHELL",
        "PATH",
        "LC_ALL",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
    )
    return {k: os.environ[k] for k in allowed if k in os.environ}


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def arguments(name, opts, sid=None, *, ephemeral=False, research=False):
    exe = os.path.expanduser(opts.get("executable", name))
    model = ["--model", opts["model"]] if opts.get("model") else []
    level = opts.get("effort", "medium")
    if level not in EFFORTS:
        raise ValueError("effort must be one of " + ", ".join(EFFORTS))
    if name == "agy":
        # Antigravity rejects --effort beside a model ID with a level suffix.
        model = [re.sub(r"-(low|medium|high|xhigh)$", "", x) for x in model]
        level = "xhigh" if level == "max" else level
    effort = ["--effort", level]
    extra = []
    if not ephemeral and opts.get("context_file"):
        file = Path(opts["context_file"]).expanduser().resolve(strict=True)
        if not file.is_file() or not file.stat().st_size:
            raise ValueError("Missing or empty context_file")
        flag = {
            "pi": "--append-system-prompt",
            "claude": "--append-system-prompt-file",
        }.get(name)
        if not flag:
            raise ValueError("context_file requires Pi or Claude Code")
        extra = [flag, str(file)]
    if name == "pi":
        args = [
            exe,
            "-p",
            "--mode",
            "json",
            "-ne",
            "-ns",
            "-nc",
            "--no-mcp",
            *extra,
            *model,
        ]
        if opts.get("provider"):
            args.extend(["--provider", opts["provider"]])
        args.extend(["--thinking", level])
        if research and opts.get("web_extension"):
            args.extend(
                [
                    "-e",
                    os.path.expanduser(opts["web_extension"]),
                    "--tools",
                    "web_search,web_fetch",
                ]
            )
        else:
            args.append("--no-tools")
        return args + (
            ["--no-session"] if ephemeral else ["--session", sid] if sid else []
        )
    if name == "claude":
        tools = "WebSearch,WebFetch" if research else ""
        args = [
            exe,
            "-p",
            *model,
            *effort,
            "--restricted",
            *extra,
            "--strict-mcp-config",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "dontAsk",
            "--tools",
            tools,
        ]
        if research:
            args.extend(["--allowedTools", tools])
        if ephemeral:
            args.append("--no-session-persistence")
        elif sid:
            args.extend(["--resume", sid])
        return args + ["--"]
    if name == "codex":
        args = [
            exe,
            "exec",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            *model,
            "-c",
            "features.shell_tool=false",
            "-c",
            'web_search="live"' if research else 'web_search="disabled"',
        ]
        args.extend(["-c", "model_reasoning_effort=" + json.dumps(level)])
        if sid:
            return args + ["resume", sid]
        return args + ["--no-subagents"] + (["--ephemeral"] if ephemeral else [])
    if name == "agy" and not ephemeral:
        return [
            exe,
            *model,
            *effort,
            "--mode",
            "plan",
            "--sandbox",
            "--output-format",
            "stream-json",
            *(["--conversation", sid] if sid else []),
            "-p",
        ]
    raise ValueError(f"Unsupported provider or ephemeral mode: {name}")


@dataclass
class Reply:
    sid: str = ""
    answer: str = ""
    error: str = ""
    complete: bool = False
    seconds: float = 0.0

    def accept(self, name, event):
        t = event.get("type") or event.get("event")
        sid = (
            event.get("session_id")
            or event.get("conversation_id")
            or event.get("thread_id")
            or (event.get("id") if t == "session" else None)
        )
        if sid and not self.sid:
            self.sid = sid
        if name == "pi":
            msg = event.get("message", {})
            if t == "message_end" and msg.get("role") == "assistant":
                self.complete = msg.get("stopReason") == "stop"
                self.error = (
                    ""
                    if self.complete
                    else (msg.get("errorMessage") or "Incomplete Pi turn")
                )
                self.answer = "".join(
                    b["text"] for b in msg.get("content", []) if b.get("type") == "text"
                )
        elif name == "codex":
            item = event.get("item", {})
            if (
                t == "item.completed"
                and item.get("type") == "agent_message"
                and item.get("phase") in (None, "final_answer")
            ):
                self.answer = item.get("text", "")
            if t == "turn.completed":
                self.complete = True
            if t == "turn.failed":
                self.error = str(event.get("error"))
        elif name == "claude" and t == "result":
            self.complete = event.get("subtype") == "success" and not event.get(
                "is_error"
            )
            self.answer = event.get("result") or ""
            if not self.complete:
                self.error = str(event.get("subtype", "Claude failed"))
        elif name == "agy" and t == "result":
            result = event.get("result", {})
            self.sid = result.get("conversation_id") or self.sid
            self.complete = result.get("status") == "SUCCESS"
            self.answer = result.get("response", "")


def execute(argv, cwd, timeout):
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def prepare(opts, cwd):
    hook = opts.get("before_turn")
    if hook:
        if not isinstance(hook, list) or not hook:
            raise ValueError("before_turn must be an argument array")
        if execute([os.path.expanduser(x) for x in hook], cwd, 60)[0]:
            raise RuntimeError("before_turn failed")


def call(name, opts, question, cwd, sid=None, *, ephemeral=False, research=False):
    start = time.monotonic()
    reply = Reply()
    try:
        Path(cwd).mkdir(mode=0o700, parents=True, exist_ok=True)
        prepare(opts, cwd)
        argv = arguments(name, opts, sid, ephemeral=ephemeral, research=research)
        # Never let a leading dash in pasted text become a CLI option.
        prompt = "Discussion only. No code execution, file access or changes. "
        prompt += (
            "Use web search or fetch when helpful, especially for unfamiliar or current claims. Cite sources. No other tools."
            if research
            else "Use no tools."
        )
        question = (
            "Question: " if question.lstrip().startswith("-") else ""
        ) + question
        code, out, err = execute(
            argv + [question + "\n\n" + prompt], cwd, opts.get("timeout")
        )
        for line in out.splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                reply.accept(name, record)
        if (
            code
            or not reply.complete
            or not reply.answer.strip()
            or (not ephemeral and not reply.sid)
        ):
            reply.error = (
                reply.error or err.strip()[-350:] or f"No final answer (exit {code})"
            )
        if sid and sid != reply.sid:
            reply.error = "Provider did not resume the requested session"
    except subprocess.TimeoutExpired:
        reply.error = "Timed out"
    except Exception as exc:
        reply.error = str(exc)[:350]
    reply.seconds = round(time.monotonic() - start, 2)
    if reply.error:
        reply.answer = ""
    return reply
