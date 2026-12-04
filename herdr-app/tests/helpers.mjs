// テストの道具: 答えを止められる exec、cx の代わり、待つ関数
export const ok = (stdout = "") => ({ code: 0, stdout, stderr: "" });
export const fail = (stderr, code = 1) => ({ code, stdout: "", stderr });
export const tick = async (n = 30) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };

// 長い sleep（見張りや定期の処理）は、テストが wake() を呼ぶまで返さない
export function makeCx() {
  const sleepers = [];
  const cx = {
    spawn: (f) => { f(cx); },
    notify() {},
    sleep: (ms) => (ms >= 10000 ? new Promise((r) => sleepers.push(r)) : new Promise((r) => setTimeout(r, 0))),
    focus_handle: () => ({ focus() {}, is_focused: () => false }),
    stop_propagation() {},
    wake() { sleepers.splice(0).forEach((r) => r()); },
  };
  return cx;
}

// 答えを手で返すための入れ物。hold で止めた呼び出しを、take(pred) で取り出して答える
export function gated() {
  const held = [];
  return {
    held,
    hold(cmd, args) { return new Promise((resolve, reject) => held.push({ cmd, args, resolve, reject })); },
    take(pred) { const i = held.findIndex((c) => pred(c.cmd, c.args)); return i < 0 ? null : held.splice(i, 1)[0]; },
  };
}
