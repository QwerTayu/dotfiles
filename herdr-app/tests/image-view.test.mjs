import { test } from "node:test";
import assert from "node:assert/strict";
import { state, reset } from "herdr";
import { ok, fail, tick, makeCx, gated } from "./helpers.mjs";
import ImageView from "../mods/image-view/main.js";

// 画像の大きさ（sips -g の答え）とファイルの大きさ（stat -f %z の答え）を決めて、image-view の exec に答える。
// px: 元の画像の縦横。bytes: 元のファイルの大きさ。out(path): sips で作ったファイルの大きさ。alpha: 透過があるか
const MB = 1024 * 1024;
// g と hold(cmd, args) を渡すと、hold が true を返す呼び出しを g に止めておく
function handler({ files = ["a.png"], px = [800, 600], bytes = 1000, out = () => MB, alpha = false, g, hold = () => false } = {}) {
  return async (cmd, args) => {
    if (g && hold(cmd, args)) return g.hold(cmd, args);
    const name = cmd.split("/").pop();
    if (name === "realpath") return ok(`${args[0]}\n`);
    if (name === "ls") return ok(files.join("\n") + "\n");
    if (name === "stat" && args[1] === "%z %Fm") return ok(`${bytes} 1.5\n`);
    if (name === "stat" && args[1] === "%z") return ok(`${/-s\d+\./.test(args[2]) ? out(args[2]) : bytes}\n`);
    if (name === "stat") return ok("1.5\n");
    if (name === "sips" && args[0] === "-g" && args[1] === "hasAlpha") return ok(`${args[2]}\n  hasAlpha: ${alpha ? "yes" : "no"}\n`);
    if (name === "sips" && args[0] === "-g") return ok(`${args.at(-1)}\n  pixelWidth: ${px[0]}\n  pixelHeight: ${px[1]}\n`);
    return ok();
  };
}
const resizes = () => state.log.filter((c) => c[0].endsWith("sips") && c.includes("-Z"));

async function open(file, opts) {
  reset(handler(opts), { file });
  const cx = makeCx();
  const v = new ImageView();
  v.init({}, cx);
  await tick();
  return { v, cx };
}

test("16MiB を超える画像は、表示用に JPEG にして出す（元の大きさは覚えておく）", async () => {
  // 16MiB を超えるファイルは、image() に渡すと真っ白になった
  const { v } = await open("/d/big.jpg", { files: ["big.jpg"], px: [6016, 6016], bytes: 20 * MB, out: () => 5 * MB });
  const r = resizes();
  assert.equal(r.length, 1, "sips で小さくしていない");
  assert.equal(r[0][r[0].indexOf("-Z") + 1], "6016"); // 縦横はそのまま
  assert.ok(r[0].includes("jpeg"));
  assert.match(v.img.path, /-s0\.jpg$/);
  assert.equal(v.img.w, 6016);
  assert.equal(v.img.scaled, true);
  v.render(makeCx());
});

test("透過のある画像は PNG のまま、収まるまで縦横を縮める", async () => {
  const { v } = await open("/d/big.png", { files: ["big.png"], px: [4096, 4096], bytes: 30 * MB, alpha: true, out: (p) => (p.includes("-s0.") ? 20 * MB : 10 * MB) });
  const sides = resizes().map((c) => Number(c[c.indexOf("-Z") + 1]));
  assert.equal(sides.length, 2);
  assert.ok(sides[1] < sides[0]);
  assert.ok(resizes().every((c) => c.includes("png")));
  assert.match(v.img.path, /-s1\.png$/);
});

test("透過のある画像は、1 回目から縦横を縮める（同じ縦横の PNG を作り直さない）", async () => {
  // 同じ縦横の PNG にしても、ファイルの大きさはほとんど変わらない（17,647,528 → 17,660,545 バイト）
  await open("/d/a.png", { files: ["a.png"], px: [2100, 2100], bytes: 17647528, alpha: true, out: () => 9 * MB });
  const first = Number(resizes()[0][resizes()[0].indexOf("-Z") + 1]);
  assert.ok(first <= 1575, `1 回目が ${first}px（元は 2100px）`);
});

test("16MiB 以下の画像は、縦横が大きくても小さくしない", async () => {
  const { v } = await open("/d/wide.png", { files: ["wide.png"], px: [6016, 6016], bytes: 15 * MB });
  assert.equal(resizes().length, 0);
  assert.equal(v.img.scaled, false);
});

test("隠しファイルの画像を開いても、めくりの位置が崩れない", async () => {
  const { v, cx } = await open("/d/.hidden.png", { files: ["a.png", "b.png", ".hidden.png"] });
  assert.ok(v.siblings.includes("/d/.hidden.png"), JSON.stringify(v.siblings));
  assert.equal(v.siblings.length, 3);
  v.step(1, cx);
  const next = v.file;
  await tick();
  v.switchTo("/d/.hidden.png", cx);
  await tick();
  v.step(-1, cx);
  assert.notEqual(v.file, next, "← と → で同じ画像に飛ぶ");
});

test("拡張子が一覧の形でない画像を開いても、今の画像を一覧に入れる", async () => {
  const { v } = await open("/d/scan.jp2", { files: ["a.png", "scan.jp2"] });
  assert.deepEqual(v.siblings, ["/d/a.png", "/d/scan.jp2"]);
});

test("同じフォルダの中で隠しファイルに替えても、一覧に入れる", async () => {
  const { v, cx } = await open("/d/a.png", { files: ["a.png", "b.png", ".hidden.png"] });
  assert.equal(v.siblings.length, 2);
  v.switchTo("/d/.hidden.png", cx);
  await tick();
  assert.ok(v.siblings.includes("/d/.hidden.png"), JSON.stringify(v.siblings));
});

test("開いている間は、写した画像を定期的に touch する（1 日たった掃除で消されない）", async () => {
  const { v, cx } = await open("/d/a.png");
  state.log = [];
  cx.wake();
  await tick();
  const touch = state.log.find((c) => c[0] === "/usr/bin/touch");
  assert.ok(touch, "touch していない");
  assert.ok(touch.includes(`/H/.config/herdr-app/${v.img.path}`));
});

// rm（すぐ消す）と sh -c 'sleep …; rm -f "$@"'（あとで消す）で消すパス
const removed = () => state.log.flatMap((c) => (c[0] === "/bin/rm" ? c.slice(2) : c[0] === "/bin/sh" ? c.slice(4) : []));

test("変換の途中で閉じたら、作りかけのファイルも消す（閉じたあとに書き終わる分は、あとで消す）", async () => {
  const g = gated();
  const { v } = await open("/d/photo.heic", { files: ["photo.heic"], g, hold: (cmd, args) => cmd.endsWith("sips") && args[0] === "-s" });
  const conv = g.take(() => true);
  assert.ok(conv, "sips の変換が来ていない");
  const dest = conv.args.at(-1);
  await v.close();
  // アプリは閉じたあとタスクを取り消すので、conv の答えは返さない（ここで止まったまま）
  assert.ok(removed().includes(dest), `閉じても ${dest} を消していない`);
  const later = state.log.find((c) => c[0] === "/bin/sh");
  assert.ok(later && later.includes(dest), "閉じたあとに書き終わる分を、あとで消していない");
});

test("縮小に失敗しても、写したファイルと作りかけのファイルを残さない", async () => {
  reset(null);
  const base = handler({ files: ["big.jpg"], px: [6016, 6016], bytes: 20 * MB });
  reset(async (cmd, args) => (cmd.endsWith("sips") && args.includes("-Z") ? fail("boom") : base(cmd, args)), { file: "/d/big.jpg" });
  const v = new ImageView();
  v.init({}, makeCx());
  await tick();
  assert.match(v.error, /boom/);
  const dest = state.log.find((c) => c[0] === "/bin/cp").at(-1);
  const out = state.log.find((c) => c[0].endsWith("sips") && c.includes("-Z")).at(-1);
  assert.ok(removed().includes(dest), `写した ${dest} が残る`);
  assert.ok(removed().includes(out), `作りかけの ${out} が残る`);
  assert.equal(v.making.size, 0);
});

test("縦横がわからない 16MiB 超の画像も、形式を変えて小さくする", async () => {
  const { v } = await open("/d/odd.webp", { files: ["odd.webp"], px: [0, 0], bytes: 20 * MB, out: () => 5 * MB });
  assert.equal(v.error, null, v.error);
  const conv = state.log.find((c) => c[0].endsWith("sips") && c.includes("jpeg"));
  assert.ok(conv, "JPEG にしていない");
  assert.ok(!conv.includes("-Z"), "縦横がわからないのに -Z を付けた");
  assert.match(v.img.path, /-s0\.jpg$/);
});

// ダイアログ（props.overlay）で開いた image-view を、窓の大きさ（winW×winH）にする
async function openDialog(px, [winW, winH] = [1600, 1000]) {
  reset(handler({ files: ["a.png"], px }), { file: "/d/a.png", overlay: "ov1" });
  const v = new ImageView();
  v.init({}, makeCx());
  await tick();
  v.width = winW;
  v.height = winH;
  return v;
}
const shownSize = (v) => [Math.round(v.img.w * v.fitZoom()), Math.round(v.img.h * v.fitZoom())];

test("ダイアログでは、カードを画像にぴったり合わせる（縦長の画像で横に余白を出さない）", async () => {
  // 750x1334 のスクリーンショットが、窓の 85% の横長のダイアログの真ん中に小さく出ていた
  const v = await openDialog([750, 1334]);
  const [w, h] = shownSize(v);
  assert.equal(h, 1000 - 40 * 2 - 34, "窓の高さいっぱいまで使っていない");
  const [cw, ch] = v.card(w, h);
  assert.equal(ch, 34 + h, "カードの高さが、見出しと画像の高さと違う");
  assert.equal(cw, Math.max(w, 560), "カードの幅が、画像の幅（見出しが収まる最小の幅まで）と違う");
  v.render(makeCx());
});

test("ダイアログでは、横長の画像も画像の大きさのカードにする", async () => {
  const v = await openDialog([3000, 1000]);
  const [w, h] = shownSize(v);
  assert.equal(w, 1600 - 40 * 2);
  assert.deepEqual(v.card(w, h), [w, 34 + h]);
});

test("ダイアログで拡大して窓からはみ出す分は、カードを窓に収めてスクロールにする", async () => {
  const v = await openDialog([400, 300]);
  assert.deepEqual(v.card(400, 300), [560, 34 + 300]);
  assert.deepEqual(v.card(4000, 3000), [1600 - 80, 1000 - 80]);
});

test("タブで開いたときは、今までどおりペインいっぱいに余白を付けて収める", async () => {
  const { v } = await open("/d/a.png", { files: ["a.png"], px: [750, 1334] });
  v.width = 1600;
  v.height = 1000;
  assert.equal(v.overlay, false);
  assert.equal(v.fitZoom(), (1000 - 34 - 16 * 2) / 1334);
});
