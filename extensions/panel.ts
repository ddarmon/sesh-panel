import { randomUUID } from "node:crypto";
import { type TuiMouseEvent, Markdown, matchesKey, truncateToWidth } from "@earendil-works/pi-tui";
import { getMarkdownTheme } from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

type Live = { question: string; source: string; finish?: (result?: object) => void };

function invoke(args: string[], input = "", live?: Live): Promise<any> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.env.SESH_PANEL_BIN || "sesh-panel", args);
    let out = "", err = "";
    child.stdout.on("data", x => { out += x; });
    child.stderr.on("data", x => { err += x; });
    child.stdin.on("error", () => {});
    child.on("error", reject);
    child.on("close", code => {
      if (code) return reject(new Error(err.trim().split("\n").pop() || "Panel failed"));
      try { resolve(out ? JSON.parse(out) : null); } catch (e) { reject(e); }
    });
    if (live) {
      child.stdin.write(input + "\n");
      live.finish = result => child.stdin.end(JSON.stringify(result || {}) + "\n");
    } else child.stdin.end(input);
  });
}

const clean = (s: string) => s.replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "");
function preview(value: string, length: number) {
  const plain = clean(value).replace(/\*\*|^[-*] /g,"").replace(/\s+/g," ");
  return plain.length <= length ? plain : plain.slice(0,length).replace(/\s+\S*$/, "") + "…";
}
const text = (m: any) => typeof m.content === "string" ? m.content :
  m.content.filter((c: any) => c.type === "text").map((c: any) => c.text).join("\n");

const EFFORTS = ["low", "medium", "high", "xhigh", "max"];
export function parseCommand(args: string) {
  const words = args.trim().split(/\s+/).filter(Boolean);
  const at = words.findIndex(w => w === "--effort" || w.startsWith("--effort="));
  if (at < 0) return {op: words[0] === "read" ? "read" : words.join(" ")};
  const inline = words[at].startsWith("--effort=");
  const effort = inline ? words[at].slice(9) : words[at+1];
  if (!EFFORTS.includes(effort)) throw new Error("Use --effort " + EFFORTS.join("|"));
  words.splice(at, inline ? 1 : 2);
  const op = words.join(" ");
  if (!["","on","research","gemini"].includes(op))
    throw new Error("--effort works with /panel, /panel on, /panel research and /panel gemini");
  return {op, effort};
}

export function tracksTurn(row: any, initial: string, live?: Live) {
  return !!row?.running && (row.source_id === initial || row.source_id === live?.source);
}

export async function readPanel(ctx: ExtensionContext, initial: any, start: string, reload: () => Promise<any>) {
  let opened = false;
  let restoreMouse: (() => void) | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  try {
    await ctx.ui.custom<void>((tui, theme, _keys, done) => {
      opened = true;
      let rounds = initial.rounds;
      let index = rounds.length - 1;
      const tabs = () => {
        const turn = rounds[index];
        return [...Object.keys(turn.answers).filter(p => p !== "pi"), "pi",
          ...["comparison","note","synthesis","review_error"].filter(k => turn[k])];
      };
      let tab = tabs().includes(start) ? start : tabs()[0];
      const offsets = new Map<string, number>();
      let height = 1, limit = 0, previous = "", md: Markdown | undefined;
      function scroll(delta: number) {
        const key = index + tab;
        const offset = offsets.get(key) || 0;
        offsets.set(key, Math.max(0, Math.min(limit, offset + delta)));
        tui.requestRender();
      }
      // Fullscreen Pi already owns mouse reporting and sends logical line deltas.
      if (tui.mode === "regular") {
        const reset = () => tui.terminal.write("\x1b[?1006l\x1b[?1000l");
        restoreMouse = () => {
          process.off("exit", reset);
          reset();
        };
        process.once("exit", reset);
        tui.terminal.write("\x1b[?1000h\x1b[?1006h");
      }
      let refreshing = false;
      if (rounds.some((r:any) => r.running)) timer = setInterval(async () => {
        if (refreshing || !rounds.some((r:any) => r.running)) return;
        refreshing = true;
        try {
          const fresh = await reload();
          if (fresh.rounds[index]?.id === rounds[index].id) {
            rounds = fresh.rounds;
            tui.requestRender();
          }
        } catch { /* Keep the last readable copy. */ }
        finally { refreshing = false; }
      }, 1500);
      return {
        invalidate() { md = undefined; },
        render(width: number) {
          const turn = rounds[index];
          const answer = turn.answers[tab];
          const waiting = answer?.status === "working" || answer?.status === "waiting";
          const ready = Object.keys(turn.answers).filter(p => p !== "pi" && turn.answers[p].status === "ready");
          const elapsed = Math.max(0, Math.floor(Date.now()/1000 - turn.time));
          const content = waiting
            ? tab + " " + answer.status + (Number.isFinite(elapsed) ? " · " + elapsed + "s elapsed" : "") +
              (ready.length ? "\n\nReady to read · " + ready.join(", ") + "  (Tab to switch)" : "")
            : answer ? answer.text || answer.error || answer.status : turn[tab];
          if (!md || previous !== content) {
            previous = content;
            md = new Markdown(clean(content || "Waiting for answer"), 1, 0, getMarkdownTheme());
          }
          const lines = md.render(width);
          height = Math.max(1, tui.terminal.rows - 5);
          limit = Math.max(0, lines.length - height);
          const offset = Math.min(limit, offsets.get(index + tab) || 0);
          offsets.set(index + tab, offset);
          const title = tabs().map(t => {
            const status = turn.answers[t]?.status;
            const label = t + (status && status !== "ready" ? " " + status : "");
            return t === tab ? theme.fg("accent",theme.bold("[" + label + "]")) : label;
          }).join("  ");
          const body = lines.slice(offset, offset + height);
          while (body.length < height) body.push("");
          const hint = (offset+1) + "-" + Math.min(lines.length, offset+height) + "/" + lines.length +
            "  Tab/←→ answers  ↑↓/wheel scroll  Space/b page  g/G ends  [ ] turns  q close";
          return [title, theme.fg("muted", (index+1) + "/" + rounds.length + "  " + clean(turn.question).replace(/\s+/g," ")),
            "", ...body, "", theme.fg("accent", hint)].map(line => truncateToWidth(line,width));
        },
        handleMouse(event: TuiMouseEvent) {
          if (event.type !== "wheel") return;
          scroll(event.wheelDelta ?? 0);
          return {handled: true};
        },
        handleInput(key: string) {
          if (tui.mode === "regular") {
            const mouse = /^\x1b\[<(\d+);\d+;\d+([Mm])$/.exec(key);
            if (mouse) {
              const button = Number(mouse[1]) & ~28;
              if (mouse[2] === "M" && (button === 64 || button === 65))
                scroll(button === 64 ? -3 : 3);
              return;
            }
          }
          const names = tabs();
          const position = names.indexOf(tab);
          const id = index + tab;
          let offset = offsets.get(id) || 0;
          if (matchesKey(key,"escape") || key === "q" || matchesKey(key,"ctrl+c")) return done();
          if (matchesKey(key,"tab") || matchesKey(key,"right") || key === "l") tab = names[(position+1)%names.length];
          else if (matchesKey(key,"shift+tab") || matchesKey(key,"left") || key === "h") tab = names[(position+names.length-1)%names.length];
          else if (key === "[" || key === "]") {
            index = Math.max(0, Math.min(rounds.length-1,index+(key === "[" ? -1 : 1)));
            if (!tabs().includes(tab)) tab = tabs()[0];
          }
          else if (matchesKey(key,"down") || key === "j") offset++;
          else if (matchesKey(key,"up") || key === "k") offset--;
          else if (matchesKey(key,"pageDown") || key === " ") offset += Math.max(1,height-1);
          else if (matchesKey(key,"pageUp") || key === "b") offset -= Math.max(1,height-1);
          else if (matchesKey(key,"home") || key === "g") offset = 0;
          else if (matchesKey(key,"end") || key === "G") offset = limit;
          offsets.set(id, Math.max(0, Math.min(limit,offset)));
          tui.requestRender();
        }
      };
    }, {overlay: true, overlayOptions: {width: "100%", maxHeight: "100%"}});
  } finally {
    if (timer) clearInterval(timer);
    restoreMouse?.();
  }
  return opened;
}

export default function panel(pi: ExtensionAPI) {
  let enabled = false, observer = false, active = true, waiting = 0;
  let web: boolean | undefined;
  let effort: string | undefined;
  let peers: string[] = [];
  let pending: Live | undefined;
  let typed: string | undefined;
  pi.registerFlag("panel", { type: "boolean", default: false,
    description: "Consult peers on every text prompt. Optional comma-separated peer list." });
  let widget: string[] = [];
  let generation = 0;
  const id = (ctx: ExtensionContext) => ctx.sessionManager.getSessionId();
  function render(ctx: ExtensionContext) {
    if (!active || !ctx.hasUI) return;
    const flags = [enabled && (web ? "panel web · " : "panel discussion · ") + peers.join(", ") + (effort ? " · " + effort + " effort" : ""), observer && "observer on", waiting && waiting + " pending"].filter(Boolean);
    ctx.ui.setStatus("sesh-panel", flags.join(" · ") || undefined);
    ctx.ui.setWidget("sesh-panel", widget.length ? widget : undefined);
  }
  function exchange(ctx: ExtensionContext) {
    const branch: any[] = ctx.sessionManager.getBranch().filter((e: any) => e.type === "message");
    const user = [...branch].reverse().find(e => e.message.role === "user");
    const last = branch.at(-1);
    if (!user || last?.message.role !== "assistant" || last.message.stopReason !== "stop" ||
        !text(last.message).trim() || !text(user.message).trim()) {
      throw new Error("Wait for a completed text exchange.");
    }
    if (Array.isArray(user.message.content) && user.message.content.some((c:any) => c.type !== "text"))
      throw new Error("Attachment detected. Panel skipped this turn.");
    return {question: text(user.message), answer: text(last.message), source_id: user.id};
  }
  async function run(ctx: ExtensionContext, research: boolean, solo: boolean, targets?: string[], live?: Live, level?: string) {
    const data = live ? {question: live.question, source_id: live.source} : exchange(ctx);
    const session = id(ctx);
    const request = ++generation;
    let finished = false;
    const home = process.env.SESH_PANEL_HOME || join(homedir(), ".local/share/sesh-panel");
    const progress = solo ? undefined : setInterval(async () => {
      if (!active || finished || request !== generation || id(ctx) !== session) return;
      try {
        const state = JSON.parse(await readFile(join(home, "conversations", session + ".json"),"utf8"));
        const row = state.rounds.at(-1);
        if (finished || request !== generation || !tracksTurn(row, data.source_id, live)) return;
        const status = Object.entries(row.answers).filter(([p]) => p !== "pi")
          .map(([p,a]:any) => p + " " + a.status).join(" · ");
        const line = "Panel  " + status + "   /panel read";
        if (line !== widget[0]) { widget = [line]; render(ctx); }
      } catch { /* The first atomic write may still be pending. */ }
    }, 800);
    waiting++;
    render(ctx);
    try {
      const {turn} = await invoke(live ? ["native", "--live"] : ["native"], JSON.stringify({
        provider: "pi", session, ...data, research, solo, peers: targets, effort: level
      }), live);
      if (!active || request !== generation || id(ctx) !== session) return;
      const status = Object.entries(turn.answers).filter(([p]) => p !== "pi")
        .map(([p,a]: any) => p + " " + a.status).join(" · ");
      widget = solo ? [] : ["Panel  " + status + "   /panel read"];
      if (turn.comparison && !solo) widget.push(preview(turn.comparison,180));
      if (turn.note) widget.push("Heads up  " + preview(turn.note,260));
      if (turn.review_error) widget.push("Review failed   /panel read");
    } finally {
      finished = true;
      if (progress) clearInterval(progress);
      waiting--; render(ctx);
    }
  }
  function warn(ctx: ExtensionContext, e: any) {
    if (active) ctx.ui.notify(clean(String(e.message || e)), "warning");
  }
  function activate(ctx: ExtensionContext, names: string[], reviewer: string) {
    if (!names.length || names.some(p => !["claude","codex","agy"].includes(p)))
      throw new Error("Panel off. Use --panel or --panel claude,codex,agy");
    peers = [...new Set(names)];
    enabled = true;
    observer = false;
    render(ctx);
    ctx.ui.notify("Panel on · " + peers.join(", ") + (reviewer ? " · review by " + reviewer : "") + " · /panel off", "info");
  }
  pi.on("session_start", async (event, ctx) => {
    active = true; enabled = observer = false; widget = []; typed = undefined; web = effort = undefined;
    render(ctx);
    if (!ctx.hasUI || event.reason !== "startup" || !pi.getFlag("panel")) return;
    try {
      const settings = await invoke(["settings"]);
      web = !!settings.research;
      // Pi consumes a following value but exposes only true for boolean flags.
      const index = process.argv.findLastIndex(x => x === "--panel" || x.startsWith("--panel="));
      const arg = process.argv[index];
      const value = arg === "--panel" ? process.argv[index+1] : arg?.slice(8);
      const custom = value !== undefined && (arg !== "--panel" || !/^[-@]/.test(value));
      activate(ctx, custom ? value.split(",") : settings.members.filter((p:string) => p !== "pi"), settings.reviewer);
    } catch (e) { warn(ctx,e); }
  });
  pi.on("session_shutdown", () => {
    active = false; generation++;
    pending?.finish?.(); pending = undefined;
  });
  pi.on("input", (event) => {
    typed = event.source !== "extension" && !event.images?.length ? event.text : undefined;
    return { action: "continue" };
  });
  pi.on("before_agent_start", async (event, ctx) => {
    const question = typed;
    typed = undefined;
    if (!ctx.hasUI || !enabled || pending || !question?.trim()) return;
    if (event.images?.length || question !== event.prompt || /^[!/]/.test(question.trimStart())) {
      warn(ctx, "Panel skipped a command, attachment or expanded prompt."); return;
    }
    pending = {question, source: randomUUID()};
    void run(ctx, !!web, false, peers, pending, effort).catch(e => warn(ctx,e));
    if (ctx.model) {
      try { await invoke(["prepare", ctx.model.provider, ctx.model.id]); }
      catch (e) { warn(ctx,e); }
    }
  });
  pi.on("agent_settled", (event, ctx) => {
    const live = pending;
    pending = undefined;
    if (live) {
      let result;
      try {
        if (!event.aborted) {
          const last = exchange(ctx);
          if (last.question === live.question) result = last;
        }
      } catch (e) { warn(ctx,e); }
      // The worker replaces the provisional UUID with Pi's message ID on settlement.
      if (result) live.source = result.source_id;
      live.finish?.(result);
    } else if (ctx.hasUI && !event.aborted && observer)
      void run(ctx, false, true).catch(e => warn(ctx,e));
  });
  pi.registerCommand("panel", {
    description: "Compare last turn · on/off · web on/off · research · read · share · context · observe · dismiss · open · --effort LEVEL",
    handler: async (args, ctx) => {
      try {
        const {op, effort: level} = parseCommand(args);
        if (op === "web on" || op === "web off") {
          web = op === "web on"; render(ctx);
          ctx.ui.notify(web ? "Peer web research enabled" : "Peer web research disabled", "info");
          return;
        }
        if (op === "known") {
          await invoke(["known", id(ctx)]);
          widget = []; render(ctx); return;
        }
        if (op === "off" || op === "dismiss") {
          if (op === "off") enabled = observer = false;
          generation++;
          widget = []; render(ctx); return;
        }
        if (op === "open") {
          ctx.ui.notify("Companion command: sesh-panel open " + id(ctx), "info"); return;
        }
        if (["read","share","context"].includes(op)) {
          const state = await invoke(["show", id(ctx)]);
          if (op === "context") {
            const excerpts = state.shared.map((q:any) => (q.anonymous ? "Anonymous" : q.source) + ": " + q.text);
            if (!excerpts.length) {ctx.ui.notify("Nothing shared yet","info");return;}
            const draft = await ctx.ui.editor("Edit to insert into your next Pi prompt", excerpts.join("\n\n"));
            if (draft) ctx.ui.setEditorText(draft + "\n\n" + ctx.ui.getEditorText());
            return;
          }
          const turn = state.rounds.at(-1);
          if (!turn) throw new Error("No panel turns yet.");
          if (op === "read" && await readPanel(ctx, state, args.trim().split(/\s+/)[1], () => invoke(["show", id(ctx)]))) return;
          const views: any = {};
          if (op === "read") {
            for (const k of ["comparison","note","synthesis","review_error"]) if (turn[k]) views[k] = turn[k];
          }
          for (const [p,a] of Object.entries(turn.answers) as any)
            if (a.text || op === "read") views[p] = a.text || a.error || a.status;
          const choice = await ctx.ui.select(op === "share" ? "Promote excerpt" : "Read answer", Object.keys(views));
          if (!choice) return;
          const passage = await ctx.ui.editor(op === "share" ? "Keep the exact passage to share" : choice, clean(views[choice]));
          if (passage && op === "share" && await ctx.ui.confirm("Share on future panel turns?", passage)) {
            await invoke(["share", id(ctx), choice, "--round", String(state.rounds.length-1)], passage);
            ctx.ui.notify("Shared. Use /panel context to bring it into Pi.", "info");
          }
          return;
        }
        const settings = await invoke(["settings"]);
        web ??= !!settings.research;
        const research = op === "research" || web;
        const peers = op === "gemini" ? ["agy"] : settings.members.filter((p:string) => p !== "pi");
        if (op === "observe" && !settings.reviewer) throw new Error("Set a reviewer first");
        if (!["","on","observe","research","gemini"].includes(op))
          throw new Error("Use /panel [on|off|web on|web off|research|gemini|observe|read|share|context|open|known|dismiss] [--effort LEVEL]");
        const solo = op === "observe";
        const scope = op === "on" || solo ? "Every subsequent text turn until /panel off" : "Last completed text turn";
        const destinations = solo ? "" : "Question and promoted excerpts to " + peers.join(", ") + ". ";
        const review = settings.reviewer ? "Question and answers to " + settings.reviewer + " for review." : "Reviewer off.";
        if (!await ctx.ui.confirm(scope, destinations + (solo ? "" : (settings.sandbox ? "Peers can run code in private folders. " : "Discussion only. ") + (research ? "Web research enabled. " : "")) + (level ? "Effort " + level + ". " : "") + review)) return;
        if (op === "on" || solo) {
          if (solo) { enabled = false; observer = true; render(ctx); }
          else { effort = level; activate(ctx, peers, settings.reviewer); }
          return;
        }
        void run(ctx, research, false, peers, undefined, level).catch(e => warn(ctx,e));
      } catch (e) { warn(ctx,e); }
    }
  });
}
