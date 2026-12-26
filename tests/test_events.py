import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sesh_panel.providers import call


class NativeCompletion(unittest.TestCase):
    def parse(self, provider, events, code=0, **kwargs):
        out = "\n".join(json.dumps(e) for e in events)
        with (
            tempfile.TemporaryDirectory() as cwd,
            patch("sesh_panel.providers.execute", return_value=(code, out, "")),
        ):
            return call(provider, {}, "test", cwd, **kwargs)

    def test_claude(self):
        for error in (False, True):
            result = self.parse(
                "claude",
                [
                    dict(
                        type="result",
                        session_id="x",
                        subtype="success",
                        result="text",
                        is_error=error,
                    )
                ],
            )
            self.assertEqual(bool(result.error), error)
            self.assertEqual(result.answer, "" if error else "text")

    def test_pi_failed_even_at_exit_zero(self):
        result = self.parse(
            "pi",
            [
                dict(type="session", id="x"),
                dict(
                    type="message_end",
                    message=dict(
                        role="assistant",
                        stopReason="error",
                        errorMessage="server asleep",
                        content=[],
                    ),
                ),
                dict(type="agent_settled"),
            ],
        )
        self.assertEqual(result.error, "server asleep")
        self.assertFalse(result.answer)

    def test_codex_requires_final_event(self):
        start = dict(type="thread.started", thread_id="id")
        answer = dict(
            type="item.completed",
            item=dict(type="agent_message", text="text", phase="final_answer"),
        )
        end = dict(type="turn.completed")
        self.assertTrue(self.parse("codex", [start, answer]).error)
        self.assertEqual(self.parse("codex", [start, answer, end]).answer, "text")
        self.assertTrue(
            self.parse("codex", [start, answer, end], sid="different").error
        )
        self.assertTrue(self.parse("codex", [start, answer, end], code=1).error)

    def test_agy_failed(self):
        result = self.parse(
            "agy",
            [
                dict(
                    event="result",
                    result=dict(conversation_id="id", response="text", status="ERROR"),
                )
            ],
        )
        self.assertTrue(result.error)

    def test_no_default_timeout(self):
        with patch("sesh_panel.providers.execute", return_value=(0, "", "")) as run:
            for mode in ({}, {"research": True}, {"ephemeral": True}):
                call("claude", {}, "test", ".", **mode)
                self.assertIsNone(run.call_args.args[2])

    def test_timeout_is_a_result(self):
        with patch(
            "sesh_panel.providers.execute", side_effect=subprocess.TimeoutExpired([], 1)
        ) as run:
            result = call("codex", {"timeout": 1}, "test", ".")
            self.assertEqual(run.call_args.args[2], 1)
            self.assertEqual(result.error, "Timed out")
