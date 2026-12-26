"""One macOS Seatbelt profile per participant. Fails closed."""

from pathlib import Path
import re
import shutil
import subprocess
import sys

SANDBOX_EXEC = "/usr/bin/sandbox-exec"

# Paths under the home folder that each CLI needs. Everything else there is
# unreadable. Settings, hooks, extensions and skills stay read-only or hidden:
# a participant that could edit them would run code outside its sandbox later.
READ = {
    "pi": [
        ".pi/agent/auth.json",
        ".pi/agent/models.json",
        ".pi/agent/settings.json",
        ".pi/agent/trust.json",
        ".pi/agent/bin",
    ],
    "claude": [
        ".claude.json",
        ".local/bin/claude",
        ".local/share/claude",
        "Library/Keychains",
        "Library/Preferences/com.apple.security.plist",
    ],
    "codex": [
        ".local/bin/codex",
        ".codex/packages",
        ".codex/AGENTS.md",
        ".codex/version.json",
    ],
    "agy": [
        ".local/bin/agy",
        ".gemini/settings.json",
        ".gemini/config/config.json",
        ".gemini/config/mcp_config.json",
        ".gemini/config/projects",
        ".gemini/antigravity-cli",
    ],
}
# Interpreters that code may need, readable by every participant.
SHARED = [".local/share/uv/python"]
# Token refreshes must be saved, or a rotated token would sign the CLI out.
WRITE = {
    "pi": [
        ".pi/agent/auth.json",
        ".pi/agent/auth.json.lock",
        ".pi/agent/settings.json.lock",
        ".pi/agent/trust.json.lock",
        ".pi/agent/web-cache",
    ],
    "claude": [
        ".claude/session-env",
        ".claude/shell-snapshots",
        ".claude/todos",
        ".claude/tasks",
    ],
    "codex": [
        ".codex/auth.json",
        ".codex/auth.json.lock",
        ".codex/auth.lock",
        ".codex/sessions",
        ".codex/session_index.jsonl",
        ".codex/session_index.jsonl.lock",
        ".codex/thread-writer-locks",
        ".codex/shell_snapshots",
        ".codex/models_cache.json",
        ".codex/installation_id",
        ".codex/cache",
        ".codex/log",
        ".codex/tmp",
        ".codex/.tmp",
        ".codex/.sqlite-maintenance.lock",
    ],
    "agy": [
        ".gemini/antigravity-cli/" + x
        for x in (
            "antigravity-oauth-token",
            "brain",
            "cache",
            "cli.log",
            "conversations",
            "crashes",
            "daemon",
            "implicit",
            "installation_id",
            "jetski_state.pbtxt",
            "last_check.timestamp",
            "log",
            "media_cas",
            "persistent_terminals",
            "presence",
        )
    ],
}
WRITE_PATTERN = {
    "claude": [r"/Library/Keychains/login\.keychain-db[^/]*$"],
    "codex": [r"/\.codex/[a-z_]+_[0-9]+\.sqlite(-shm|-wal|-journal)?$"],
    "agy": [r"/\.gemini/antigravity-cli/conversation_summaries\.db[^/]*$"],
}


def quote(value):
    value = str(value)
    if any(ord(c) < 32 for c in value):
        raise ValueError("Unsupported character in path")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def slug(name, cwd):
    """The per-folder transcript directory each CLI derives from its cwd."""
    if name == "claude":
        return ".claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", str(cwd))
    if name == "pi":
        return ".pi/agent/sessions/--" + str(cwd).strip("/").replace("/", "-") + "--"
    return None


def profile(name, cwd, state, readable=(), home=None, ports=(), hidden=()):
    """Later rules win between equally specific operations. `state` is sesh-panel's own folder."""
    home = Path(home or Path.home()).resolve()
    cwd, state = Path(cwd).resolve(), Path(state).resolve()
    read = [home / x for x in READ[name] + SHARED]
    write = [home / x for x in WRITE[name]]
    own = slug(name, cwd)
    if own:
        write.append(home / own)

    def paths(items):
        return " ".join("(subpath " + quote(x) + ")" for x in items)

    patterns = " ".join(
        '(regex #"^' + re.escape(str(home)).replace('"', '\\"') + x + '")'
        for x in WRITE_PATTERN.get(name, [])
    )
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        '(allow file-write* (subpath "/dev"))',
        # Other accounts, volumes, shared temporary files and this account's files.
        "(deny file-read-data "
        + paths(
            [
                "/Users",
                "/Volumes",
                "/private/tmp",
                "/private/var/folders",
                "/Library/WebServer",
            ]
        )
        + " "
        + paths([home, state])
        + ")",
        "(allow file-read-data " + paths(read) + ")",
        "(allow file-read-data file-write* " + paths(write) + " " + patterns + ")",
        "(allow file-read-data " + paths(Path(x).resolve() for x in readable) + ")"
        if readable
        else "",
        # After readable, to take a folder back out of one that is.
        "(deny file-read-data " + paths(Path(x).resolve() for x in hidden) + ")"
        if hidden
        else "",
        "(allow file-read-data file-write* " + paths([cwd]) + ")",
        # Rex, Docker, tmux and ssh-agent would run or authorize work outside.
        "(deny network-outbound (remote unix-socket))",
        '(allow network-outbound (literal "/private/var/run/mDNSResponder"))',
        '(deny network-outbound (remote ip "localhost:*"))',
        *(
            f'(allow network-outbound (remote ip "localhost:{int(port)}"))'
            for port in ports
        ),
        "(deny appleevent-send)",
        "(deny job-creation)",
        '(deny process-exec (literal "/bin/launchctl") (literal "/usr/bin/open") '
        '(literal "/usr/bin/osascript") (literal "/usr/bin/at") '
        '(literal "/usr/bin/crontab"))',
    ]
    return "\n".join(x for x in lines if x) + "\n"


def wrap(name, argv, cwd, state, readable=(), ports=(), hidden=()):
    """Write the profile, prove it works, then return the wrapped command.

    `ports` are the only local services the participant may reach.
    """
    if sys.platform != "darwin" or not Path(SANDBOX_EXEC).exists():
        raise RuntimeError("sandbox = true needs macOS sandbox-exec")
    cwd = Path(cwd).resolve()
    (cwd / ".tmp").mkdir(mode=0o700, exist_ok=True)
    # Both files sit beside the participant's folder, where it cannot write.
    file = cwd.parent / (cwd.name + ".sb")
    file.write_text(profile(name, cwd, state, readable, ports=ports, hidden=hidden))
    canary = cwd.parent / "canary"
    canary.write_text("outside\n")
    prefix = [SANDBOX_EXEC, "-f", str(file)]

    def attempt(*command):
        return subprocess.run(
            prefix + list(command), cwd=cwd, capture_output=True, timeout=20
        ).returncode

    if attempt("/usr/bin/touch", str(cwd / ".tmp" / "probe")):
        raise RuntimeError("Sandbox did not start. Participant not run.")
    if not attempt("/bin/cat", str(canary)) or not attempt(
        "/usr/bin/touch", str(canary)
    ):
        raise RuntimeError("Sandbox boundary failed. Participant not run.")
    return prefix + argv


def clone(source, target):
    """Copy-on-write where the volume supports it. Never follows symlinks."""
    source, target = Path(source), Path(target)
    if target.exists():
        return
    if sys.platform == "darwin":
        done = subprocess.run(
            ["/bin/cp", "-cRP", str(source), str(target)], capture_output=True
        )
        if not done.returncode:
            return
        shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, symlinks=True)
