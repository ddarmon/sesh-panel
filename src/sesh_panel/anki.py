"""Read-only gate to AnkiConnect, which itself also edits and deletes cards."""

import json
import urllib.request

from .gate import Handler as Base, serve

UPSTREAM = "http://127.0.0.1:8765"
# `multi` stays out: it can carry any other action.
ACTIONS = (
    "version",
    "deckNames",
    "findNotes",
    "notesInfo",
    "findCards",
    "cardsInfo",
    "getTags",
    "modelNames",
    "modelFieldNames",
    "getIntervals",
    "getReviewsOfCards",
)


class Handler(Base):
    def answer(self, request):
        if request.get("action") not in ACTIONS:
            raise ValueError("Read-only. Allowed actions: " + ", ".join(ACTIONS))
        # Rebuilt from the parsed request, so Anki sees only what was checked.
        body = {
            "action": request["action"],
            "version": request.get("version", 6),
            "params": request.get("params") or {},
        }
        upstream = urllib.request.Request(
            self.server.upstream,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(upstream, timeout=30) as response:
                return response.read()
        except OSError:
            raise ValueError("Cannot reach Anki. Is it open?") from None


def gate(upstream=UPSTREAM, port=None):
    """Serve on loopback for one turn and yield the port: `port` if free, else another."""
    return serve(Handler, port, upstream=upstream)
