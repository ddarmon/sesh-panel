import random
import re
from rich.console import Group
from rich.markdown import Markdown
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Input, Static

from . import core


def clean(text):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


HELP = """**Conversation**   Plain text goes to the focused participant. Use
`@claude @codex question` or `@all question` for one turn.
`/focus pi` changes focus. `/on` broadcasts until `/off`.
`/research` toggles web tools. `/observer` toggles additional notes.

**Read**   `/prev` and `/next` move through rounds. `/compare` shows all
answers. `/summary` shows differences. `/synthesize` requests an integrated
answer from the configured reviewer. `/blind` shuffles and hides labels.

**Share**   `/share claude exact passage` or `/anon claude exact passage`
adds a quote to future panel prompts. Omit the passage to share a whole answer.
`/context` lists quotes. `/remove 1` withdraws one from future prompts only.

**Feedback**   `/rate my assessment` saves a private note for this round.
`/dismiss` hides this observer note. `/known` suppresses its topic in this conversation. `/quit` leaves the panel.
The native lead stays in its original CLI. A companion never types into it."""


class Panel(App):
    CSS = """
    Screen {background: #10191c; color: #e2eeea}
    #top {background: #193132; color: #8de1c0; height: auto; padding: 1 2}
    #reading {height: 1fr; padding: 1 3}
    #body {height: auto}
    #hint {height: auto; color: #ecce8d; padding: 0 2}
    Input {border: tall #32645d; background: #122325; margin: 0 1}
    Input:focus {border: tall #65c7a5}
    """
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        ("ctrl+q", "quit", "Close"),
        Binding("ctrl+left", "previous", "Previous", priority=True),
        Binding("ctrl+right", "next", "Next", priority=True),
        Binding("ctrl+p", "compare", "Compare", priority=True),
    ]

    def __init__(self, key):
        super().__init__()
        self.key = key
        self.state = core.load(key)
        self.focused_name = self.state["lead"]
        self.index = -1
        self.mode = "focus"
        self.broadcast = False
        self.research = core.config().get("research", False)
        self.reviewer = core.config()["reviewer"]
        self.observer = core.config().get("observer", False)
        self.blind = []
        self.notice = ""
        self.version = None

    def compose(self) -> ComposeResult:
        yield Static(id="top", markup=False)
        with VerticalScroll(id="reading"):
            yield Static(id="body", markup=False)
        yield Static(id="hint", markup=False)
        yield Input(placeholder="Ask a question or type /help")

    def on_mount(self):
        self.query_one(Input).focus()
        self.update_page(True)
        self.set_interval(0.4, self.update_page)

    @property
    def turn(self):
        rounds = self.state["rounds"]
        return rounds[self.index] if rounds else {}

    def update_page(self, force=False):
        stamp = (core.path(self.key).stat().st_mtime_ns, self.size.width)
        if not force and self.version == stamp:
            return
        self.version = stamp
        self.state = core.load(self.key)
        turn = self.turn
        choices = turn.get("answers", {})
        count = len(self.state["rounds"])
        pos = count if self.index < 0 else self.index + 1
        label = "   ".join(
            ("▸ " if p == self.focused_name else "")
            + p
            + " "
            + choices.get(p, {}).get("status", "–")
            for p in self.state["members"]
        )
        if self.mode == "blind":
            label = "Blind comparison"
        self.query_one("#top", Static).update(
            f"sesh-panel   /   {self.key[:8]}   /   {pos} of {count}     {label}"
        )
        view = []
        if self.mode == "help":
            view.append(Markdown(HELP))
        elif self.mode == "context":
            view.append(Text("Shared on future panel turns", style="bold #8de1c0"))
            for n, item in enumerate(core.context(self.state), 1):
                view.append(Text(f"\n{n}   {item['source']}\n{clean(item['text'])}"))
        elif not turn:
            view.append(
                Markdown(
                    "## Start a conversation\n\nUse **@all** followed by your "
                    "question to compare independent answers. Use **/help** for controls."
                )
            )
        else:
            view.append(Text(clean(turn["question"]) + "\n", style="bold #a4e2cf"))
            if self.mode in ("compare", "blind"):
                names = self.blind if self.mode == "blind" else list(choices)
                table = Table(expand=True, show_edge=False, padding=(0, 1))
                cells = []
                for n, p in enumerate(names):
                    heading = chr(65 + n) if self.mode == "blind" else p
                    answer = self.answer(choices.get(p, {}))
                    if self.size.width >= 38 * len(names):
                        table.add_column(heading, ratio=1)
                        cells.append(answer)
                    else:
                        view.extend([Text("\n" + heading, style="bold cyan"), answer])
                if cells:
                    table.add_row(*cells)
                    view.append(table)
            elif self.mode in ("comparison", "synthesis"):
                view.append(Markdown(clean(turn.get(self.mode, "No review yet."))))
            else:
                view.append(self.answer(choices.get(self.focused_name, {})))
                if turn.get("comparison"):
                    view.extend(
                        [
                            Text("\nOther perspectives", style="bold cyan"),
                            Markdown(clean(turn["comparison"])),
                        ]
                    )
            if self.mode != "blind":
                if turn.get("note") and not turn.get("dismissed"):
                    view.append(
                        Text("\nHeads up   " + clean(turn["note"]), style="#ecce8d")
                    )
                if turn.get("review_error"):
                    view.append(
                        Text("\nReview failed   " + clean(turn["review_error"]))
                    )
                if turn.get("rating"):
                    view.append(Text("\nYour note   " + clean(turn["rating"])))
        self.query_one("#body", Static).update(Group(*view))
        target = "all peers" if self.broadcast else self.focused_name
        if target == self.state["native"]:
            target += " (use native CLI)"
        flags = ("web" if self.research else "discussion") + (
            " · observer" if self.observer else ""
        )
        if self.reviewer:
            flags += " · review " + self.reviewer
        if turn.get("running"):
            flags += " · processing"
        self.query_one("#hint", Static).update(
            clean(self.notice)
            or f"To {target}   ·   {flags}   ·   {len(self.state['shared'])} shared"
            "   ·   /compare   /help   Ctrl+Q"
        )
        if force:
            self.query_one("#reading").scroll_home(animate=False)

    @staticmethod
    def answer(item):
        if item.get("text"):
            return Markdown(clean(item["text"]))
        return Text(
            clean(
                item.get("error") or item.get("status") or "No response in this round."
            )
        )

    def action_previous(self):
        self.command("/prev")

    def action_next(self):
        self.command("/next")

    def action_compare(self):
        self.command("/compare")

    def on_input_submitted(self, event: Input.Submitted):
        try:
            self.command(event.value.strip())
            event.input.value = ""
        except (KeyError, IndexError, ValueError, OSError) as exc:
            self.notice = str(exc)
            self.update_page(True)

    def background(self, fn, *args, **kwargs):
        def run():
            try:
                fn(*args, **kwargs)
            except Exception as exc:
                self.call_from_thread(setattr, self, "notice", str(exc))
                self.call_from_thread(self.update_page, True)
            self.call_from_thread(self.update_page, False)

        self.run_worker(run, thread=True, exit_on_error=False)

    def command(self, line):
        self.notice = ""
        cmd, _, arg = line.partition(" ")
        if cmd == "/quit":
            self.exit()
            return
        if cmd in ("/compare", "/help", "/context", "/summary", "/focus"):
            self.mode = "comparison" if cmd == "/summary" else cmd[1:]
            if cmd == "/focus" and arg:
                if arg not in self.state["members"]:
                    raise ValueError("Choose an existing participant")
                self.focused_name = arg
                self.broadcast = False
        elif cmd in ("/prev", "/next"):
            count = len(self.state["rounds"])
            i = count - 1 if self.index < 0 else self.index
            i = max(0, i + (1 if cmd == "/next" else -1))
            self.index = -1 if i >= count - 1 else i
            self.mode = "focus"
        elif cmd in ("/on", "/off"):
            self.broadcast = cmd == "/on"
        elif cmd == "/research":
            self.research = not self.research
        elif cmd == "/observer":
            self.observer = not self.observer
        elif cmd == "/known":
            core.remember(self.key, self.turn["id"])
        elif cmd == "/blind":
            self.blind = list(self.turn["answers"])
            random.SystemRandom().shuffle(self.blind)
            self.mode = "blind"
        elif cmd == "/synthesize":
            self.mode = "synthesis"
            self.background(core.review, self.key, self.turn["id"], "synthesis")
        elif cmd in ("/rate", "/dismiss"):
            with core.edit(self.key) as state:
                row = core.find(state, self.turn["id"])
                if cmd == "/dismiss":
                    row["dismissed"] = True
                else:
                    row.update(
                        rating=arg,
                        blind_order=self.blind if self.mode == "blind" else [],
                    )
            self.mode = "compare" if self.mode == "blind" else self.mode
        elif cmd in ("/share", "/anon"):
            name, _, text = arg.partition(" ")
            index = self.state["rounds"].index(self.turn)
            core.promote(
                self.key,
                index,
                name,
                text or self.turn["answers"][name]["text"],
                cmd == "/anon",
            )
            self.mode = "context"
        elif cmd == "/remove":
            if int(arg) < 1:
                raise ValueError("Choose an excerpt number")
            with core.edit(self.key) as state:
                state["shared"].pop(int(arg) - 1)
            self.mode = "context"
        elif line.startswith("/"):
            raise ValueError("Unknown command. Type /help.")
        elif line:
            names = []
            while line.startswith("@"):
                name, _, line = line.partition(" ")
                names.extend(self.state["members"] if name == "@all" else [name[1:]])
                line = line.lstrip()
            names = names or (
                self.state["members"] if self.broadcast else [self.focused_name]
            )
            if not line or set(names) - set(core.PROVIDERS):
                raise ValueError("Use @provider followed by a question")
            if self.state["native"] in names and len(names) == 1:
                raise ValueError(
                    "Continue in the native CLI, or target another participant."
                )
            if self.state["native"]:
                names = [p for p in names if p != self.state["native"]]
                self.notice = (
                    "Companion sends to "
                    + ", ".join(names)
                    + " only. Native CLI stays independent."
                )
            self.index, self.mode = -1, "focus"
            if self.focused_name not in names:
                self.focused_name = names[0]
            self.background(
                core.submit,
                self.key,
                line,
                names,
                research=self.research,
                observe=self.observer,
            )
        self.update_page(True)
