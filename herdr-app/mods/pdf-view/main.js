// PDF View: PDF を 1 ページずつ PNG にして（mupdf-tools の mutool draw）、画像として見せる。
// 「縦に並べてスクロール」と「1 ページずつめくる」を切り替えられ、拡大・縮小ができる。
// ファイルが書き換わったら（LaTeX のビルドなど）、描き直す。描き直す間は、前のページを出したままにする。
// 開き方: コマンドパレットの「PDF View」（ファイルを選ぶ）、ターミナルの .pdf のパスを Cmd+クリックして出る open-choice の 1 番（View in Herdr）、
// またはターミナルで `pdfview <ファイル>`（props.file）。
//
// キー（このペインにフォーカスがあるとき）
//   → ↓ Space PageDown / ← ↑ PageUp    次・前のページ（Pages のとき。Scroll のときは ↓↑ 以外でページ単位に飛ぶ）
//   Home / End                            最初・最後のページ
//   + - / = -    拡大・縮小      0  幅（Pages のときはページ全体）に合わせる
import { View, div, image } from "gpui-kit";
import { v_flex, h_flex, v_virtual_list, Scrollbar, VirtualListScrollHandle } from "gpui-base";
import { props, watchFolder, pickFiles, exec, appHome, theme, settings, closeOverlay, nextCommand, checking } from "herdr";

const CACHE_REL = "cache/pdf-view"; // image() は ~/.config/herdr-app からの相対パスで読む
const MUTOOL = "/opt/homebrew/bin/mutool"; // Brewfile の mupdf-tools
const DPI = 200; // 描く細かさ。幅 1000px ほどで出しても、Retina でぼやけない
// image() は 16MiB を超えるファイルを描かない（真っ白になる）。描いたページの PNG がこれを超えたら、JPEG にして出す。
// 大きなページ（ポスターなど）は PNG が大きくなりやすいので、長い辺が MAX_SIDE（px）を超えない細かさで描く
const MAX_BYTES = 16 * 1024 * 1024 - 64 * 1024;
const MAX_SIDE = 4096;
const CHUNK = 8; // 一度に描くページ数。描けたぶんから出す
const HEADER_H = 34;
const GAP = 14; // ページの間（px）
const PAD = 20; // ページのまわりの余白（px）。タブで開いたときだけ
// ダイアログ（open-choice の 1 番）では窓いっぱいを枠なしで受け取り、ページに合わせた大きさのカードを真ん中に描く（image-view と同じ）。
// カードと窓の端のあき、見出しのボタンが収まるカードの最小の幅
const MARGIN = 40, CARD_MIN_W = 600, CARD_MIN_H = 240;
const NAV_H = 34; // Pages のときの、下のめくるボタンの欄
const ERROR_H = 24; // 描き直しに失敗したときに見出しの下に出す知らせの高さ
const ZOOM_MIN = 0.2, ZOOM_MAX = 6;
// 開いている間、写したファイルを 1 時間ごとに touch する。開くたびに 1 日より古いキャッシュを消すので、
// 1 日以上開いたままのペインのファイルが消されないようにする
const KEEP_ALIVE = 60 * 60 * 1000;

const dirname = (p) => p.slice(0, p.lastIndexOf("/")) || "/";
const basename = (p) => p.slice(p.lastIndexOf("/") + 1);

// `mutool pages` の出力から、ページごとの大きさ（pt）を出す。CropBox があればそれ、なければ MediaBox。Rotate が 90・270 なら縦横を入れ替える
function parsePages(text) {
  const pages = [];
  for (const m of text.matchAll(/<page pagenum="\d+">([\s\S]*?)<\/page>/g)) {
    const body = m[1];
    const box = body.match(/<CropBox l="([-\d.]+)" b="([-\d.]+)" r="([-\d.]+)" t="([-\d.]+)"/) ?? body.match(/<MediaBox l="([-\d.]+)" b="([-\d.]+)" r="([-\d.]+)" t="([-\d.]+)"/);
    let w = box ? Math.abs(box[3] - box[1]) : 595, h = box ? Math.abs(box[4] - box[2]) : 842;
    const rot = Number(body.match(/<Rotate v="(-?\d+)"/)?.[1] ?? 0);
    if (Math.abs(rot) % 180 === 90) [w, h] = [h, w];
    pages.push({ w: w || 595, h: h || 842 });
  }
  return pages;
}

// mutool のエラーを、出す文にする。パスワード付きはそう伝え、ほかは warning の行を除いて並べる
function pdfError(stderr, fallback) {
  if (/cannot authenticate password/i.test(stderr)) return "パスワード付きの PDF は開けません（「Preview」で開いてください）";
  const lines = stderr.split("\n").map((l) => l.trim()).filter((l) => l && !/^warning:/i.test(l));
  return lines.length ? `${fallback}: ${lines.join(" / ")}` : fallback;
}

export default class PdfView extends View {
  init(_props, cx) {
    this.file = null;
    this.sizes = []; // ページごとの大きさ（pt）{ w, h }
    this.pngs = []; // ページごとの PNG（~/.config/herdr-app からの相対）。まだなら undefined
    this.dir = null; // 今出している PNG のフォルダ（相対）
    this.leftovers = []; // 描き直しに失敗したが、ページを差し替えたので残しているフォルダ（相対）。次に描き終えたときか、閉じるときに消す
    this.error = null;
    this.rendering = false;
    this.again = false;
    this.done = 0; // 描き終えたページ数（描いている途中の表示用）
    this.mode = "scroll";
    this.page = 0; // Pages のときのページ（0 から）
    this.zoom = 1; // 1 = 幅（Pages はページ全体）に合わせる
    this.width = 800;
    this.height = 600;
    this.mtime = null;
    this.toTop = false;
    this.handle = cx.focus_handle();
    this.scroll = VirtualListScrollHandle.new();
    this.watch = null;
    this.seq = 0;
    this.building = null; // 描いている途中のフォルダ（相対）。閉じたら、これも消す
    this.closed = false;
    if (!checking()) exec("/usr/bin/find", [`${appHome()}/${CACHE_REL}`, "-mindepth", "1", "-maxdepth", "1", "-mtime", "+0", "-exec", "/bin/rm", "-rf", "{}", "+"]).catch(() => {});
    const file = props()?.file;
    if (file) this.switchTo(file, cx);
    cx.spawn(async (cx) => {
      for (;;) {
        await cx.sleep(KEEP_ALIVE);
        const dirs = [this.dir, ...this.leftovers, this.building].filter(Boolean);
        if (dirs.length) exec("/usr/bin/touch", dirs.map((d) => `${appHome()}/${d}`)).catch(() => {});
      }
    });
    // 外からの操作（`herdr-app do pdf-view.<命令>`）: scroll / pages / next / prev / first / last / page-N / zoom-in / zoom-out / fit / focus
    cx.spawn(async (cx) => {
      for (;;) {
        const c = await nextCommand();
        this.command(c, cx);
        cx.notify();
      }
    });
  }

  command(c, cx) {
    const m = c.match(/^page-(\d+)$/);
    if (c === "focus") this.handle.focus();
    else if (c === "scroll" || c === "pages") this.setMode(c);
    else if (c === "next") this.go(this.current() + 1);
    else if (c === "prev") this.go(this.current() - 1);
    else if (c === "first") this.go(0);
    else if (c === "last") this.go(this.sizes.length - 1);
    else if (m) this.go(Number(m[1]) - 1);
    else if (c === "zoom-in") this.zoomBy(1.25);
    else if (c === "zoom-out") this.zoomBy(1 / 1.25);
    else if (c === "fit") this.zoom = 1;
  }

  async close() {
    this.closed = true;
    this.watch?.cancel();
    this.scroll.release();
    const dirs = [this.dir, ...this.leftovers, this.building].filter(Boolean);
    if (dirs.length) await exec("/bin/rm", ["-rf", ...dirs.map((d) => `${appHome()}/${d}`)]);
  }

  // 前に描いたフォルダ（this.dir と leftovers）を、keep 以外消す
  dropOld(keep) {
    const dirs = [this.dir, ...this.leftovers].filter((d) => d && d !== keep);
    this.leftovers = [];
    if (dirs.length) exec("/bin/rm", ["-rf", ...dirs.map((d) => `${appHome()}/${d}`)]);
  }

  open(cx) {
    cx.spawn(async (cx) => {
      const picked = await pickFiles({ prompt: "PDF を選ぶ", multiple: false });
      if (picked?.length) this.switchTo(picked[0], cx);
    });
  }

  switchTo(file, cx) {
    this.toTop = this.file !== null && this.sizes.length > 0; // 別のファイルに替えたときは、ページの大きさがわかってから先頭に戻す（0 枚のうちに戻すと、ずれた所から始まる）
    const seq = ++this.seq;
    this.dropOld(null);
    this.file = file;
    this.sizes = [];
    this.pngs = [];
    this.dir = null;
    this.error = null;
    this.page = 0;
    this.zoom = 1;
    this.mtime = null;
    cx.spawn(async (cx) => {
      // シンボリックリンクは、たどった本物のパスで開く（macOS は本物のパスで変更を知らせてくる）
      const real = (await exec("/bin/realpath", [file]).catch(() => null))?.stdout?.trim();
      if (seq !== this.seq) return;
      if (real) this.file = real;
      this.build(cx);
      this.follow(cx);
    });
    cx.notify();
  }

  // ページの大きさを読み、CHUNK ページずつ PNG にする。描けたページから差し替える（描き直しのときも、前のページを出したまま）。
  // 描いている途中にファイルが書き換わったら、終わってからもう一度描く
  build(cx) {
    if (this.rendering) { this.again = true; return; }
    this.rendering = true;
    this.again = false;
    this.done = 0;
    const seq = this.seq, file = this.file;
    const rel = `${CACHE_REL}/${Date.now()}`;
    const out = `${appHome()}/${rel}`;
    this.building = rel;
    cx.spawn(async (cx) => {
      const stale = () => this.closed || seq !== this.seq || file !== this.file;
      try {
        const st = await exec("/usr/bin/stat", ["-f", "%Fm", file]);
        if (st.code !== 0) throw new Error(`ファイルがありません: ${file}`);
        const mtime = st.stdout.trim();
        // exec は、コマンドがないときのほか、時間切れでも reject する。入れ方を案内するのは、mutool のファイルがないときだけ
        const info = await exec(MUTOOL, ["pages", file]).catch(async (e) => {
          const there = await exec("/bin/test", ["-x", MUTOOL]).catch(() => ({ code: 1 }));
          throw new Error(there.code === 0 ? `PDF を読めませんでした: ${e.message ?? e}` : "mutool がありません（brew install mupdf-tools）");
        });
        const sizes = parsePages(info.stdout);
        if (!sizes.length) throw new Error(pdfError(info.stderr ?? "", "PDF を読めませんでした"));
        if (stale()) return;
        this.sizes = sizes;
        this.pngs.length = sizes.length; // ページが減ったら、うしろを捨てる
        this.page = Math.min(this.page, sizes.length - 1);
        this.mtime = mtime;
        this.error = null;
        if (this.toTop) { this.toTop = false; this.scroll.scroll_to_item(0, "top"); }
        cx.notify();
        await exec("/bin/mkdir", ["-p", out]);
        // 今見ているページの辺りから描く（描き直しのとき、見ている所が先に新しくなる）
        const n = sizes.length;
        const start = Math.floor(Math.min(this.current(), n - 1) / CHUNK) * CHUNK;
        const order = [];
        for (let i = 0; i < n; i += CHUNK) order.push((start + i) % (Math.ceil(n / CHUNK) * CHUNK));
        for (const from of order) {
          if (from >= n) continue;
          const to = Math.min(n, from + CHUNK); // [from, to)
          // 細かさはページごとに決め、同じ細かさのページをまとめて描く（大きなページと同じ組のページまで粗くしない）
          const dpiOf = {};
          const groups = new Map(); // dpi -> ページ番号（1 から）の並び
          for (let i = from; i < to; i++) {
            const d = Math.max(1, Math.min(DPI, Math.floor((MAX_SIDE * 72) / Math.max(sizes[i].w, sizes[i].h))));
            dpiOf[i] = d;
            groups.set(d, [...(groups.get(d) ?? []), i + 1]);
          }
          for (const [d, pages] of groups) {
            const r = await exec(MUTOOL, ["draw", "-q", "-r", String(d), "-o", `${out}/p-%d.png`, file, pages.join(",")], { timeout: 120000 });
            if (stale()) { exec("/bin/rm", ["-rf", out]); return; }
            if (r.code !== 0) throw new Error(pdfError(r.stderr ?? "", "PDF を描けませんでした"));
          }
          // 描いた PNG の大きさで、ページの縦横比を直す
          const names = [];
          for (let i = from; i < to; i++) names.push(`${out}/p-${i + 1}.png`);
          const size = await exec("/usr/bin/sips", ["-g", "pixelWidth", "-g", "pixelHeight", ...names]);
          const pxOf = {}; // PNG のパス -> 長い辺（px）
          // sips を待つ間に別の PDF に替わったら、前の PDF の大きさを this.sizes に書かない
          if (stale()) { exec("/bin/rm", ["-rf", out]); return; }
          for (const block of size.stdout.split(/\n(?=\/)/)) {
            const p = block.match(/^(\S.*)\n/)?.[1];
            const i = Number(p?.match(/\/p-(\d+)\.png$/)?.[1]) - 1;
            const w = Number(block.match(/pixelWidth: (\d+)/)?.[1]), h = Number(block.match(/pixelHeight: (\d+)/)?.[1]);
            if (i >= from && i < to && w && h) {
              this.sizes[i] = { w: (w * 72) / dpiOf[i], h: (h * 72) / dpiOf[i] };
              pxOf[`${out}/p-${i + 1}.png`] = Math.max(w, h);
            }
          }
          // 16MiB を超えた PNG（写真やスキャンの多いページ）は、JPEG にして出す
          const st = await exec("/usr/bin/stat", ["-f", "%z %N", ...names]);
          const heavy = new Set(st.stdout.split("\n").filter((l) => Number(l.split(" ")[0]) > MAX_BYTES).map((l) => l.slice(l.indexOf(" ") + 1)));
          // JPEG にしても収まらないページ（雑音のような画像）は、縦横を 3/4 ずつ縮めて収める
          for (const png of heavy) {
            const jpg = png.replace(/\.png$/, ".jpg");
            let side = pxOf[png] ?? 0;
            for (let k = 0; ; k++, side = Math.floor((side * 3) / 4)) {
              const j = await exec("/usr/bin/sips", [...(k && side ? ["-Z", String(side)] : []), "-s", "format", "jpeg", "-s", "formatOptions", "90", png, "--out", jpg], { timeout: 60000 });
              if (j.code !== 0) throw new Error(j.stderr.trim() || "ページを JPEG にできませんでした");
              const b = Number((await exec("/usr/bin/stat", ["-f", "%z %N", jpg])).stdout.split(" ")[0]);
              if (b <= MAX_BYTES) break;
              if (k >= 6 || side < 64) throw new Error("ページを表示できる大きさ（16MB）まで小さくできませんでした");
            }
          }
          if (stale()) { exec("/bin/rm", ["-rf", out]); return; }
          for (let i = from; i < to; i++) this.pngs[i] = `${rel}/p-${i + 1}.${heavy.has(`${out}/p-${i + 1}.png`) ? "jpg" : "png"}`;
          this.done += to - from;
          cx.notify();
        }
        this.dropOld(rel);
        this.dir = rel;
      } catch (e) {
        // ページを差し替えたあとで失敗したら、out は消さずに残す（消すと、出しているページが消える）
        if (!stale() && this.pngs.some((p) => p?.startsWith(`${rel}/`))) this.leftovers.push(rel);
        else exec("/bin/rm", ["-rf", out]);
        if (!stale()) this.error = String(e.message ?? e);
      } finally {
        if (this.building === rel) this.building = null;
        this.rendering = false;
        if (this.closed) return;
        cx.notify();
        if (this.file && (this.again || file !== this.file)) this.build(cx);
      }
    });
  }

  // ファイルのあるフォルダを見張り、PDF が書き換わったら描き直す。
  // LaTeX などは書き終わるまでに何度か書くので、mtime が落ち着くのを少し待つ
  follow(cx) {
    this.watch?.cancel();
    const file = this.file;
    cx.spawn(async (cx) => {
      while (this.file === file) {
        let changed;
        try {
          this.watch = watchFolder(dirname(file));
          changed = await this.watch;
        } catch {
          await cx.sleep(2000);
          changed = [file];
        }
        if (this.file !== file || !changed.length) return;
        if (!changed.some((p) => p === file || p === dirname(file))) continue;
        let mtime = null;
        for (;;) {
          await cx.sleep(300);
          const st = await exec("/usr/bin/stat", ["-f", "%Fm", file]).catch(() => null);
          const now = st?.code === 0 ? st.stdout.trim() : null;
          if (now === mtime) break;
          mtime = now;
        }
        if (this.file !== file) return;
        if (mtime && mtime !== this.mtime) this.build(cx);
      }
    });
  }

  // ダイアログで開いたか（窓いっぱいを受け取り、カードを自分で描く）
  get overlay() { return Boolean(props()?.overlay); }
  get pad() { return this.overlay ? 0 : PAD; }

  // ページを置ける広さ [幅, 高さ]。タブではペインから見出しを引き、ダイアログでは窓からあきと見出しも引く
  room() {
    const edge = this.overlay ? MARGIN : 0;
    return [Math.max(120, this.width - edge * 2), Math.max(60, this.height - edge * 2 - HEADER_H)];
  }

  // Scroll のとき: ページの幅（px）。1 = 欄の幅に合わせる（広い窓では 1100px まで）。
  // ダイアログでは、最初のページ全体が窓の高さに収まる幅を 1 にする（カードをページの形にする）
  scrollWidth(i) {
    const [aw, ah] = this.room();
    const s0 = this.sizes[0] ?? { w: 595, h: 842 };
    const limit = this.overlay ? Math.min(aw, (ah * s0.w) / s0.h) : aw - PAD * 2;
    const base = Math.max(120, Math.min(1100, limit)) * this.zoom;
    // 幅の違うページ（横向きのページなど）は、最初のページとの比で広げる
    return Math.round(base * ((this.sizes[i]?.w ?? s0.w) / s0.w));
  }

  pageHeight(i) {
    const s = this.sizes[i] ?? { w: 595, h: 842 };
    return Math.round((this.scrollWidth(i) * s.h) / s.w);
  }

  // Scroll のとき、今いちばん上に出ているページ（0 から）
  current() {
    if (this.mode === "pages" || !this.sizes.length) return this.page;
    const y = this.scroll.offset().y + 1;
    let acc = this.pad;
    for (let i = 0; i < this.sizes.length; i++) {
      acc += this.pageHeight(i) + GAP;
      if (acc > y + 40) return i;
    }
    return this.sizes.length - 1;
  }

  go(i) {
    if (!this.sizes.length) return;
    this.page = Math.max(0, Math.min(this.sizes.length - 1, i));
    if (this.mode === "scroll") this.scroll.scroll_to_item(this.page, "top");
  }

  setMode(mode) {
    if (mode === this.mode) return;
    const page = this.current();
    this.mode = mode;
    this.page = page;
    if (mode === "scroll") this.scroll.scroll_to_item(page, "top");
  }

  zoomBy(f) {
    this.zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, this.zoom * f));
  }

  // ダイアログのカードの大きさ [幅, 高さ]。中身（w×h。見出しを除く）にぴったり合わせ、窓からはみ出す分はスクロールにする
  card(w, h) {
    const [aw, ah] = this.room();
    return [Math.min(Math.max(w, CARD_MIN_W), aw), HEADER_H + Math.min(Math.max(h, CARD_MIN_H - HEADER_H), ah)];
  }

  // Scroll のときの、各ページの行の高さ（最初と最後の行に、上下の余白を足す）
  rowHeights() {
    const n = this.sizes.length, pad = this.pad;
    return this.sizes.map((_, i) => this.pageHeight(i) + (i === n - 1 ? pad : GAP) + (i === 0 ? pad : 0));
  }

  // Pages のときの、今のページの大きさ [幅, 高さ]。ページ全体が欄に収まる大きさを 1 にする
  pageSize() {
    const [aw, ah] = this.room();
    const pad = this.pad, s = this.sizes[this.page];
    const fit = Math.min((aw - pad * 2) / s.w, (ah - pad * 2 - NAV_H) / s.h);
    const w = Math.max(40, Math.round(s.w * fit * this.zoom));
    return [w, Math.round((w * s.h) / s.w)];
  }

  pageBox(i, w, h, t) {
    const png = this.pngs[i];
    return div().w(w).h(h).flex_none().bg("#ffffff").shadow_md()
      .child(png ? image(png).w(w).h(h) : div().size_full().flex().items_center().justify_center().text_size(12).text_color("#888888").child(`${i + 1}`));
  }

  render(cx) {
    const t = theme();
    const mono = settings().font_family ?? settings().font ?? "JetBrains Mono";
    const button = (id, label, onClick, active = false) => div().id(id).h(24).px(8).flex().flex_none().items_center().rounded(5).text_size(12)
      .cursor_pointer().bg(active ? t.selected : t.chrome).text_color(active ? t.foreground : t.muted)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click((_e, cx) => { onClick(cx); cx.notify(); }).child(label);
    const n = this.sizes.length;
    const status = !n ? "" : this.rendering ? `rendering ${this.done}/${n}` : `${n} pages`;
    const pad = this.pad;
    const errorH = this.error && n ? ERROR_H : 0;
    // 中身の大きさ（見出しを除く）。ダイアログでは、カードをこれに合わせる
    let inner = [0, 0];
    if (n && this.mode === "scroll") inner = [Math.max(...this.sizes.map((_, i) => this.scrollWidth(i))) + pad * 2, this.rowHeights().reduce((a, b) => a + b, 0)];
    else if (n) { const [w, h] = this.pageSize(); inner = [w + pad * 2, h + pad * 2 + NAV_H]; }
    const [cardW, cardH] = this.card(inner[0], inner[1] + errorH);
    // ページの欄の大きさ。タブではペインいっぱい、ダイアログではカードから見出しと知らせを引いたもの
    const [areaW, viewH] = this.overlay ? [cardW, cardH - HEADER_H - errorH] : [this.width, Math.max(60, this.height - HEADER_H)];

    const header = h_flex().h(HEADER_H).flex_none().px(12).gap(8).items_center().border_b(1).border_color(t.border).bg(t.chrome)
      .child(div().flex_shrink_1().min_w(0).max_w(320).truncate().text_size(12.5).font_semibold().text_color(t.foreground).child(this.file ? basename(this.file) : "PDF View"))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.dim).child(this.file ? dirname(this.file) : ""))
      .when(n > 0, (el) => el
        .child(div().flex_none().text_size(11.5).text_color(t.dim).child(status))
        .child(button("mode-scroll", "Scroll", () => this.setMode("scroll"), this.mode === "scroll"))
        .child(button("mode-pages", "Pages", () => this.setMode("pages"), this.mode === "pages"))
        .child(button("zoom-out", "−", () => this.zoomBy(1 / 1.25)))
        .child(div().flex_none().w(44).text_size(11.5).text_color(t.muted).flex().justify_center().child(`${Math.round(this.zoom * 100)}%`))
        .child(button("zoom-in", "+", () => this.zoomBy(1.25)))
        .child(button("fit", "Fit", () => { this.zoom = 1; }, this.zoom === 1)))
      .when(Boolean(this.file), (el) => el.child(button("preview", "Preview", () => exec("/usr/bin/open", [this.file]))))
      .child(button("open", "Open…", (cx) => this.open(cx)))
      .when(Boolean(props()?.overlay), (el) => el.child(button("close", "×", () => closeOverlay(props().overlay))));

    let body;
    if (!this.file) {
      body = v_flex().flex_1().items_center().justify_center().gap(10).text_color(t.muted).text_size(13)
        .child("PDF のファイルを選んでください")
        .child(button("open-center", "Open…", (cx) => this.open(cx)));
    } else if (this.error && !n) {
      body = div().p(14).font_family(mono).text_size(12).text_color(t.ansi1).child(this.error);
    } else if (!n) {
      body = v_flex().flex_1().items_center().justify_center().text_color(t.muted).text_size(13).child("読み込み中…");
    } else if (this.mode === "scroll") {
      // 見えているページだけを画面に出す仮想リスト（PNG は build() が全ページ作る）。拡大して欄より広くなったら、リストごと横にスクロールする
      const heights = this.rowHeights();
      const contentW = Math.max(areaW, inner[0]);
      const list = v_virtual_list("pages", n, heights, (i) => `p${i}`, (range) => {
        const rows = [];
        for (let i = range.start; i < range.end; i++) {
          rows.push(div().w(contentW).h(heights[i]).flex().justify_center().pt(i === 0 ? pad : 0)
            .child(this.pageBox(i, this.scrollWidth(i), this.pageHeight(i), t)));
        }
        return rows;
      }).track_scroll(this.scroll).w(contentW).h(viewH);
      body = div().relative().flex_1().min_h(0)
        .child(div().id("hscroll").size_full().overflow_x_scroll().child(list))
        .child(Scrollbar.vertical("pages").absolute().inset_0());
    } else {
      // 1 ページずつ: ページ全体が欄に収まる大きさを 1 にする
      const [w, h] = this.pageSize();
      body = v_flex().flex_1().min_h(0)
        .child(div().id("page").flex_1().min_h(0).overflow_scroll()
          .child(div().w(Math.max(w + pad * 2, areaW)).h(Math.max(h + pad * 2, viewH - NAV_H)).flex().items_center().justify_center()
            .child(this.pageBox(this.page, w, h, t))))
        .child(h_flex().h(NAV_H).flex_none().gap(10).items_center().justify_center().border_t(1).border_color(t.border)
          .child(button("prev", "←", () => this.go(this.page - 1)))
          .child(div().text_size(12).text_color(t.muted).child(`${this.page + 1} / ${n}`))
          .child(button("next", "→", () => this.go(this.page + 1))));
    }

    const content = (el) => el.child(header)
      // 描き直しに失敗したときは、前のページを出したまま、上に知らせる
      .when(Boolean(errorH), (el) => el.child(div().h(ERROR_H).flex_none().px(12).flex().items_center().truncate().text_size(11.5).text_color(t.ansi1).bg(t.raised).child(this.error)))
      .child(body);
    // ダイアログでは、窓いっぱいの面の真ん中に、ページに合わせたカードを置く。カードの外を押したら閉じる。
    // frame: "none" のダイアログは後ろを暗くしないので、半透明の黒を自分で敷く
    const root = this.overlay
      ? div().id("root").size_full().flex().items_center().justify_center().bg("#00000080")
        .on_mouse_down("left", () => closeOverlay(props().overlay))
        .child(content(v_flex().id("card").w(cardW).h(cardH).flex_none().bg(t.background).rounded(10).overflow_hidden()
          .border(1).border_color(t.border).shadow_xl()
          .on_mouse_down("left", (_e, cx) => { this.handle.focus(); cx.stop_propagation(); })))
      : content(v_flex().id("root").size_full().bg(t.background).on_mouse_down("left", () => this.handle.focus()));
    return root.track_focus(this.handle)
      .on_size_change((size, cx) => {
        const z = settings().zoom || 1;
        const w = size.width / z, h = size.height / z;
        if (Math.abs(w - this.width) > 2 || Math.abs(h - this.height) > 2) { this.width = w; this.height = h; cx.notify(); }
      })
      .on_key_down((e, cx) => {
        if (e.modifiers.platform || e.modifiers.control || e.modifiers.alt || !n) return;
        const ch = e.key_char;
        const pages = this.mode === "pages";
        let handled = true;
        if (e.key === "right" || e.key === "space" || e.key === "pagedown" || (pages && e.key === "down")) this.go(this.current() + 1);
        else if (e.key === "left" || e.key === "pageup" || (pages && e.key === "up")) this.go(this.current() - 1);
        else if (e.key === "home") this.go(0);
        else if (e.key === "end") this.go(n - 1);
        else if (ch === "+" || ch === "=") this.zoomBy(1.25);
        else if (ch === "-") this.zoomBy(1 / 1.25);
        else if (ch === "0") this.zoom = 1;
        else handled = false;
        if (handled) { cx.stop_propagation(); cx.notify(); }
      });
  }
}
