from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
import urllib.request

from sesh_panel import anki, core, providers, sandbox
import test_panel
from test_panel import fake


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers["Content-Length"])
        self.server.seen.append(json.loads(self.rfile.read(size)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"result": ["Deck"], "error": null}')

    def log_message(self, *args):
        pass


class Background(unittest.TestCase):
    def setUp(self):
        test_panel.Cases.setUp(self)
        self.server = HTTPServer(("127.0.0.1", 0), Upstream)
        self.server.seen = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def ask(self, port, raw, headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}", raw.encode(), headers or {}
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_gate_only_reads(self):
        with anki.gate(self.url) as port:
            reply = self.ask(port, '{"action":"deckNames","version":6}')
            self.assertEqual(reply["result"], ["Deck"])
            for raw in (
                '{"action":"deleteNotes","params":{"notes":[1]}}',
                '{"action":"multi","params":{"actions":[{"action":"deleteNotes"}]}}',
                '{"action":["deckNames"]}',
                '{"action":"deckNames","action":"updateNoteFields"}',
                "[]",
                "not json",
            ):
                self.assertTrue(self.ask(port, raw)["error"], raw)
            origin = {"Origin": "https://example.com"}
            self.assertTrue(self.ask(port, '{"action":"deckNames"}', origin)["error"])
        self.assertEqual([x["action"] for x in self.server.seen], ["deckNames"])

    def test_gate_reports_closed_anki(self):
        with anki.gate("http://127.0.0.1:1") as port:
            self.assertIn("Anki", self.ask(port, '{"action":"version"}')["error"])

    def test_settled_at_creation(self):
        config = Path(os.environ["SESH_PANEL_CONFIG"])
        note = core.root().parent / "note.md"
        note.write_text("About me.")
        old = core.new(["codex"])
        config.write_text(f'sandbox = true\nanki = true\nreadable = ["{note}"]\n')
        key = core.new(["codex"])
        with patch.object(core, "call", side_effect=fake) as calls:
            core.submit(old, "Q", ["codex"])
            self.assertEqual(set(calls.call_args.kwargs), {"sid", "research"})
            core.submit(key, "Q", ["codex"])
            self.assertEqual(calls.call_args.kwargs["background"], [str(note.resolve())])
            self.assertTrue(calls.call_args.kwargs["anki"])
        config.write_text("anki = true\n")
        with self.assertRaises(ValueError):
            core.config()

    def test_prompt_names_them(self):
        with (
            patch.object(sandbox, "wrap", side_effect=lambda n, argv, *a: argv) as wrap,
            patch.object(providers, "execute", return_value=(0, "", "")) as run,
        ):
            providers.call(
                "codex", {}, "Q", core.root() / "codex", boxed=core.root(),
                background=["/x/note.md"], anki=True,
            )  # fmt: skip
        (port,) = wrap.call_args.args[5]
        self.assertIn("/x/note.md", wrap.call_args.args[4])
        self.assertIn("/x/note.md", run.call_args.args[0][-1])
        self.assertIn(f"http://127.0.0.1:{port} ", run.call_args.args[0][-1])

    def test_gate_keeps_its_port(self):
        with anki.gate(self.url) as port:
            with anki.gate(self.url, port) as other:
                self.assertNotEqual(other, port)
                self.assertEqual(self.ask(other, '{"action":"deckNames"}')["result"], ["Deck"])
        with anki.gate(self.url, port) as again:
            self.assertEqual(again, port)
            self.assertEqual(self.ask(again, '{"action":"deckNames"}')["result"], ["Deck"])
        with anki.gate(self.url, port) as again:
            self.assertEqual(again, port)

    def test_later_turns_send_only_changes(self):
        Path(os.environ["SESH_PANEL_CONFIG"]).write_text("sandbox = true\nanki = true\n")
        key = core.new(["codex"])
        good = [
            {"type": "thread.started", "thread_id": "native"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "A"}},
            {"type": "turn.completed"},
        ]
        good = (0, "\n".join(map(json.dumps, good)), "")

        def turn(result=good, **options):
            with (
                patch.object(sandbox, "wrap", side_effect=lambda n, argv, *a: argv),
                patch.object(providers, "execute", return_value=result) as run,
            ):
                answer = core.submit(key, "Q", ["codex"], **options)["answers"]["codex"]
            self.assertEqual(answer["status"], "failed" if result[0] else "ready", answer)
            return run.call_args.args[0][-1]

        # A failed first turn does not count as having been told.
        self.assertIn("one of several agents", turn((1, "", "broken")))
        first = turn()
        self.assertIn("one of several agents", first)
        port = core.load(key)["told"]["codex"]["port"]
        self.assertIn(f"http://127.0.0.1:{port} ", first)
        self.assertEqual(turn(), "Q")
        web = turn(research=True)
        self.assertTrue(web.startswith("Q\n\nUse web search"), web)
        self.assertNotIn("Anki", web)
        self.assertEqual(turn(research=True), "Q")
        with anki.gate(self.url, port) as taken:
            self.assertEqual(taken, port)
            moved = turn(research=True)
        port = core.load(key)["told"]["codex"]["port"]
        self.assertNotEqual(port, taken)
        self.assertEqual(moved, f"Q\n\nAnkiConnect has moved to http://127.0.0.1:{port}.")
        self.assertEqual(turn(research=True), "Q")
        # A failed prompt may be in the history, so changing back is not "no change".
        self.assertEqual(turn(), "Q\n\nDo not use the web.")
        self.assertIn("Use web search", turn((1, "", "broken"), research=True))
        after = turn()
        self.assertIn("one of several agents", after)
        self.assertIn("Do not use the web.", after)
        port = core.load(key)["told"]["codex"]["port"]
        self.assertIn(f"http://127.0.0.1:{port} ", after)
        with anki.gate(self.url, port):
            self.assertIn("has moved", turn((1, "", "broken")))
        after = turn()
        port = core.load(key)["told"]["codex"]["port"]
        self.assertIn(f"http://127.0.0.1:{port} ", after)
        self.assertEqual(turn(), "Q")
        # Nor does a turn that dies before it can record anything.
        with patch.object(core, "call", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                core.submit(key, "Q", ["codex"])
        self.assertIn("one of several agents", turn())

    def test_gate_leaves_a_port_open_on_all_interfaces(self):
        with HTTPServer(("0.0.0.0", 0), Upstream) as other:
            with anki.gate(self.url, other.server_address[1]) as port:
                self.assertNotEqual(port, other.server_address[1])

    @unittest.skipUnless(sys.platform == "darwin", "Seatbelt is macOS only")
    def test_boundary(self):
        state = core.root().resolve()
        about = state / "about"
        about.mkdir(parents=True)
        (about / "note.md").write_text("About me.")
        (state / "private.md").write_text("Private.")
        for name in providers.PROVIDERS:
            cwd = state / "work/k" / name
            cwd.mkdir(parents=True)
            with anki.gate(self.url) as port, self.subTest(name):

                def run(*command):
                    argv = sandbox.wrap(name, list(command), cwd, state, [about], [port])
                    return subprocess.run(
                        argv, cwd=cwd, capture_output=True, timeout=20
                    ).returncode

                def curl(url):
                    return run("/usr/bin/curl", "-sfm5", "-d", '{"action":"version"}', url)

                self.assertEqual(run("/bin/cat", str(about / "note.md")), 0)
                self.assertNotEqual(run("/usr/bin/touch", str(about / "note.md")), 0)
                self.assertNotEqual(run("/bin/cat", str(state / "private.md")), 0)
                self.assertEqual(curl(f"http://127.0.0.1:{port}"), 0)
                # The unfiltered service stays out of reach.
                self.assertNotEqual(curl(self.url), 0)
