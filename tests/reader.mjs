// Run with Node 25 and Pi's two packages available to Node.
import assert from "node:assert/strict";
import { initTheme } from "@earendil-works/pi-coding-agent";
import { visibleWidth } from "@earendil-works/pi-tui";
import { parseCommand, readPanel, tracksTurn } from "../extensions/panel.ts";
initTheme("dark", false);
assert.deepEqual(parseCommand(""),{op:""});
assert.deepEqual(parseCommand("read codex"),{op:"read"});
assert.deepEqual(parseCommand("web on"),{op:"web on"});
assert.deepEqual(parseCommand("--effort max"),{op:"",effort:"max"});
assert.deepEqual(parseCommand("on --effort=xhigh"),{op:"on",effort:"xhigh"});
assert.throws(()=>parseCommand("on --effort"),/Use --effort/);
assert.throws(()=>parseCommand("observe --effort max"),/works with/);
const lines = Array.from({length:60}, (_,i)=>"Paragraph " + i).join("\n\n");
const turn = {question:"Sample",answers:{pi:{text:"Native"},claude:{text:lines},codex:{text:"**Astra**"}}};
let reader, closed = false;
const ctx = {ui:{custom(factory){
  reader = factory({terminal:{rows:18},requestRender(){}},{fg:(_,s)=>s,bold:s=>s}, {},()=>{closed = true;});
}}};
await readPanel(ctx,{rounds:[{...turn,question:"Older"},turn]},"claude",async()=>{});
const view = (width=80) => {
  const rows = reader.render(width);
  assert.equal(rows.length,18);
  assert.ok(rows.every(x=>visibleWidth(x)<=width));
  return rows.join("\n");
};
assert.match(view(),/Paragraph 0/);
reader.handleInput(" ");
const second = view();
assert.doesNotMatch(second,/Paragraph 0/);
reader.handleInput("\t");
assert.match(view(),/Astra/);
assert.doesNotMatch(view(),/\*\*Astra/);
reader.handleInput("\x1b[D");
assert.equal(view(),second);
reader.handleInput("G");
assert.match(view(33),/Paragraph 59/);
reader.handleInput("g");
assert.match(view(),/Paragraph 0/);
reader.handleInput("[");
assert.match(view(),/Older/);
reader.handleInput("q");
assert.ok(closed);

const live = {question:"Sample",source:"temporary"};
const row = {running:1,source_id:"temporary"};
assert.ok(tracksTurn(row,"temporary",live));
live.source = "pi-entry";
row.source_id = "pi-entry";
assert.ok(tracksTurn(row,"temporary",live));
assert.ok(!tracksTurn(row,"other"));
assert.ok(!tracksTurn({...row,running:0},"temporary",live));
const pending = {...turn,answers:{...turn.answers,claude:{status:"working"},codex:{status:"ready",text:"Available now"}}};
await readPanel(ctx,{rounds:[pending]},"claude",async()=>{});
assert.match(view(),/Ready to read · codex/);
reader.handleInput("\t");
assert.match(view(),/Available now/);

for (const mode of ["regular","fullscreen"]) {
  const written = [];
  const tui = {mode,terminal:{rows:18,write:s=>written.push(s)},requestRender(){}};
  const ui = {custom(factory){
    reader = factory(tui,{fg:(_,s)=>s,bold:s=>s},{},()=>{});
    const top = view();
    const wheel = delta => mode === "fullscreen"
      ? reader.handleMouse({type:"wheel",wheelDelta:delta})
      : reader.handleInput("\x1b[<" + (delta < 0 ? 64 : 65) + ";7;5M");
    wheel(3);
    assert.notEqual(view(),top);
    wheel(-3);
    assert.equal(view(),top);
    wheel(-3);
    assert.equal(view(),top);
    reader.handleInput("G");
    const bottom = view();
    wheel(3);
    assert.equal(view(),bottom);
    reader.handleInput("q");
  }};
  await readPanel({ui},{rounds:[turn]},"claude",async()=>{});
  assert.deepEqual(written,mode==="regular" ? ["\x1b[?1000h\x1b[?1006h","\x1b[?1006l\x1b[?1000l"] : []);
}
