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
                (work / name / "link").symlink_to(work / other / "own")
                self.assertNotEqual(run("/bin/cat", "link"), 0)

    def test_broken_profile_stops(self):
        cwd = core.root() / "work/k/pi"
        cwd.mkdir(parents=True)
        for text in ("(version 1)(allow default)", "not a profile"):
            with patch.object(sandbox, "profile", return_value=text):
                with self.assertRaises(RuntimeError):
                    sandbox.wrap("pi", ["/usr/bin/true"], cwd, core.root())
