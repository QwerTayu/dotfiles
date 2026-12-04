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
export const openOverlay = (o) => { state.overlays.push(["open", o]); };
export const nextCommand = () => new Promise(() => {});
export const checking = () => false;
export const readTextFile = async () => "";
export const writeTextFile = async () => {};
