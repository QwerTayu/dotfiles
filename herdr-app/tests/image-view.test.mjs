import { test } from "node:test";
import assert from "node:assert/strict";
import { state, reset } from "herdr";
import { ok, tick, makeCx } from "./helpers.mjs";
import ImageView from "../mods/image-view/main.js";

// 画像の大きさ（sips -g の答え）をファイルごとに決めて、image-view の exec に答える
function handler({ sizes = {}, files = ["a.png"] } = {}) {
  return async (cmd, args) => {
    const name = cmd.split("/").pop();
    if (name === "realpath") return ok(`${args[0]}\n`);
    if (name === "ls") return ok(files.join("\n") + "\n");
    if (name === "stat") return ok(args[1] === "%z %Fm" ? "1000 1.5\n" : "1.5\n");
    if (name === "sips" && args[0] === "-g") {
      const [w, h] = sizes[args.at(-1)] ?? [800, 600];
      return ok(`${args.at(-1)}\n  pixelWidth: ${w}\n  pixelHeight: ${h}\n`);
    }
    return ok();
  };
}

async function open(file, opts) {
  reset(handler(opts), { file });
  const cx = makeCx();
  const v = new ImageView();
  v.init({}, cx);
  await tick();
  return { v, cx };
}

test("大きな画像は、表示用に縮めた PNG を出す（元の大きさは覚えておく）", async () => {
  // 6016x6016 の画像は、そのまま image() に渡すと真っ白になった
  const { v } = await open("/d/big.jpg", { sizes: new Proxy({}, { get: (_t, p) => (String(p).includes("-s.png") ? [4096, 4096] : [6016, 6016]) }), files: ["big.jpg"] });
  const resize = state.log.find((c) => c[0].endsWith("sips") && c.includes("-Z"));
  assert.ok(resize, "sips -Z で縮めていない");
  assert.equal(resize[resize.indexOf("-Z") + 1], "4096");
  assert.match(v.img.path, /-s\.png$/);
  assert.equal(v.img.w, 6016);
  assert.equal(v.img.h, 6016);
  assert.equal(v.img.scaled, true);
  v.render(makeCx());
});

test("4096 以下の画像は縮めない", async () => {
  const { v } = await open("/d/small.png", { sizes: new Proxy({}, { get: () => [4096, 2000] }), files: ["small.png"] });
  assert.ok(!state.log.some((c) => c[0].endsWith("sips") && c.includes("-Z")));
  assert.doesNotMatch(v.img.path, /-s\.png$/);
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
