from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from sesh_panel import core, providers, sandbox
import test_panel
from test_panel import fake


class Setup(unittest.TestCase):
    setUp = test_panel.Cases.setUp

    def configure(self, text):
        import os

        Path(os.environ["SESH_PANEL_CONFIG"]).write_text(text)

    def test_settled_at_creation(self):
        old = core.new(["pi", "codex"])
        style = core.root().parent / "style.md"
        style.write_text("---\nname: X\n---\n\nShared style.\n")
        project = core.root().parent / "project"
        project.mkdir()
        (project / "a.txt").write_text("original")
        self.configure(f'sandbox = true\nstyle_file = "{style}"\n')
        key = core.new(["pi", "codex"], files=project)
        style.write_text("Changed.")
        (project / "a.txt").write_text("changed")
        with patch.object(core, "call", side_effect=fake) as calls:
            core.submit(old, "Q", ["pi"])
            self.assertEqual(set(calls.call_args.kwargs), {"sid", "research"})
            core.submit(key, "Q", ["pi", "codex"])
            for item in calls.call_args_list[1:]:
                self.assertEqual(item.kwargs["style"].read_text(), "Shared style.\n")
                self.assertEqual(item.kwargs["boxed"], core.root())
                self.assertEqual((item.args[3] / "files/a.txt").read_text(), "original")

    def test_files_need_sandbox(self):
        with self.assertRaises(ValueError):
            core.new(["pi"], files=core.root().parent)

    def test_arguments(self):
        for name in providers.PROVIDERS:
            plain = providers.arguments(name, {})
            self.assertNotIn("danger-full-access", plain)
            self.assertNotIn("--dangerously-skip-permissions", plain)
        s = Path("/s.md")
        pi = providers.arguments("pi", {}, style=s, code=True)
        self.assertEqual(pi[pi.index("--system-prompt") + 1], "/s.md")
        self.assertIn("read,bash,edit,write", pi)
        self.assertIn(
            "--system-prompt-file", providers.arguments("claude", {}, style=s)
        )
        codex = providers.arguments("codex", {}, style=s, code=True)
        self.assertIn('model_instructions_file="/s.md"', codex)

    def test_agy_instructions_stay_out_of_the_question(self):
        context, style = core.root().parent / "c.md", core.root().parent / "s.md"
        context.write_text("Preferences.")
        style.write_text("Style.")
        work, outside = core.root() / "agy", core.root().parent / "outside"
        work.mkdir(parents=True)
        outside.write_text("untouched")
        rules = work / "AGENTS.md"
        # A participant can write in its folder, so a planted link is replaced.
        rules.symlink_to(outside)
        done = '{"type":"result","result":{"conversation_id":"b","status":"SUCCESS","response":"OK"}}'
        opts = {"context_file": str(context)}
        with patch.object(providers, "execute", return_value=(0, done, "")) as run:
            reply = providers.Reply()
            for sid in (None, "b"):
                reply = providers.call(
                    "agy", opts, "Question", work, sid, style=style, told=reply.told
                )
                self.assertEqual(reply.error, "")
                self.assertFalse(rules.is_symlink())
                text = rules.read_text()
                self.assertTrue(
                    text.startswith(f"Style.\n\n---\n\n{context.read_text()}\n\n---\n\n")
                )
                # Repeated in full on resumed turns, because the file is replaced.
                self.assertIn("Discussion only.", text)
                self.assertIn("Use no tools.", text)
                context.write_text("Edited.")
            for item in run.call_args_list:
                self.assertEqual(item.args[0][-1], "Question")
            context.write_text("x" * providers.RULES_LIMIT)
            reply = providers.call("agy", opts, "Question", work, style=style)
            self.assertIn("at most 24000", reply.error)
            self.assertEqual(run.call_count, 2)
        self.assertEqual(outside.read_text(), "untouched")
        self.assertEqual([p.name for p in work.iterdir()], ["AGENTS.md"])
        with self.assertRaises(ValueError):
            providers.arguments("codex", {"context_file": str(context)})

    def test_agy_instructions_again_after_failure(self):
        context, style = core.root().parent / "c.md", core.root().parent / "s.md"
        context.write_text("Preferences.")
        style.write_text("---\nname: s\n---\nStyle.")
        self.configure(
            f'style_file = "{style}"\n[agy]\ncontext_file = "{context}"\n'
        )
        done = '{"type":"result","result":{"conversation_id":"b","status":"SUCCESS","response":"OK"}}'
        # Failed, but with a session ID, so the next turn resumes it.
        results = [(1, done, "broken"), (0, done, ""), (0, done, "")]
        key = core.new(["agy"])
        with patch.object(providers, "execute", side_effect=results) as run:
            statuses = []
            for _ in results:
                turn = core.submit(key, "Question", ["agy"])
                statuses.append(turn["answers"]["agy"]["status"])
        self.assertEqual(statuses, ["failed", "ready", "ready"])
        argvs = [c.args[0] for c in run.call_args_list]
        self.assertNotIn("--conversation", argvs[0])
        self.assertIn("--conversation", argvs[1])
        for argv in argvs:
            self.assertEqual(argv[-1], "Question")
        rules = Path(run.call_args.args[1]) / "AGENTS.md"
        self.assertRegex(
            rules.read_text(),
            r"\AStyle\.\n\n---\n\nPreferences\.\n\n---\n\nDiscussion only",
        )

    def test_code_never_runs_unsandboxed(self):
        with (
            patch.object(sandbox, "wrap", side_effect=RuntimeError("no sandbox")),
            patch.object(providers, "execute") as execute,
        ):
            for name in providers.PROVIDERS:
                reply = providers.call(
                    name, {}, "Q", core.root() / name, boxed=core.root()
                )
                self.assertEqual(reply.error, "no sandbox")
            execute.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "Seatbelt is macOS only")
class Boundary(unittest.TestCase):
    setUp = test_panel.Cases.setUp

    def test_boundary(self):
        state = core.root().resolve()
        work = state / "work" / "k"
        for name in providers.PROVIDERS:
            (work / name).mkdir(parents=True)
            (work / name / "own").write_text(name)
        for name in providers.PROVIDERS:
            other = "pi" if name != "pi" else "codex"
            home = Path.home()

            def run(*command):
                argv = sandbox.wrap(name, list(command), work / name, state)
                return subprocess.run(
                    argv, cwd=work / name, capture_output=True, timeout=20
                ).returncode

            with self.subTest(name):
                self.assertEqual(run("/bin/cat", "own"), 0)
                self.assertEqual(run("/usr/bin/touch", "new"), 0)
                self.assertNotEqual(run("/bin/cat", f"../{other}/own"), 0)
                self.assertNotEqual(run("/usr/bin/touch", f"../{other}/own"), 0)
                self.assertNotEqual(run("/bin/mv", "own", f"../{other}/moved"), 0)
                self.assertNotEqual(run("/bin/ls", str(home)), 0)
                self.assertNotEqual(run("/bin/launchctl", "list"), 0)
                self.assertNotEqual(run("/bin/ls", ".."), 0)
                self.assertNotEqual(run("/bin/ls", "../.."), 0)
                self.assertEqual(run("/bin/pwd", "-P"), 0)
                (work / name / "link").symlink_to(work / other / "own")
                self.assertNotEqual(run("/bin/cat", "link"), 0)

    def test_no_listing_above_the_folder(self):
        """The real state folder is inside home, unlike the other tests."""
        home = Path.home().resolve()
        text = sandbox.profile("pi", home / "s/work/k/pi", home / "s")
        self.assertNotIn("(literal " + sandbox.quote(home), text)
        self.assertIn("/Library/WebServer", text)

    def test_broken_profile_stops(self):
        cwd = core.root() / "work/k/pi"
        cwd.mkdir(parents=True)
        for text in ("(version 1)(allow default)", "not a profile"):
            with patch.object(sandbox, "profile", return_value=text):
                with self.assertRaises(RuntimeError):
                    sandbox.wrap("pi", ["/usr/bin/true"], cwd, core.root())
