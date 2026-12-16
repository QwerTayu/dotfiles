// tabs-qt: Cmd+W・Cmd+Shift+W（keys.json の tabs-qt.close-tab・close-pane）で、閉じる前に確かめる
import { test } from "node:test";
import assert from "node:assert/strict";
import { state, view, setView, send } from "herdr";
import { tick } from "./helpers.mjs";
import Tabs from "../mods/tabs-qt/main.js";

globalThis.localStorage ??= { getItem: () => null, setItem() {} };

const tab = (id, o = {}) => ({ id, index: 1, name: "1", named: false, active: false, status: null, panes: 1, zoomed: false, settled: false, ...o });
const pane = (id, tabId, o = {}) => ({ pane: id, terminal: `term-${id}`, tab: tabId, title: "", name: null, status: null, program: { key: "bash", name: "bash", shell: true }, focused: false, zoomed: false, ...o });

// space s1 にタブ 2 つ。t1 はペイン 2 つ（p1・p2）、t2 はペイン 1 つ（p3）。フォーカスは t1 の p1
function twoTabs(over = {}) {
  state.overlays = [];
  setView({
    spaces: [{ id: "s1", active: true, name: "dotfiles", tabs: [tab("t1", { active: true, panes: 2 }), tab("t2", { index: 2, name: "2" })] }],
    panes: [pane("p1", "t1", { title: "vim main.js", focused: true }), pane("p2", "t1", { title: "npm test" }), pane("p3", "t2", { title: "htop" })],
    focused: { space: "s1", tab: "t1", pane: "p1", terminal: "term-p1" },
    ...over,
  });
}

function start() {
  const cx = { spawn: (f) => { f(cx); }, notify() {} };
  const v = new Tabs();
  v.init({}, cx);
  return { v, cx };
}

// キーを押したつもり。そのとき開いたダイアログ（openOverlay に渡したもの）を返す
async function press(cmd) {
  const before = state.overlays.length;
  send(cmd);
  await tick();
  return state.overlays.slice(before).filter((o) => o[0] === "open").map((o) => o[1]);
}

// 同梱の confirm の Confirm と同じく、props.command を走らせる
const confirm = (dialog) => view.runs.push([dialog.props.command.name, dialog.props.command.args]);

test("Cmd+W: 押しただけでは閉じず、確かめると、押した時点のタブを ID で閉じる", async () => {
  twoTabs();
  start();
  const [dialog, ...rest] = await press("close-tab");
  assert.equal(rest.length, 0);
  assert.equal(dialog.mod, "confirm");
  assert.equal(dialog.kind, "dialog");
  assert.deepEqual(view.runs, []);
  // ダイアログの間に、フォーカスが t2 に動く
  view.focused = { ...view.focused, tab: "t2", pane: "p3", terminal: "term-p3" };
  confirm(dialog);
  assert.equal(view.runs.length, 1);
  assert.equal(view.runs[0][0], "tab.close");
  assert.equal(view.runs[0][1].id, "t1");
});

test("Cmd+Shift+W: 押しただけでは閉じず、確かめると、押した時点のペインを ID で閉じる", async () => {
  twoTabs();
  start();
  const [dialog] = await press("close-pane");
  assert.deepEqual(view.runs, []);
  view.focused = { ...view.focused, pane: "p2", terminal: "term-p2" };
  confirm(dialog);
  assert.deepEqual(view.runs, [["pane.close", { pane: "p1" }]]);
});

test("フォーカスがない・ペインがない・知らない命令では、ダイアログを出さない", async () => {
  twoTabs({ focused: null });
  start();
  assert.equal((await press("close-tab")).length, 0);
  twoTabs();
  view.focused = { ...view.focused, pane: null };
  start();
  assert.equal((await press("close-pane")).length, 0);
  assert.equal((await press("focus")).length, 0);
  assert.deepEqual(view.runs, []);
});

test("render が最後まで走る", () => {
  twoTabs();
  const { v, cx } = start();
  v.render(cx);
});

test("Cmd+W: 最後のタブでなければ、確認済みにしない（ダイアログの間に最後になったら、アプリが space を閉じる前に聞く）", async () => {
  twoTabs();
  start();
  const [dialog] = await press("close-tab");
  assert.equal(dialog.props.command.args.confirmed, undefined);
  // 最後のタブなら、space も閉じると書き、確認済みにする（アプリの確認と二重にしない）
  twoTabs();
  view.spaces[0].tabs.pop();
  start();
  const [last] = await press("close-tab");
  assert.match(last.props.detail, /space も閉じます/);
  assert.equal(last.props.command.args.confirmed, true);
});

test("Cmd+Shift+W: 最後のタブの 1 つだけのペインは、tab.close を確認済みにして閉じる（pane.close は確認なしでは space を閉じない）", async () => {
  twoTabs();
  view.spaces[0].tabs.pop();
  view.spaces[0].tabs[0].panes = 1;
  view.panes = view.panes.filter((p) => p.pane === "p1");
  start();
  const [dialog] = await press("close-pane");
  assert.match(dialog.props.detail, /タブと space も閉じます/);
  assert.deepEqual(dialog.props.command, { name: "tab.close", args: { id: "t1", confirmed: true } });
});

test("ダイアログが開いたまま続けて押すと、前のダイアログを閉じてから開く（重ならない）", async () => {
  twoTabs();
  start();
  await press("close-tab");
  const first = state.overlays.at(-1)[2];
  await press("close-tab");
  const opened = state.overlays.filter((o) => o[0] === "open").map((o) => o[2]);
  const closed = state.overlays.filter((o) => o[0] === "close").map((o) => o[1]);
  assert.equal(opened.length, 2);
  assert.deepEqual(closed, [first]);
});

test("ダイアログの名前は、画面に出ている名前と同じ（ペインは見出し、タブはタブバー）", async () => {
  // ペインの見出しは、名前・シェルやエージェントのプログラム名・タイトルの順（同梱の pane mod と同じ）
  for (const [p, want] of [
    [{ title: "~" }, "bash"],
    [{ title: "" }, "bash"],
    [{ title: "~/dotfiles" }, "bash"],
    [{ name: "ログ", title: "~" }, "ログ"],
    [{ title: "vim main.js", program: { key: "vim", name: "Neovim" } }, "vim main.js"],
  ]) {
    twoTabs();
    Object.assign(view.panes[0], p);
    start();
    const [dialog] = await press("close-pane");
    assert.equal(dialog.props.title, `ペイン「${want}」を閉じますか？`);
  }
  // 名前のないタブは、タブバーと同じく、エージェントのいるペインの名前を出す（フォーカスはシェルの p2）
  twoTabs();
  Object.assign(view.panes[0], { title: "✳ Fix login bug", program: { key: "claude", name: "Claude Code", agent: true } });
  view.focused = { ...view.focused, pane: "p2", terminal: "term-p2" };
  start();
  const [dialog] = await press("close-tab");
  assert.equal(dialog.props.title, "タブ「Fix login bug」を閉じますか？");
  // 名前を付けたタブは、その名前
  twoTabs();
  Object.assign(view.spaces[0].tabs[0], { name: "作業A", named: true });
  start();
  assert.equal((await press("close-tab"))[0].props.title, "タブ「作業A」を閉じますか？");
});

test("ターミナルのない mod のペインには、ターミナルが終わるとは書かない", async () => {
  // t1 は、ターミナルの p1 と、Git Graph の mod のペイン p2
  twoTabs();
  Object.assign(view.panes[1], { terminal: null, mod: "git-graph", title: "git-graph", program: undefined });
  start();
  assert.equal((await press("close-tab"))[0].props.detail, "中の 1 個のターミナルも終わります。");
  view.focused = { ...view.focused, pane: "p2", terminal: null };
  assert.equal((await press("close-pane"))[0].props.detail, "");
  // mod だけのタブ
  twoTabs();
  Object.assign(view.spaces[0].tabs[1], { panes: 1 });
  Object.assign(view.panes[2], { terminal: null, mod: "git-graph", title: "git-graph", program: undefined });
  view.focused = { space: "s1", tab: "t2", pane: "p3", terminal: null };
  start();
  assert.equal((await press("close-tab"))[0].props.detail, "");
  assert.equal((await press("close-pane"))[0].props.detail, "タブに 1 つだけのペインなので、タブも閉じます。");
});
