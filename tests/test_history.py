import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import urllib.request

from sesh_panel import core, history, providers, sandbox
import test_panel
from test_panel import fake

# Records its arguments, then answers from rows.json as sesh would.
FAKE = """#!{python}
import json, re, subprocess, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
with (here / "calls").open("a") as f:
    f.write(json.dumps(args) + "\\n")
rows = json.loads((here / "rows.json").read_text())
if args[0] == "refresh":
    print("{{}}")
elif args[0] == "messages":
    print(json.dumps({{"messages": [args[-1]]}}))
else:
    if args[0] == "search":
        # As sesh does, with nothing to mark the query as text.
        subprocess.run(["rg", args[-1], str(here / "rows.json")], capture_output=True)
        rows = [r for r in rows if re.search(args[-1], r["text"])]
    print(json.dumps(rows))
"""


def row(id, text="", project="/p", forked=None):
    return dict(
        id=id, text=text, project_path=project, forked_from=forked, provider="codex"
    )


class History(unittest.TestCase):
    def setUp(self):
        test_panel.Cases.setUp(self)
        self.bin = core.root().parent / "bin"
        self.bin.mkdir()
        program = self.bin / "sesh"
        program.write_text(FAKE.format(python=sys.executable))
        program.chmod(0o755)
        path = str(self.bin) + os.pathsep + os.environ["PATH"]
        env = patch.dict(os.environ, {"PATH": path, "SESH_AGGREGATION_ROOT": "/x"})
        env.start()
        self.addCleanup(env.stop)
        self.rows(
            row("panel", "answer"),
            row("unrecorded", "answer", "/state/work/panel/agy"),
            row("member", "answer"),
            row("unplaced", "answer", "/h/.gemini/antigravity-cli/brain"),
            row("discussion", "answer in panel"),
            row("quotes-member", "answer from member"),
            row("fork", "answer", forked="panel"),
            row("fork-of-fork", "answer", forked="fork"),
            row("past", "answer"),
            row("older", "answer"),
        )

    def rows(self, *rows):
        (self.bin / "rows.json").write_text(json.dumps(rows))

    def calls(self):
        return [json.loads(x) for x in (self.bin / "calls").read_text().splitlines()]

    def ask(self, port, **request):
        url = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(url, json.dumps(request).encode(), 30) as r:
            return json.load(r)

    def gate(self, port=None):
        return history.gate(lambda: ["panel", "member"], port)

    def test_leaves_out_this_panel(self):
        with self.gate() as port:
            for request in ({"action": "search", "query": "answer"}, {"action": "sessions"}):
                found = [x["id"] for x in self.ask(port, **request)["result"]]
                self.assertEqual(found, ["past", "older"])
            # Hidden sessions come first here and must not use up the limit.
            found = self.ask(port, action="search", query="answer", limit=1)["result"]
            self.assertEqual([x["id"] for x in found], ["past"])
            for sid in ("panel", "member", "unrecorded", "discussion", "fork", "last"):
                reply = self.ask(port, action="messages", id=sid)
                self.assertIn("No such session", reply["error"], sid)
            reply = self.ask(port, action="messages", id="past", tools=True)
            self.assertEqual(reply["result"], {"messages": ["past"]})
        read = [x for x in self.calls() if x[0] == "messages"]
        self.assertEqual(
            read,
            [["messages", "--provider=codex", "--limit=20", "--offset=0",
              "--include-tools", "--", "past"]],
        )  # fmt: skip

    def test_only_reads(self):
        with self.gate() as port:
            for request in (
                {"action": "delete", "id": "past"},
                {"action": "resume", "id": "past"},
                {"action": ["search"]},
                {},
                {"action": "search"},
                {"action": "search", "query": 3},
                {"action": "search", "query": "x", "aggregation_root": "/"},
                {"action": "sessions", "project": ["--x"]},
                {"action": "sessions", "limit": True},
                {"action": "sessions", "limit": 10**6},
                {"action": "messages", "id": "past", "offset": -1},
                {"action": "messages", "id": ["past"]},
            ):
                self.assertTrue(self.ask(port, **request)["error"], request)
            self.ask(port, action="search", query="--limit", project="--ungrouped")
        self.assertEqual(
            self.calls()[-1],
            ["search", "--ungrouped", "--project=--ungrouped", "--", "[-]-limit"],
        )
        self.assertLessEqual(
            {x[0] for x in self.calls()}, {"refresh", "search", "sessions"}
        )

    def test_query_cannot_run_a_program(self):
        marker = self.bin / "marker"
        program = self.bin / "pre"
        program.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        program.chmod(0o755)
        query = f"--pre={program}"
        subprocess.run(["rg", query, "x", str(self.bin / "rows.json")])
        self.assertTrue(marker.exists(), "ripgrep no longer runs it: test is moot")
        marker.unlink()
        self.rows(row("past", f"text {query}"))
        with self.gate() as port:
            reply = self.ask(port, action="search", query=query)
        self.assertEqual([x["id"] for x in reply["result"]], ["past"])
        self.assertFalse(marker.exists())

    def test_needs_ripgrep(self):
        which = shutil.which
        with (
            patch.object(
                history.shutil, "which",
                side_effect=lambda x, **k: None if x == "rg" else which(x, **k),
            ),
            self.gate() as port,
        ):  # fmt: skip
            self.assertIn("ripgrep", self.ask(port, action="sessions")["error"])

    def test_failure_shows_nothing(self):
        """If the panel's own sessions cannot be worked out, no session is returned."""
        (self.bin / "sesh").write_text("#!/bin/sh\n[ $1 = search ] && exit 1\necho '[]'\n")
        with self.gate() as port:
            reply = self.ask(port, action="sessions")
        self.assertIsNone(reply["result"])
        self.assertIn("sesh", reply["error"])

    def test_settled_at_creation(self):
        config = Path(os.environ["SESH_PANEL_CONFIG"])
        notes = core.root().parent / "notes"
        (notes / "archive").mkdir(parents=True)
        config.write_text(
            f'sandbox = true\nsesh = true\nreadable = ["{notes}"]\n'
            f'hidden = ["{notes}/archive"]\n'
        )
        key = core.new(["codex"])
        with patch.object(core, "call", side_effect=fake) as calls:
            core.submit(key, "Q", ["codex"])
        options = calls.call_args.kwargs
        self.assertEqual(options["hidden"], [str((notes / "archive").resolve())])
        self.assertEqual(options["sesh"](), [key, "codex-id"])
        for text in ("sesh = true\n", 'hidden = ["/tmp"]\n'):
            config.write_text(text)
            with self.assertRaises(ValueError):
                core.config()

    def test_prompt(self):
        Path(os.environ["SESH_PANEL_CONFIG"]).write_text("sandbox = true\nsesh = true\n")
        key = core.new(["codex"])
        lines = [
            {"type": "thread.started", "thread_id": "native"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "A"}},
            {"type": "turn.completed"},
        ]
        good = (0, "\n".join(map(json.dumps, lines)), "")

        def turn():
            with (
                patch.object(sandbox, "wrap", side_effect=lambda n, argv, *a: argv) as wrap,
                patch.object(providers, "execute", return_value=good) as run,
            ):
                core.submit(key, "Q", ["codex"])
            port = core.load(key)["told"]["codex"]["sesh_port"]
            self.assertEqual(wrap.call_args.args[5], [port])
            return port, run.call_args.args[0][-1]

        port, prompt = turn()
        self.assertIn(f"http://127.0.0.1:{port}. ", prompt)
        self.assertIn('{"action":"search",', prompt)
        self.assertEqual(turn(), (port, "Q"))
        with self.gate(port):
            moved, prompt = turn()
        self.assertNotEqual(moved, port)
        self.assertEqual(
            prompt, f"Q\n\nSession lookup has moved to http://127.0.0.1:{moved}."
        )

    @unittest.skipUnless(sys.platform == "darwin", "Seatbelt is macOS only")
    def test_hidden_folder(self):
        state = core.root().resolve()
        notes = state / "notes"
        (notes / "archive").mkdir(parents=True)
        (notes / "a.md").write_text("Open.")
        (notes / "archive/b.md").write_text("Hidden.")
        for name in providers.PROVIDERS:
            cwd = state / "work/k" / name
            cwd.mkdir(parents=True)
            (cwd / "link").symlink_to(notes / "archive/b.md")
            argv = sandbox.wrap(name, [], cwd, state, [notes], [], [notes / "archive"])

            def run(*command):
                return subprocess.run(
                    argv + list(command), cwd=cwd, capture_output=True, timeout=20
                ).returncode

            with self.subTest(name):
                self.assertEqual(run("/bin/cat", str(notes / "a.md")), 0)
                self.assertNotEqual(run("/bin/cat", str(notes / "archive/b.md")), 0)
                self.assertNotEqual(run("/bin/cat", str(notes / "ARCHIVE/b.md")), 0)
                self.assertNotEqual(run("/bin/ls", str(notes / "archive")), 0)
                self.assertNotEqual(run("/bin/cat", "link"), 0)
                self.assertNotEqual(run("/usr/bin/touch", str(notes / "a.md")), 0)


if __name__ == "__main__":
    unittest.main()
