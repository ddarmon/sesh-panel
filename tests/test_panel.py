import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sesh_panel import core, providers
from sesh_panel.cli import native
from sesh_panel.ui import Panel


def fake(name, opts, question, cwd, sid=None, **kwargs):
    return providers.Reply(sid or name + "-id", "Answer from " + name, complete=True)


class Cases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        cfg = path / "config.toml"
        cfg.write_text('reviewer = "pi"\nobserver = true\n')
        env = patch.dict(
            os.environ,
            {"SESH_PANEL_HOME": str(path / "state"), "SESH_PANEL_CONFIG": str(cfg)},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_effort(self):
        for name, flag in (("pi", "--thinking"), ("claude", "--effort")):
            argv = providers.arguments(name, {})
            self.assertEqual(argv[argv.index(flag) + 1], "medium")
            self.assertNotIn("--max-turns", argv)
        self.assertIn(
            'model_reasoning_effort="medium"', providers.arguments("codex", {})
        )
        argv = providers.arguments("agy", {"model": "gemini-x-high", "effort": "max"})
        self.assertEqual(argv[1:5], ["--model", "gemini-x", "--effort", "xhigh"])
        with self.assertRaises(ValueError):
            providers.arguments("claude", {"effort": "extreme"})
        msg = dict(
            provider="pi", session="abc", question="Q", answer="A", source_id="entry"
        )
        with patch.object(core, "call", side_effect=fake) as calls:
            with self.assertRaises(ValueError):
                native(dict(msg, effort="extreme"), core.config())
            native(dict(msg, effort="max"), core.config())
            levels = [c.args[1].get("effort") for c in calls.call_args_list]
            # Three peers take the override. Both reviewer calls keep the config.
            self.assertEqual(levels, ["max"] * 3 + [None] * 2)

    def test_native(self):
        msg = dict(
            provider="pi", session="abc", question="Q", answer="A", source_id="entry"
        )
        with patch.object(core, "call", side_effect=fake) as calls:
            turn = native(msg, core.config())["turn"]
            self.assertEqual(turn["note"], "Answer from pi")
            self.assertEqual(calls.call_count, 5)
            self.assertTrue(all("A" not in x.args[2] for x in calls.call_args_list[:3]))
            with self.assertRaises(ValueError):
                native(msg, core.config())
            core.promote("abc", 0, "claude", "Answer from", True)
            core.submit("abc", "Follow-up", ["codex"])
            follow = calls.call_args_list[-1]
            self.assertEqual(follow.kwargs["sid"], "codex-id")
            self.assertIn("anonymous", follow.args[2])
            self.assertNotIn("claude", follow.args[2])
            self.assertEqual(
                json.loads((core.root() / "groups/abc.json").read_text())["members"],
                {
                    "pi": "abc",
                    "codex": "codex-id",
                    "claude": "claude-id",
                    "agy": "agy-id",
                },
            )

    def test_late_participant_and_known(self):
        msg = dict(
            provider="pi", session="abc", question="Q", answer="A", source_id="entry"
        )
        with patch.object(core, "call", side_effect=fake):
            native(dict(msg, peers=["claude", "codex"]), core.config())
            core.promote("abc", 0, "claude", "Answer from", True)
            row = native(dict(msg, peers=["agy"]), core.config())["turn"]
            self.assertEqual(len(core.load("abc")["rounds"]), 1)
            self.assertEqual(len(row["answers"]), 4)
            self.assertEqual(row["shared"], [])
            core.remember("abc", row["id"])
            next_turn = core.submit("abc", "Different", ["codex"], observe=True)
            self.assertNotIn("note", next_turn)

    def test_review_context(self):
        key = core.new(["pi", "codex"])
        with patch.object(core, "call", side_effect=fake) as calls:
            core.submit(key, "Earlier example", ["pi", "codex"])
            core.submit(key, "How many?", ["pi", "codex"], observe=True)
            self.assertIn("Earlier example", calls.call_args_list[-1].args[2])
            with patch.object(core, "config", return_value={"reviewer": "claude"}):
                core.review(key, core.load(key)["rounds"][-1]["id"], "note")
                self.assertNotIn("Earlier example", calls.call_args_list[-1].args[2])

    def test_synthesis_is_marked_as_running(self):
        def turn():
            return core.load(key)["rounds"][0]

        async def from_the_ui():
            app = Panel(key)
            async with app.run_test() as pilot:
                app.command("/synthesize")
                await app.workers.wait_for_complete()
                await pilot.pause()
                return app.notice

        def during(*args, **kwargs):
            seen.append(turn().get("running"))
            with self.assertRaisesRegex(ValueError, "Wait for this turn"):
                core.synthesize(key, turn()["id"])
            return fake(*args, **kwargs)

        seen = []
        key = core.new(["pi", "codex"])
        with patch.object(core, "call", side_effect=fake):
            core.submit(key, "Question", ["pi", "codex"])
        with patch.object(core, "call", side_effect=during):
            self.assertEqual(asyncio.run(from_the_ui()), "")
        self.assertEqual(seen, [os.getpid()])
        self.assertEqual(turn()["synthesis"], "Answer from pi")
        self.assertNotIn("running", turn())

        with patch.object(core, "call", side_effect=OSError("no reviewer")):
            self.assertEqual(asyncio.run(from_the_ui()), "no reviewer")
        self.assertNotIn("running", turn())

        # A crash left the mark. A process that has ended does not block a retry.
        ended = subprocess.Popen(["true"])
        ended.wait()
        with core.edit(key) as state:
            state["rounds"][0]["running"] = ended.pid
        with patch.object(core, "call", side_effect=fake):
            core.synthesize(key, turn()["id"])
        self.assertNotIn("running", turn())

    def test_mixed_results(self):
        key = core.new(["pi", "agy"])
        with patch.object(
            providers,
            "execute",
            side_effect=lambda argv, *a: (
                0,
                '{"type":"session","id":"a"}\n{"type":"agent_settled"}',
                "",
            )
            if argv[0] == "pi"
            else (
                0,
                '{"event":"result","result":{"conversation_id":"b","status":"SUCCESS","response":"OK"}}',
                "",
            ),
        ):
            turn = core.submit(key, "Q", ["pi", "agy"])
        self.assertEqual(turn["answers"]["pi"]["status"], "failed")
        self.assertEqual(turn["answers"]["agy"]["text"], "OK")

    def test_live_dispatch(self):
        from threading import Event

        sent = Event()
        msg = dict(
            provider="pi",
            session="aaa",
            question="Question",
            source_id="pending",
            peers=["claude"],
        )

        def peer(*args, **kwargs):
            if args[0] == "claude":
                self.assertEqual(args[2], "Question")
                sent.set()
            return fake(*args, **kwargs)

        def finish():
            self.assertTrue(sent.wait(2))
            self.assertEqual(
                core.load("aaa")["rounds"][0]["answers"]["pi"]["status"], "working"
            )
            return dict(source_id="real", answer="Private native answer")

        with patch.object(core, "call", side_effect=peer):
            turn = native(msg, core.config(), finish)["turn"]
            self.assertEqual(turn["source_id"], "real")
            self.assertEqual(turn["answers"]["pi"]["status"], "ready")
            with self.assertRaises(ValueError):
                native(
                    dict(msg, source_id="real", answer="Private native answer"),
                    core.config(),
                )
            interrupted = native(msg, core.config(), lambda: {})["turn"]
            self.assertEqual(interrupted["answers"]["pi"]["status"], "failed")
            self.assertEqual(interrupted["answers"]["claude"]["status"], "ready")

    def test_scoped_context_and_web(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "prompt"
            opts = {"context_file": str(file)}
            with self.assertRaises(FileNotFoundError):
                providers.arguments("pi", opts)
            file.write_text("secret marker")
            for name in ("pi", "claude"):
                args = providers.arguments(name, opts)
                self.assertIn(str(file.resolve()), args)
                self.assertNotIn("secret marker", args)
                self.assertNotIn(
                    str(file.resolve()), providers.arguments(name, opts, ephemeral=True)
                )
            self.assertIn(
                "--restricted", providers.arguments("claude", opts, research=True)
            )
            self.assertIn(
                "WebSearch,WebFetch", providers.arguments("claude", opts, research=True)
            )
            self.assertIn(
                'web_search="live"', providers.arguments("codex", {}, research=True)
            )
            self.assertIn(
                "web_search,web_fetch",
                providers.arguments("pi", dict(web_extension="test"), research=True),
            )

    def test_routes(self):
        self.assertNotIn("--no-subagents", providers.arguments("codex", {}, "abc"))
        self.assertIn(
            "--no-session-persistence",
            providers.arguments("claude", {}, ephemeral=True),
        )
        self.assertNotIn("OPENAI_API_KEY", providers.environment())
        with self.assertRaises(ValueError):
            core.load("../other")
        with self.assertRaises(ValueError):
            providers.arguments("agy", {}, ephemeral=True)

    def test_ui(self):
        async def exercise():
            key = core.new(["pi", "codex"])
            app = Panel(key)
            async with app.run_test(size=(110, 32)) as pilot:
                app.command("@all test")
                await pilot.pause(0.6)
                self.assertEqual(len(app.turn["answers"]), 2)
                for cmd in (
                    "/compare",
                    "/blind",
                    "/rate A",
                    "/summary",
                    "/share pi Answer",
                    "/context",
                    "/remove 1",
                    "/prev",
                    "/next",
                    "/focus codex",
                    "/help",
                ):
                    app.command(cmd)
                    await pilot.pause(0.02)
                self.assertFalse(core.load(key)["shared"])
                core.submit(key, "Another turn", ["pi"])
                app.update_page(True)
                await pilot.press("ctrl+left", "ctrl+p")
                self.assertEqual((app.index, app.mode), (0, "compare"))
                await pilot.press("ctrl+right")
                self.assertEqual(app.index, -1)

        with patch.object(core, "call", side_effect=fake):
            asyncio.run(exercise())
