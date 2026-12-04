import { test } from "node:test";
import assert from "node:assert/strict";
import { state, reset } from "herdr";
import { ok, fail, tick, makeCx, gated } from "./helpers.mjs";
import PdfView from "../mods/pdf-view/main.js";

// ページの大きさ（pt）を並べた PDF を、`mutool pages` の出力の形にする
const pagesXml = (sizes) => sizes.map(([w, h], i) => `<page pagenum="${i + 1}">\n<MediaBox l="0" b="0" r="${w}" t="${h}" />\n</page>`).join("\n");
const isDraw = (cmd, args) => cmd.endsWith("mutool") && args[0] === "draw";
const isSips = (cmd) => cmd.endsWith("sips");
const drawRange = (args) => args.at(-1).split("-").map(Number); // "9-16" -> [9, 16]
const drawDpi = (args) => Number(args[args.indexOf("-r") + 1]);

// pdfs: パス -> ページの大きさの配列。hold(cmd, args) が true を返す呼び出しは、g に止めておく
function handler(pdfs, { g, hold = () => false, pages } = {}) {
  return async (cmd, args) => {
    if (g && hold(cmd, args)) return g.hold(cmd, args);
    const name = cmd.split("/").pop();
    if (name === "realpath") return ok(`${args[0]}\n`);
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
    const d = draws.findLast((c) => { const [a, b] = drawRange(c); return a <= i && i <= b; });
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

