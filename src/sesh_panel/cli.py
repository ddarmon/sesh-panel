import argparse
import json
import os
import subprocess
import sys

from . import core


def native(payload, cfg, finish_native=None):
    provider = payload["provider"]
    if provider not in core.PROVIDERS:
        raise ValueError("Unsupported native CLI")
    peers = payload.get("peers", cfg["members"])
    key = core.new([provider, *peers], native=provider, key=payload["session"])
    if core.load(key)["native"] != provider:
        raise ValueError("Session belongs to a different provider")
    solo = payload.get("solo", False)
    turn = core.submit(
        key,
        payload["question"],
        [] if solo else peers,
        answer=None if finish_native else payload["answer"],
        finish_native=finish_native,
        source_id=payload["source_id"],
        research=payload.get("research", cfg.get("research", False)),
        solo=solo,
        effort=payload.get("effort"),
        observe=solo or cfg.get("observer", False),
    )
    return {"key": key, "turn": turn}


def attach(sid, cfg):
    env = dict(os.environ)
    env.pop("SESH_AGGREGATION_ROOT", None)

    def sesh(*args):
        return json.loads(subprocess.check_output(["sesh", *args], env=env))

    sesh("refresh")
    rows = [
        r
        for r in sesh("sessions")
        if r["id"] == sid or sid in r.get("panel_members", {}).values()
    ]
    if len(rows) == 1 and rows[0].get("panel_id") and rows[0]["panel_id"] != sid:
        return launch(rows[0]["panel_id"])
    if len(rows) != 1:
        raise ValueError("Use the full ID of one local native session")
    provider = rows[0]["provider"]
    history = sesh("messages", sid, "--limit", "100000")
    messages = history["messages"]
    if not any(m["role"] == "user" for m in messages):
        raise ValueError("No user question in this session")
    index = max(i for i, m in enumerate(messages) if m["role"] == "user")
    question = messages[index]["content"]
    if not messages[index + 1 :] or messages[-1]["role"] != "assistant":
        raise ValueError("Wait for a complete turn")
    peers = [p for p in cfg["members"] if p != provider]
    print(
        f"Share the last text question with {', '.join(peers)}. Reviewer: {cfg['reviewer'] or 'off'}"
    )
    print("The reviewer also receives the final answer. Attachments are not forwarded.")
    from .ui import clean

    print(clean(question))
    if input("Send? [y/N] ").lower() != "y":
        return
    native(
        dict(
            provider=provider,
            session=sid,
            question=question,
            answer=messages[-1]["content"],
            source_id=str(index),
        ),
        cfg,
    )
    launch(sid)


def launch(key):
    from .ui import Panel

    Panel(key).run()


def run():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Independent CLI conversations and second opinions"
    )
    sub = parser.add_subparsers(dest="cmd")
    ask = sub.add_parser("ask", help="Send one question to all configured participants")
    ask.add_argument("question")
    ask.add_argument("--to", nargs="+", choices=core.PROVIDERS)
    ask.add_argument("--resume")
    ask.add_argument("--research", action=argparse.BooleanOptionalAction)
    ask.add_argument(
        "--files", metavar="DIR", help="Give each participant its own copy of a folder"
    )
    sub.add_parser("list")
    resume = sub.add_parser(
        "resume", help="Open one participant in its native CLI through sesh"
    )
    resume.add_argument("id")
    resume.add_argument("provider", choices=core.PROVIDERS)
    sub.add_parser("known").add_argument("id")
    sub.add_parser("native", help="Read a native turn from stdin as JSON").add_argument(
        "--live", action="store_true"
    )
    warm = sub.add_parser("prepare", help="Prepare the matching native Pi model")
    warm.add_argument("provider")
    warm.add_argument("model")
    sub.add_parser("settings", help="Show recipients and reviewer")
    for cmd in ("open", "attach", "show"):
        sub.add_parser(cmd).add_argument("id")
    share = sub.add_parser("share")
    share.add_argument("id")
    share.add_argument("participant")
    share.add_argument("--anonymous", action="store_true")
    share.add_argument("--round", default=-1, type=int)
    args = parser.parse_args()
    cfg = core.config()
    if args.cmd == "list":
        for row in core.recent():
            print(row["id"], " ".join(row["members"]), len(row["rounds"]))
    elif args.cmd == "resume":
        sid = core.load(args.id)["sessions"][args.provider]
        env = dict(os.environ)
        env.pop("SESH_AGGREGATION_ROOT", None)
        subprocess.run(
            ["sesh", "refresh"], env=env, stdout=subprocess.DEVNULL, check=True
        )
        os.execvpe(
            "sesh",
            ["sesh", "resume", core.valid(sid), "--provider", args.provider],
            env,
        )
    elif args.cmd == "known":
        core.remember(args.id, core.load(args.id)["rounds"][-1]["id"])
    elif args.cmd == "prepare":
        from .providers import prepare

        opts = cfg.get("pi", {})
        if opts.get("provider") == args.provider and opts.get("model") == args.model:
            prepare(
                opts, core.root() if core.root().exists() else os.path.expanduser("~")
            )
    elif args.cmd == "settings":
        print(
            json.dumps(
                {
                    k: cfg.get(k)
                    for k in (
                        "members",
                        "reviewer",
                        "observer",
                        "research",
                        "sandbox",
                        "readable",
                        "hidden",
                        "anki",
                        "sesh",
                    )
                }
            )
        )
    elif args.cmd == "show":
        print(json.dumps(core.load(args.id)))
    elif args.cmd == "share":
        core.promote(
            args.id, args.round, args.participant, sys.stdin.read(), args.anonymous
        )
    elif args.cmd == "native":
        if args.live:
            payload = json.loads(sys.stdin.readline())
            print(
                json.dumps(
                    native(payload, cfg, lambda: json.loads(sys.stdin.readline()))
                )
            )
        else:
            print(json.dumps(native(json.load(sys.stdin), cfg)))
    elif args.cmd == "attach":
        attach(core.valid(args.id), cfg)
    elif args.cmd == "ask":
        if args.resume and args.files:
            raise ValueError("Choose --files when starting a panel")
        key = args.resume or core.new(args.to or cfg["members"], files=args.files)
        row = core.submit(
            key,
            args.question,
            args.to or core.load(key)["members"],
            research=cfg["research"] if args.research is None else args.research,
            observe=cfg.get("observer", False),
        )
        print(json.dumps({"key": key, "turn": row}))
        if not any(a.get("text") for a in row["answers"].values()):
            raise SystemExit(1)
    else:
        launch(args.id if args.cmd else core.new(cfg["members"]))


def main():
    try:
        run()
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        subprocess.CalledProcessError,
    ) as exc:
        raise SystemExit(f"sesh-panel: {exc}") from None


if __name__ == "__main__":
    main()
