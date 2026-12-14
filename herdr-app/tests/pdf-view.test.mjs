import { test } from "node:test";
import assert from "node:assert/strict";
import { state, reset } from "herdr";
import { ok, fail, tick, makeCx, gated } from "./helpers.mjs";
import PdfView from "../mods/pdf-view/main.js";

// ページの大きさ（pt）を並べた PDF を、`mutool pages` の出力の形にする
const pagesXml = (sizes) => sizes.map(([w, h], i) => `<page pagenum="${i + 1}">\n<MediaBox l="0" b="0" r="${w}" t="${h}" />\n</page>`).join("\n");
const isDraw = (cmd, args) => cmd.endsWith("mutool") && args[0] === "draw";
const isSips = (cmd) => cmd.endsWith("sips");
// mutool draw に渡したページ（"1-2,4" -> [1, 2, 4]）
const drawPages = (args) => args.at(-1).split(",").flatMap((r) => { const [a, b = a] = r.split("-").map(Number); return Array.from({ length: b - a + 1 }, (_, k) => a + k); });
const drawDpi = (args) => Number(args[args.indexOf("-r") + 1]);

// pdfs: パス -> ページの大きさの配列。hold(cmd, args) が true を返す呼び出しは、g に止めておく
// bytesOf(path): 描いた PNG のファイルの大きさ（既定は 1MB）
function handler(pdfs, { g, hold = () => false, pages, bytesOf = () => 1024 * 1024 } = {}) {
  return async (cmd, args) => {
    if (g && hold(cmd, args)) return g.hold(cmd, args);
    const name = cmd.split("/").pop();
    if (name === "realpath") return ok(`${args[0]}\n`);
    if (name === "stat" && args[1] === "%z %N") return ok(args.slice(2).map((p) => `${bytesOf(p)} ${p}`).join("\n") + "\n");
    if (name === "stat") return ok("1.5\n");
    if (name === "mutool" && args[0] === "pages") return pages ? pages(args[1]) : ok(pagesXml(pdfs[args[1]]));
    if (name === "mutool" && args[0] === "draw") return ok();
    if (name === "sips") return sipsAnswer(pdfs, args);
    return ok();
  };
}
// 描いた PNG の大きさ: ページの pt を、渡された dpi で px にしたもの（draw の呼び出しを覚えておいて引く）
function sipsAnswer(pdfs, args) {
  const draws = state.log.filter((c) => isDraw(c[0], c.slice(1)));
  return ok(args.filter((a) => a.endsWith(".png")).map((p) => {
    const i = Number(p.match(/p-(\d+)\.png$/)[1]);
    const d = draws.findLast((c) => drawPages(c).includes(i));
    const file = d.at(-2), dpi = drawDpi(d.slice(1));
    const [w, h] = pdfs[file][i - 1];
    return `${p}\n  pixelWidth: ${Math.round((w * dpi) / 72)}\n  pixelHeight: ${Math.round((h * dpi) / 72)}`;
  }).join("\n") + "\n");
}

async function open(file, pdfs, opts) {
  reset(handler(pdfs, opts), { file });
  const cx = makeCx();
  const v = new PdfView();
  v.init({}, cx);
  await tick();
  return { v, cx };
}
// rm -rf / rm -f で消したパス（1 回の rm で複数を消すこともある）
const removedPaths = () => state.log.filter((c) => c[0] === "/bin/rm").flatMap((c) => c.slice(2));
const a4 = (n) => Array.from({ length: n }, () => [595, 842]);

test("大きなページは、長い辺が 4096px を超えない細かさで描く", async () => {
  const pdfs = { "/d/poster.pdf": [[2384, 3370], [595, 842]] }; // A0 と A4
  const { v } = await open("/d/poster.pdf", pdfs);
  const d = state.log.find((c) => isDraw(c[0], c.slice(1)));
  const dpi = drawDpi(d.slice(1));
  assert.ok((3370 * dpi) / 72 <= 4096, `dpi ${dpi} では 3370pt が ${Math.round((3370 * dpi) / 72)}px になる`);
  // 描いた PNG の大きさから出し直したページの大きさ（pt）が、元の大きさと合う
  assert.ok(Math.abs(v.sizes[0].w - 2384) < 2 && Math.abs(v.sizes[0].h - 3370) < 2, JSON.stringify(v.sizes[0]));
  assert.equal(v.pngs.filter(Boolean).length, 2);
});

test("ふつうの大きさのページは 200 dpi で描く", async () => {
  await open("/d/a4.pdf", { "/d/a4.pdf": a4(3) });
  const d = state.log.find((c) => isDraw(c[0], c.slice(1)));
  assert.equal(drawDpi(d.slice(1)), 200);
});


test("描いている途中で別の PDF に替えても、前の PDF のページの大きさが入らない", async () => {
  const g = gated();
  const pdfs = { "/d/A.pdf": a4(100), "/d/B.pdf": a4(3) };
  // A の 9〜16 ページの sips と、B の mutool pages を止めておく
  const hold = (cmd, args) => (isSips(cmd) && args.some((a) => a.endsWith("/p-9.png"))) || (cmd.endsWith("mutool") && args[0] === "pages" && args[1] === "/d/B.pdf");
  const { v, cx } = await open("/d/A.pdf", pdfs, { g, hold });
  v.mode = "pages";
  const sips = g.take((cmd) => isSips(cmd));
  assert.ok(sips, "A の 9〜16 ページの sips が来ていない");
  v.switchTo("/d/B.pdf", cx);
  await tick();
  sips.resolve(sipsAnswer(pdfs, sips.args));
  await tick();
  assert.equal(v.file, "/d/B.pdf");
  assert.equal(v.sizes.length, 0, `B のページの大きさがまだないのに ${v.sizes.length} ページある`);
  v.render(cx); // Pages のとき、穴のある sizes で例外になっていた
  v.mode = "scroll";
  v.render(cx);
  // B の大きさが届いたら、B の 3 ページになる
  g.take(() => true).resolve(ok(pagesXml(pdfs["/d/B.pdf"])));
  await tick();
  assert.equal(v.sizes.length, 3);
});

test("描き直しの途中で失敗しても、出しているページの PNG を消さない", async () => {
  const pdfs = { "/d/C.pdf": a4(24) };
  const { v, cx } = await open("/d/C.pdf", pdfs);
  assert.equal(v.pngs.filter(Boolean).length, 24);
  // 描き直し（ファイルが書き換わった）。9〜16 ページの mutool draw が timeout で失敗する
  const base = handler(pdfs);
  state.handler = async (cmd, args) => {
    if (isDraw(cmd, args) && drawPages(args)[0] === 9) throw new Error("timeout");
    return base(cmd, args);
  };
  await new Promise((r) => setTimeout(r, 2)); // 描き直しのフォルダの名前（Date.now()）を、前と違うものにする
  v.build(cx);
  await tick();
  assert.match(v.error, /timeout/);
  const removed = removedPaths();
  for (const p of v.pngs) {
    const dir = `/H/.config/herdr-app/${p.slice(0, p.lastIndexOf("/"))}`;
    assert.ok(!removed.includes(dir), `出している ${p} のフォルダを消した`);
  }
  // 閉じたら、前のフォルダも描き直しのフォルダも消す
  const dirs = new Set(v.pngs.map((p) => `/H/.config/herdr-app/${p.slice(0, p.lastIndexOf("/"))}`));
  assert.equal(dirs.size, 2);
  state.log = [];
  await v.close();
  const closed = removedPaths();
  for (const d of dirs) assert.ok(closed.includes(d), `閉じても ${d} が残る`);
});

test("パスワード付きの PDF は、そう伝える", async () => {
  const { v } = await open("/d/enc.pdf", {}, { pages: () => fail("argument error: cannot authenticate password: /d/enc.pdf\n") });
  assert.match(v.error, /パスワード/);
  assert.doesNotMatch(v.error, /argument error/);
});

test("壊れた PDF は、warning を除いたメッセージを出す", async () => {
  const stderr = "format error: cannot find startxref\nwarning: trying to repair broken xref\nwarning: repairing PDF document\nsyntax error: invalid key in dict\n";
  const { v } = await open("/d/cut.pdf", {}, { pages: () => fail(stderr) });
  assert.match(v.error, /^PDF を読めませんでした/);
  assert.match(v.error, /cannot find startxref/);
  assert.doesNotMatch(v.error, /warning/);
});

test("mutool が時間切れになったときは、入れ方を案内しない", async () => {
  const { v } = await open("/d/slow.pdf", {}, { pages: () => { throw new Error("timed out after 30000ms"); } });
  assert.match(v.error, /timed out/);
  assert.doesNotMatch(v.error, /mutool がありません/);
});

test("mutool が入っていないときは、入れ方を案内する", async () => {
  reset(async (cmd, args) => {
    if (cmd.endsWith("mutool")) throw new Error("spawn ENOENT");
    if (cmd === "/bin/test") return fail("", 1);
    return handler({})(cmd, args);
  }, { file: "/d/x.pdf" });
  const v = new PdfView();
  v.init({}, makeCx());
  await tick();
  assert.match(v.error, /mutool がありません（brew install mupdf-tools）/);
});

test("描いている途中で閉じたら、描きかけのフォルダも消す", async () => {
  const g = gated();
  const { v } = await open("/d/A.pdf", { "/d/A.pdf": a4(24) }, { g, hold: (cmd, args) => isDraw(cmd, args) && drawPages(args)[0] === 9 });
  const draw = g.take(() => true);
  assert.ok(draw, "9〜16 ページの mutool draw が来ていない");
  const out = draw.args.find((a) => a.endsWith("/p-%d.png")).replace("/p-%d.png", "");
  await v.close();
  assert.ok(removedPaths().includes(out), `閉じても ${out} が残る`);
  // 閉じたあとに mutool が返っても、続きを描かない
  const before = state.log.length;
  draw.resolve(ok());
  await tick();
  assert.ok(!state.log.slice(before).some((c) => isDraw(c[0], c.slice(1))), "閉じたあとも描き続けた");
});

test("開いている間は、使っているフォルダを定期的に touch する（1 日たった掃除で消されない）", async () => {
  const { v, cx } = await open("/d/A.pdf", { "/d/A.pdf": a4(3) });
  state.log = [];
  cx.wake();
  await tick();
  const touch = state.log.find((c) => c[0] === "/usr/bin/touch");
  assert.ok(touch, "touch していない");
  assert.ok(touch.includes(`/H/.config/herdr-app/${v.dir}`));
});

test("16MiB を超えたページの PNG は、JPEG にして出す", async () => {
  const pdfs = { "/d/scan.pdf": a4(3) };
  const { v } = await open("/d/scan.pdf", pdfs, { bytesOf: (p) => (p.endsWith("/p-2.png") ? 20 * 1024 * 1024 : 1024 * 1024) });
  const jpg = state.log.find((c) => isSips(c[0]) && c.includes("jpeg"));
  assert.ok(jpg && jpg.some((a) => a.endsWith("/p-2.png")), "2 ページ目を JPEG にしていない");
  assert.match(v.pngs[1], /p-2\.jpg$/);
  assert.match(v.pngs[0], /p-1\.png$/);
  assert.match(v.pngs[2], /p-3\.png$/);
});

test("大きなページと同じ組のふつうのページは、200 dpi のまま描く", async () => {
  const pdfs = { "/d/mix.pdf": [[595, 842], [595, 842], [2384, 3370], [595, 842]] }; // A4・A4・A0・A4
  const { v } = await open("/d/mix.pdf", pdfs);
  const draws = state.log.filter((c) => isDraw(c[0], c.slice(1)));
  const dpiOf = {};
  for (const d of draws) for (const p of drawPages(d)) dpiOf[p] = drawDpi(d.slice(1));
  assert.deepEqual([dpiOf[1], dpiOf[2], dpiOf[4]], [200, 200, 200]);
  assert.ok(dpiOf[3] < 200 && (3370 * dpiOf[3]) / 72 <= 4096, `A0 のページが ${dpiOf[3]} dpi`);
  assert.equal(v.pngs.filter(Boolean).length, 4);
  assert.ok(Math.abs(v.sizes[2].w - 2384) < 2 && Math.abs(v.sizes[0].w - 595) < 2, JSON.stringify(v.sizes));
});

test("JPEG にしても 16MiB を超えるページは、縦横を縮めて収める", async () => {
  const pdfs = { "/d/noise.pdf": a4(2) };
  let jpgStats = 0;
  // 2 ページ目の PNG は 20MB。JPEG にした直後も 18MB で、縮めたあとは 8MB
  const bytesOf = (p) => (p.endsWith("/p-2.png") ? 20 * 1024 * 1024 : p.endsWith("/p-2.jpg") ? (jpgStats++ === 0 ? 18 : 8) * 1024 * 1024 : 1024 * 1024);
  const { v } = await open("/d/noise.pdf", pdfs, { bytesOf });
  const z = state.log.find((c) => isSips(c[0]) && c.includes("-Z"));
  assert.ok(z, "JPEG を縮めていない");
  assert.ok(z.some((a) => a.endsWith("/p-2.jpg")));
  assert.match(v.pngs[1], /p-2\.jpg$/);
  assert.equal(v.error, null);
});

// ダイアログ（props.overlay）で開いた pdf-view を、窓の大きさ（winW×winH）にする
async function openDialog(file, pdfs, [winW, winH] = [1600, 1000]) {
  reset(handler(pdfs), { file, overlay: "ov1" });
  const v = new PdfView();
  v.init({}, makeCx());
  await tick();
  v.width = winW;
  v.height = winH;
  return v;
}
const ROOM_H = 1000 - 40 * 2 - 34; // 窓の高さから、上下のあきと見出しを引いた高さ

test("ダイアログの Scroll では、1 ページ全体が窓の高さに収まる幅にし、カードの幅をページに合わせる", async () => {
  // 窓の 85% の横長のダイアログで、縦長のページの左右に大きな余白が出ていた
  const v = await openDialog("/d/a.pdf", { "/d/a.pdf": a4(3) });
  assert.equal(v.mode, "scroll");
  assert.equal(v.pageHeight(0), ROOM_H, "1 ページ目の高さが、窓の高さいっぱいでない");
  const w = v.scrollWidth(0);
  assert.equal(w, Math.round((ROOM_H * 595) / 842));
  // 3 ページぶんは窓に収まらないので、カードの高さは窓いっぱいにして、続きはスクロールにする
  const total = v.rowHeights().reduce((a, b) => a + b, 0);
  assert.deepEqual(v.card(w, total), [Math.max(w, 600), 34 + ROOM_H]);
  v.render(makeCx());
});

test("ダイアログの Scroll で 1 ページだけの PDF は、カードの高さもページに合わせる", async () => {
  const v = await openDialog("/d/one.pdf", { "/d/one.pdf": [[842, 595]] }); // 横向きの A4
  const w = v.scrollWidth(0), total = v.rowHeights().reduce((a, b) => a + b, 0);
  assert.equal(total, v.pageHeight(0), "上下に余白が付いている");
  assert.deepEqual(v.card(w, total), [w, 34 + v.pageHeight(0)]);
});

test("ダイアログの Pages では、カードをページとめくる欄にぴったり合わせる", async () => {
  const v = await openDialog("/d/a.pdf", { "/d/a.pdf": a4(2) });
  v.setMode("pages");
  const [w, h] = v.pageSize();
  assert.equal(h, ROOM_H - 34, "ページの高さが、窓からめくる欄を引いた高さいっぱいでない");
  assert.deepEqual(v.card(w, h + 34), [Math.max(w, 600), 34 + ROOM_H]);
  v.render(makeCx());
});

test("タブで開いたときは、今までどおり欄の幅に合わせて余白を付ける", async () => {
  const { v } = await open("/d/a.pdf", { "/d/a.pdf": a4(2) });
  v.width = 900;
  v.height = 1000;
  assert.equal(v.overlay, false);
  assert.equal(v.scrollWidth(0), 900 - 20 * 2);
  assert.equal(v.rowHeights()[0], v.pageHeight(0) + 14 + 20);
});
