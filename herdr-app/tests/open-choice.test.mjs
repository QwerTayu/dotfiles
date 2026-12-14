import { test } from "node:test";
import assert from "node:assert/strict";
import { state, reset } from "herdr";
import { ok, tick, makeCx } from "./helpers.mjs";
import { readFileSync } from "node:fs";
import OpenChoice from "../mods/open-choice/main.js";

function dialog(path) {
  reset(async () => ok(), { path, overlay: "ov1" });
  const cx = makeCx();
  const v = new OpenChoice();
  v.init({}, cx);
  return { v, cx };
}

test("PDF は 3 択で、1 番で PDF View のダイアログを開いて自分を閉じる", async () => {
  const { v, cx } = dialog("/d/paper.pdf");
  assert.deepEqual(v.options.map((o) => o.label), ["View in Herdr", "Open with the default app", "Reveal in Finder"]);
  v.choose(1, cx);
  await tick();
  assert.equal(state.overlays[0][0], "open");
  assert.equal(state.overlays[0][1].mod, "pdf-view");
  assert.deepEqual(state.overlays[0][1].props, { file: "/d/paper.pdf" });
  assert.deepEqual(state.overlays[1], ["close", "ov1"]);
  // PDF View も、窓いっぱいを枠なしで受け取り、ページの大きさのカードを自分で描く
  assert.equal(state.overlays[0][1].frame, "none");
  assert.equal(state.overlays[0][1].width, 1);
  assert.equal(state.log.length, 0, "open コマンドを走らせた");
  v.render(cx);
});

test("画像の 1 番は Image View、2 番は既定のアプリ、3 番は Finder", async () => {
  let { v, cx } = dialog("/d/photo.HEIC");
  v.choose(1, cx);
  assert.equal(state.overlays[0][1].mod, "image-view");
  // image-view は窓いっぱいを枠なしで受け取り、画像の大きさのカードを自分で描く
  assert.equal(state.overlays[0][1].frame, "none");
  assert.equal(state.overlays[0][1].width, 1);
  assert.equal(state.overlays[0][1].height, 1);
  ({ v, cx } = dialog("/d/photo.png"));
  v.choose(2, cx);
  await tick();
  assert.deepEqual(state.log[0], ["/usr/bin/open", "/d/photo.png"]);
  ({ v, cx } = dialog("/d/photo.png"));
  v.choose(3, cx);
  await tick();
  assert.deepEqual(state.log[0], ["/usr/bin/open", "-R", "/d/photo.png"]);
});

test("ほかのファイルは今までどおり 2 択で、3 番はない", async () => {
  const { v, cx } = dialog("/d/notes.txt");
  assert.deepEqual(v.options.map((o) => o.label), ["Open with the default app", "Reveal in Finder"]);
  v.choose(3, cx);
  await tick();
  assert.equal(state.log.length, 0);
  v.choose(1, cx);
  await tick();
  assert.deepEqual(state.log[0], ["/usr/bin/open", "/d/notes.txt"]);
});

test("画像の拡張子の一覧が、image-view と同じ", () => {
  const src = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
  const exts = (re) => re.match(/\\.\(([^)]*)\)\$/)[1].split("|").sort();
  const image = src("../mods/image-view/main.js").match(/const IMAGE_EXT = (\/.*\/i);/)[1];
  const choice = src("../mods/open-choice/main.js").match(/ext: (\/.*\/i), mod: "image-view"/)[1];
  assert.deepEqual(exts(choice), exts(image));
});
