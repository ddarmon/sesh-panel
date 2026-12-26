# sesh-panel

Ask several native CLI agents a question, read one answer, and inspect where the others differ. Keep talking in Pi while the other responses arrive. A terminal companion works with or without Pi.

This is an early macOS and Linux terminal application. It uses Python 3.11+, Textual, local files, and the CLIs you configure. No daemon, shared credentials, or web service is required.

## Install

From the checkout, after installing and signing in to the CLIs you intend to use, run

```sh
uv tool install .
mkdir -p ~/.config/sesh-panel
```

Create `~/.config/sesh-panel/config.toml`. Choose the recipients before sending private text. With no configuration the participants are Pi, Claude Code, Codex and Antigravity, and automatic review is off.

```toml
members = ["pi", "claude", "codex", "agy"]
research = true
reviewer = "pi"
observer = true

[pi]
# Optional provider, model, effort, web_extension and before_turn
```

Participant names are `pi`, `claude`, `codex`, and `agy` (Antigravity CLI).
Each section accepts an optional `executable`, `model`, reasoning `effort` and
`timeout` in seconds. Effort is `low`, `medium`, `high`, `xhigh`
or `max`, and defaults to `medium` for every participant and the reviewer.
Antigravity stops at `xhigh`, so `max` means `xhigh` there. Raise it for one
question or a stretch of a conversation with `--effort` in Pi (below).
By default sesh-panel waits indefinitely for answers
and reviews. Each CLI may enforce its own limits. Set a provider's
`timeout` to a positive number of seconds to limit each invocation.
An optional `before_turn = ["/path/to/program", "argument"]` runs a trusted
local program before each invocation, including reviews, with a 60-second timeout.
The application passes arguments directly without a shell. The command can
prepare a local service. Its failure affects only that participant.

Set top-level `research = true` to allow web lookups by default. It is off if omitted. The terminal toggles this with `/research`, and `ask` accepts `--research` or `--no-research`. Search services can receive queries derived from your questions. Research availability depends on the CLI and its permissions. Review calls request no tools.

Pi, Claude Code and Antigravity can each specify a trusted Markdown file using `context_file = "~/.config/example/preferences.md"` inside that provider's section. This appends instructions to that participant's system prompt on each managed turn, including resumed turns. Antigravity has no system prompt option, so sesh-panel writes the contents to `AGENTS.md` in its working folder before each turn, followed by its own instructions about tools and files, and Antigravity loads that file itself. That name is reserved there: anything Antigravity saves as `AGENTS.md` at the top of its folder is replaced on the next turn. The contents never enter the process arguments. The provider receives the contents and may retain them or quote them in an answer. The reviewer can see those answers. Native Pi keeps its existing context. Temporary reviews skip these files. Missing or empty configured files fail that participant.

## Shared prompt and sandboxed code

```toml
style_file = "~/.claude/output-styles/assistant.md"
sandbox = true
```

`style_file` gives every managed participant the same system prompt. Front matter is removed. It replaces the default prompt of Pi, Claude Code and Codex. Antigravity has no such option, so the text goes at the top of the same `AGENTS.md` and its own prompt remains. Antigravity cuts that file off at 24,000 bytes, so the turn fails if the style, context file and instructions together are longer. The reviewer does not receive it. Native Pi keeps the prompt you launched it with.

`sandbox = true` lets managed participants run code. Each runs under its own macOS `sandbox-exec` profile, checked before every turn. If the check fails, that participant does not run. This option needs macOS.

`sesh-panel ask 'question' --files DIR` copies a folder once, then gives each participant its own `files` copy. Everything in the folder is copied, including `.git` and any secrets in it.

Four optional settings give sandboxed participants background about you.

```toml
readable = ["~/notes", "~/.claude/skills/anki-search"]
hidden = ["~/notes/session-archive"]
anki = true
sesh = true
```

`readable` lists files and folders that every managed participant may read but not change. The prompt names them, and each participant decides whether to open them. A missing path stops new panels. `hidden` lists paths inside them that stay blocked. Use it for any folder holding copies of agent sessions, where a participant could find another's answer to the same question and repeat it. `anki = true` lets participants search Anki through AnkiConnect while Anki is open. Each participant gets its own local port, open only during its turns, which passes on a short list of read actions and refuses the rest, so cards cannot be edited or deleted. The port stays the same between turns unless another program has taken it. Whatever a participant reads goes to its provider.

`sesh = true` lets participants look up your past agent sessions through a similar port, which runs [sesh](https://github.com/ddarmon/sesh) outside the sandbox and passes on its `search`, `sessions` and `messages` commands only. It leaves out the current panel's sessions, Claude Code forks of them, and any session that contains the panel's ID or one of its recorded session IDs. Forks made in other CLIs, and sessions that repeat an answer without any of those IDs, are not recognized. If sesh or ripgrep is missing, or sesh reports an error, the request fails. If a ripgrep search fails inside sesh, sesh does not report it. Other conversations about the panel could then appear, but not the panel's own sessions.

The instructions about the folder, readable paths, web use, Anki and session lookup follow a participant's first question. Later turns carry only the question, any shared excerpts, and a line about web use or the Anki or session port if any has changed. The turn after a failed one carries the full instructions again. Antigravity gets them in `AGENTS.md` on every turn instead, and its message holds only the question and any shared excerpts. In a panel created before that change, its first message still holds the old instructions, so say so in the question if you change web use there.

| Access | Under the sandbox |
|---|---|
| Own folder, including `files` and `.tmp` | Read and write |
| Other participants' folders, panel state, the rest of the home folder, shared temporary folders, `/Library/WebServer` | Cannot list or read. A known path still reveals whether it exists, its size and date |
| Applications, Homebrew, uv's Python installs, system files | Read only |
| `readable` paths | Read only |
| `hidden` paths | Cannot list or read |
| Anki, with `anki = true` | Search only |
| Past sessions, with `sesh = true` | Search and read, except this panel's |
| Own CLI's sign-in and session storage | Read and write |
| Own CLI's settings, hooks and extensions | No changes |
| Unix sockets (Rex, Docker, tmux, ssh-agent), services on this Mac, AppleScript, `launchctl`, `open` | Blocked |
| Internet and other machines | Allowed. The CLIs need it |

Limits

- A participant can read its own CLI's credentials. Claude Code also needs the login keychain file.
- Codex and Antigravity keep all sessions in one place, so each can reach its own earlier sessions. Pi and Claude Code reach only this panel's.
- With web research off, participants are asked not to use the web. Code they run still has network access.
- The CLIs' own sandboxes and approval prompts are off, because macOS does not nest sandboxes. Codex runs with `danger-full-access` and Antigravity with `--dangerously-skip-permissions`, both only inside the profile.
- This guards against accidents and cross-reading. It is not built to contain hostile code. Apple marks `sandbox-exec` as deprecated.
- A CLI update can need a new path. The participant then fails with a permission error. Add the path in `src/sesh_panel/sandbox.py`.

These settings are fixed when a panel is created. Existing panels keep their behavior.

## Start in Pi

Link the extension from this checkout once, then start a new Pi session or use `/reload`.

```sh
mkdir -p ~/.pi/agent/extensions
ln -s "$PWD/extensions/panel.ts" ~/.pi/agent/extensions/panel.ts
```

Run `pi --panel` and type your first question in Pi. The flag opts in to sending each ordinary text question immediately. Use `pi --panel claude,codex` to choose peers for this session. The optional value after the flag is a recipient list. Type the question inside Pi. When the configured Pi provider and model both match, the native turn also runs the optional preparation hook while peers start.

In an ordinary Pi session use `/panel on` before asking, or type `/panel` after an answer for a one-time comparison. The question, plus any explicitly shared passages, goes to the other participants. Pi's answer stays out of their prompts. Each participant retains its own history and may use its own native instructions. They are independent conversations, not statistically independent sources.

| Pi command | Effect |
|---|---|
| `/panel` | Consult the other configured members on the last completed text exchange |
| `/panel research` | Request a one-time web consultation on the last completed turn |
| `/panel web on`, `/panel web off` | Set web access for subsequent consultations without changing native Pi tools |
| `/panel gemini` | Ask Antigravity about that turn, including after the first comparison |
| `/panel on` | Start peers on each new text question until disabled |
| `/panel --effort max` | Use a different effort for this one consultation. Also works with `research` and `gemini` |
| `/panel on --effort max` | Use that effort for every peer until `/panel off` or a plain `/panel on`. Native Pi and the reviewer keep their own settings |
| `/panel observe` | Send subsequent exchanges only to the reviewer for an optional heads-up |
| `/panel off` | Stop automatic consultation and observation. In-flight requests can finish |
| `/panel read` | Read from the top. Use `/panel read codex` to jump directly to a participant |
| `/panel share` | Select an answer, trim it to an exact excerpt and confirm future sharing |
| `/panel context` | Insert promoted excerpts into the Pi editor for your own next message |
| `/panel known` | Tell the reviewer to skip this topic within the conversation |
| `/panel dismiss` | Clear the inline display |
| `/panel open` | Show the command to open the companion in another terminal |

In the terminal reader, Tab or left/right switches answers. Scroll with the trackpad, mouse wheel or arrow keys. In regular Pi mode, the reader temporarily enables terminal mouse reporting. Hold Shift or your terminal’s selection modifier to select text. Space and b move a page, g and G jump to either end, and the bracket keys switch rounds. Press q or Escape to return. Remote clients without custom terminal components use the standard selection dialog.

Ordinary Pi launches start with automatic consultation off. Changing sessions or reloading resets it. Review waits for completion. Aborting native Pi does not recall a dispatched question. Only use them for conversations you intend to share with the listed providers. Image-bearing Pi messages are skipped. Automatic consultation skips commands and changed prompts. Pasted text can contain private data. Manual consultation can include expanded text. A skipped native turn is not replayed later. Restate necessary context or promote the relevant passage.

## Start in a terminal

```sh
sesh-panel
sesh-panel ask 'What is the difference between precision and recall?' --to pi claude
sesh-panel list
sesh-panel open PANEL_ID
sesh-panel show PANEL_ID
```

Use plain text to converse with the focused participant. Type `@all question` to compare responses or `@codex @agy question` for specific participants. An explicitly named participant joins the panel. Use `/on` to broadcast subsequent messages and `/off` to return to one. In a native companion, the original CLI remains under your control. Broadcast targets its peers only. Continue talking to the original participant in its own terminal.

| Companion control | Effect |
|---|---|
| `/focus claude` | Read one answer and direct follow-ups there |
| `/compare` or Ctrl+P | Show responses side by side, stacking them on narrower screens |
| `/summary`, `/synthesize` | Read the comparison or request an integrated answer |
| `/prev`, `/next` or Ctrl+Left, Ctrl+Right | Move through past rounds. Follow-ups always append to current histories |
| `/research`, `/observer` | Toggle web requests or observer checks |
| `/share pi exact words`, `/anon pi exact words` | Promote text with or without a provider label |
| `/context`, `/remove 1` | Inspect shared material or withdraw it from future prompts |
| `/blind`, `/rate A was sufficient` | Shuffle presentation and save a local assessment with its answer order |
| `/known`, `/dismiss` | Mark a topic known or hide the current note |
| `/help`, Ctrl+Q | Help and exit |

An omitted passage promotes the full answer. Removing a passage does not erase already shared text. Anonymous excerpts still have local provenance. Blind mode hides labels only. Style and citations can reveal identities.

## Existing sessions and history

With the companion changes to `sesh`, use `sesh-panel attach SESSION_ID` to preview and consult on the last exchange of a local native session. Wait for the original turn to finish. This is a one-time snapshot. Use `sesh-panel resume PANEL_ID PROVIDER` to return to a native CLI on the source machine. Avoid opening another writer against a live native session.

A panel saves its rounds in `~/.local/share/sesh-panel/conversations/` and writes version 1 membership files to `groups/`. Set `SESH_PANEL_HOME` or `SESH_PANEL_CONFIG` to change paths. The optional top-level `group_mirror` copies only provider IDs and group membership to a directory of your choice. A compatible sesh uses these files for display. On the local machine, press `d` on a grouped row to review and delete the listed sessions and panel. Press `P` for the local panel, `g` for individual sessions. Use `sesh sessions --ungrouped` for raw history. Native token statistics stay separate.

## Privacy and limits

- Review sends the current question and successful answers to the configured reviewer, including the native answer. The reviewer may also receive bounded excerpts from the previous two rounds it reviewed and topics marked known. Set `reviewer = ""` to turn review off. Pi, Claude and Codex offer temporary reviewer calls. A temporary call can still count against provider limits and retention policies.
- CLI authentication is reused. The child environment omits API key variables. Native settings, credentials and overage options still apply. Check provider billing settings. Questions pass through process arguments and are visible to local process inspectors. State contains original text. Keep it private.
- Without `sandbox = true`, this is for discussion and research. Provider working directories are separate. They are not security boundaries. Native agents may have access to files, extensions, tools and network services. The tool restrictions differ across CLIs. Antigravity plan mode is advisory. Do not use this as a parallel coding sandbox.
- Pi research needs a trusted `web_extension` registering `web_search` and `web_fetch`. Attachments and rich artifacts stay native. Panel output appears when a participant completes. The app does not stream partial reasoning or require waiting for all peers to read a finished answer.
- A participant other than Antigravity that compacts a very long history may lose the instructions sent with its first question, including the Anki address or a request not to use the web. The sandbox still applies.
- There is no hosted account, automatic fallback to another model, or automatic retry of failed responses. A provider can perform its own retries. Recheck the original terminal before repeating a failed request. Long prompts and large comparisons can exceed OS argument limits.

## Development

```sh
uv sync --frozen
uv run --frozen python -m unittest discover -s tests
```

The tests use synthetic events and temporary state. They need no model credentials.

## License

MIT. See [LICENSE](LICENSE).
