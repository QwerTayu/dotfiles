// herdr の関数の代わり。exec は state.handler に答えさせ、呼ばれたコマンドを state.log に残す
export const state = { handler: null, log: [], props: {}, list: null, overlays: [] };
export function reset(handler, props = {}) {
  state.handler = handler;
  state.log = [];
  state.props = props;
  state.list = null;
  state.overlays = [];
}
export async function exec(cmd, args = [], options) {
  state.log.push([cmd, ...args]);
  if (!state.handler) throw new Error(`exec に答えがない: ${cmd}`);
  return state.handler(cmd, args, options);
}
export const props = () => state.props;
export const watchFolder = () => { const p = new Promise(() => {}); p.cancel = () => {}; return p; };
export const pickFiles = async () => null;
export const appHome = () => "/H/.config/herdr-app";
export const home = () => "/H";
export const theme = () => new Proxy({}, { get: () => "#000000" });
export const settings = () => ({ zoom: 1 });
export const closeOverlay = (id) => { state.overlays.push(["close", id]); };
let overlayCount = 0;
export const openOverlay = (o) => { const id = `ov${++overlayCount}`; state.overlays.push(["open", o, id]); return id; };
export const checking = () => false;
export const readTextFile = async () => "";
export const writeTextFile = async () => {};

// tabs-qt 用: タブ・ペイン・フォーカスと、キーから mod に届く命令（send で届ける）
export const view = { spaces: [], panes: [], focused: null, runs: [], waiters: [] };
export function setView(v = {}) { Object.assign(view, { spaces: [], panes: [], focused: null, runs: [], waiters: [] }, v); }
export function send(cmd) {
  const w = view.waiters.shift();
  if (!w) throw new Error("nextCommand を待っている loop がない");
  w(cmd);
}
export const nextCommand = () => new Promise((r) => view.waiters.push(r));
export const spaces = () => view.spaces;
export const panes = () => view.panes;
export const focused = () => view.focused;
export const run = (name, args) => { view.runs.push([name, args]); return null; };
export const window = () => null;
export const shared = () => undefined;
export const layout = () => ({ id: "root", children: [] });
