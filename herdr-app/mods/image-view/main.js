// Image View: 画像を 1 枚ずつ見る。ペインに収めて出し、拡大・縮小と、同じフォルダの前後の画像へのめくりができる。
// 開き方: コマンドパレットの「Image View」（ファイルを選ぶ）、ターミナルの画像のパスを Cmd+クリックして出る open-choice の 1 番（View in Herdr）、
// またはターミナルで `imgview <ファイル>`（props.file）。ファイルを書き換えると、表示も更新する。
//
// キー（このペインにフォーカスがあるとき）
//   ← → / h l       同じフォルダの前・次の画像
//   + - / = -       拡大・縮小      0  ペインに収める      1  等倍（100%）
//   Cmd を押しながらホイール          拡大・縮小
import { View, div, image } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { props, readTextFile, watchFolder, pickFiles, exec, home, appHome, theme, settings, closeOverlay, nextCommand, checking } from "herdr";

// image() は ~/.config/herdr-app からの相対パスで読むので、画像はその下に写して出す（mods/ の外なので、mod の読み直しは起きない）
const CACHE_REL = "cache/image-view";
// そのまま描ける形式。ほか（HEIC・TIFF・AVIF・BMP・ICO）は sips で PNG にしてから描く
const NATIVE = /\.(png|jpe?g|gif|webp|svg)$/i;
// 開ける画像の拡張子。open-choice の VIEWERS にも同じ一覧がある（mod どうしは import できない）。変えるときは両方直す（tests/open-choice.test.mjs が比べる）
const IMAGE_EXT = /\.(png|jpe?g|gif|webp|svg|bmp|tiff?|heic|heif|avif|ico)$/i;
// image() は 16MiB を超えるファイルを描かない（真っ白になる。2400x2400 で 17.3MB の PNG は描けず、2300x2300 で 15.9MB は描けた）。
// これより大きい画像は、表示用に小さくしたものを出す。倍率や見出しの大きさは、元の画像の大きさで数える
const MAX_BYTES = 16 * 1024 * 1024 - 64 * 1024;
const HEADER_H = 34;
const PAD = 16; // 画像のまわりの余白（px）。タブで開いたときだけ
// ダイアログ（open-choice の 1 番）では窓いっぱいを枠なしで受け取り、画像に合わせた大きさのカードを真ん中に描く。
// カードと窓の端のあき、見出しのボタンが収まるカードの最小の幅
const MARGIN = 40, CARD_MIN_W = 560, CARD_MIN_H = 240;
const ZOOM_MIN = 0.05, ZOOM_MAX = 16;
// 開いている間、写したファイルを 1 時間ごとに touch する。開くたびに 1 日より古いキャッシュを消すので、
// 1 日以上開いたままのペインのファイルが消されないようにする
const KEEP_ALIVE = 60 * 60 * 1000;

const dirname = (p) => p.slice(0, p.lastIndexOf("/")) || "/";
const basename = (p) => p.slice(p.lastIndexOf("/") + 1);
const human = (n) => (n >= 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`);
// SVG の大きさ。<svg> の width・height（数字か px のとき）を使い、なければ viewBox から出す。わからなければ [0, 0]
const svgSize = (text) => {
  const tag = text.match(/<svg\b[^>]*>/i)?.[0] ?? "";
  const num = (name) => Number(tag.match(new RegExp(`\\s${name}\\s*=\\s*["']\\s*([\\d.]+)(?:px)?\\s*["']`, "i"))?.[1]) || 0;
  let w = num("width"), h = num("height");
  const vb = tag.match(/viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/i);
  if ((!w || !h) && vb) {
    const vw = Number(vb[1]), vh = Number(vb[2]);
    if (w && vw) h = (w * vh) / vw;
    else if (h && vh) w = (h * vw) / vh;
    else { w = vw; h = vh; }
  }
  return [Math.round(w), Math.round(h)];
};

export default class ImageView extends View {
  init(_props, cx) {
    this.file = null;
    this.img = null; // { path（~/.config/herdr-app からの相対）, w, h, bytes, mtime }
    this.error = null;
    this.loading = false;
    this.siblings = []; // 同じフォルダの画像（絶対パス、名前順）
    this.zoom = null; // null はペインに収める。数字は倍率（1 = 等倍）
    this.width = 800;
    this.height = 600;
    this.handle = cx.focus_handle();
    this.watch = null;
    this.seq = 0; // 読み込みの番号。古い読み込みの結果を捨てるため
    this.making = new Set(); // 作っている途中のファイル（絶対パス）。閉じたら、これも消す
    // mod の読み直しや落ちたときは close() が呼ばれず、写した画像が残る。開くたびに 1 日より古いものを消す
    if (!checking()) exec("/usr/bin/find", [`${appHome()}/${CACHE_REL}`, "-mindepth", "1", "-maxdepth", "1", "-mtime", "+0", "-exec", "/bin/rm", "-rf", "{}", "+"]).catch(() => {});
    const file = props()?.file;
    if (file) this.switchTo(file, cx);
    cx.spawn(async (cx) => {
      for (;;) {
        await cx.sleep(KEEP_ALIVE);
        if (this.img) exec("/usr/bin/touch", [`${appHome()}/${this.img.path}`]).catch(() => {});
      }
    });
    // 外からの操作（`herdr-app do image-view.<命令>`）: next / prev / fit / actual / zoom-in / zoom-out / focus
    cx.spawn(async (cx) => {
      for (;;) {
        const c = await nextCommand();
        this.command(c, cx);
        cx.notify();
      }
    });
  }

  command(c, cx) {
    if (c === "focus") this.handle.focus();
    else if (c === "next") this.step(1, cx);
    else if (c === "prev") this.step(-1, cx);
    else if (c === "fit") this.zoom = null;
    else if (c === "actual") this.zoom = 1;
    else if (c === "zoom-in") this.zoomBy(1.25);
    else if (c === "zoom-out") this.zoomBy(1 / 1.25);
  }

  async close() {
    this.watch?.cancel();
    const files = [...(this.img ? [`${appHome()}/${this.img.path}`] : []), ...this.making];
    if (!files.length) return;
    await exec("/bin/rm", ["-f", ...files]);
    // アプリは閉じたあとタスクを取り消すが、走り出した cp・sips は止めない。閉じたあとに書き終わるファイルは、
    // sips の時間切れ（60 秒）を過ぎてから消す
    if (this.making.size) exec("/bin/sh", ["-c", 'sleep 65; rm -f "$@"', "sh", ...this.making]).catch(() => {});
  }

  // 作っている途中のファイルとして覚える（閉じたときに消す）。できあがって出したか、消したら forget する
  make(file) { this.making.add(file); return file; }
  forget(file) { this.making.delete(file); }

  open(cx) {
    cx.spawn(async (cx) => {
      const picked = await pickFiles({ prompt: "画像を選ぶ", multiple: false });
      if (picked?.length) this.switchTo(picked[0], cx);
    });
  }

  // 別の画像に替える。シンボリックリンクはたどった本物のパスで開く（macOS は本物のパスで変更を知らせてくる）
  switchTo(file, cx) {
    const seq = ++this.seq;
    this.file = file;
    this.error = null;
    this.zoom = null;
    cx.spawn(async (cx) => {
      const real = (await exec("/bin/realpath", [file]).catch(() => null))?.stdout?.trim();
      if (seq !== this.seq) return;
      if (real) this.file = real;
      const dirChanged = !this.siblings.length || dirname(this.siblings[0]) !== dirname(this.file);
      this.load(cx);
      if (dirChanged || !this.siblings.includes(this.file)) this.listSiblings(cx);
      if (dirChanged) this.follow(cx);
    });
    cx.notify();
  }

  // 今のファイルを写して大きさを調べる。読めないときは、前の画像を残さずにエラーを出す
  load(cx) {
    const seq = this.seq, file = this.file;
    this.loading = true;
    cx.spawn(async (cx) => {
      const dir = `${appHome()}/${CACHE_REL}`;
      const native = NATIVE.test(file);
      const ext = native ? file.slice(file.lastIndexOf(".") + 1).toLowerCase() : "png";
      const rel = `${CACHE_REL}/${Date.now()}-${seq}.${ext}`;
      const dest = `${appHome()}/${rel}`;
      try {
        await exec("/bin/mkdir", ["-p", dir]);
        const st = await exec("/usr/bin/stat", ["-f", "%z %Fm", file]);
        if (st.code !== 0) throw new Error("ファイルがありません");
        const [bytes, mtime] = st.stdout.trim().split(" ");
        this.make(dest);
        const r = native
          ? await exec("/bin/cp", [file, dest])
          : await exec("/usr/bin/sips", ["-s", "format", "png", file, "--out", dest], { timeout: 60000 });
        if (r.code !== 0) throw new Error(r.stderr.trim() || "画像を読めませんでした");
        let w = 0, h = 0;
        if (ext === "svg") [w, h] = svgSize((await readTextFile(dest).catch(() => null)) ?? "");
        else {
          const size = await exec("/usr/bin/sips", ["-g", "pixelWidth", "-g", "pixelHeight", dest]);
          w = Number(size.stdout.match(/pixelWidth: (\d+)/)?.[1]) || 0;
          h = Number(size.stdout.match(/pixelHeight: (\d+)/)?.[1]) || 0;
        }
        let path = rel, scaled = false;
        const destBytes = native ? Number(bytes) : Number((await exec("/usr/bin/stat", ["-f", "%z", dest])).stdout.trim());
        if (ext !== "svg" && destBytes > MAX_BYTES) {
          path = await this.shrink(dest, Math.max(w, h), destBytes, seq);
          exec("/bin/rm", ["-f", dest]);
          this.forget(dest);
          scaled = true;
        }
        this.forget(dest);
        this.forget(`${appHome()}/${path}`);
        if (seq !== this.seq || file !== this.file) { exec("/bin/rm", ["-f", `${appHome()}/${path}`]); return; }
        const old = this.img;
        this.img = { path, w: w || 800, h: h || 600, bytes: Number(bytes), mtime, known: Boolean(w && h), scaled };
        this.error = null;
        if (old) exec("/bin/rm", ["-f", `${appHome()}/${old.path}`]);
      } catch (e) {
        // 写したファイル（縮める前の大きなもの）を残さない
        if (this.making.has(dest)) { exec("/bin/rm", ["-f", dest]); this.forget(dest); }
        if (seq !== this.seq) return;
        if (this.img) exec("/bin/rm", ["-f", `${appHome()}/${this.img.path}`]);
        this.img = null;
        this.error = String(e.message ?? e);
      } finally {
        if (seq === this.seq) { this.loading = false; cx.notify(); }
      }
    });
  }

  // 16MiB を超える画像（bytes）を、表示用に小さくする。透過がなければ同じ縦横の JPEG（品質 90）にし、透過があれば PNG のまま縦横を縮める。
  // それでも大きければ、縦横を 3/4 ずつ縮めて、収まるまで繰り返す。返すのは ~/.config/herdr-app からの相対パス
  async shrink(src, side, bytes, seq) {
    const alpha = /hasAlpha: yes/.test((await exec("/usr/bin/sips", ["-g", "hasAlpha", src])).stdout);
    // PNG のままだと、同じ縦横ではファイルの大きさがほとんど変わらない。ファイルの大きさは面積に比例するとみて、
    // 収まりそうな縦横（3/4 より大きくはしない）から始める
    if (alpha && side) side = Math.floor(side * Math.min(0.75, Math.sqrt(MAX_BYTES / bytes) * 0.95));
    // 縦横がわからない（side が 0）ときは、1 回目は -Z を付けずに形式だけを変え、できたものの縦横から縮め始める
    for (let k = 0; k < 8 && (k === 0 || side >= 16); k++, side = Math.floor((side * 3) / 4)) {
      const rel = `${CACHE_REL}/${Date.now()}-${seq}-s${k}.${alpha ? "png" : "jpg"}`;
      const out = this.make(`${appHome()}/${rel}`);
      const format = alpha ? ["-s", "format", "png"] : ["-s", "format", "jpeg", "-s", "formatOptions", "90"];
      const r = await exec("/usr/bin/sips", [...(side ? ["-Z", String(side)] : []), ...format, src, "--out", out], { timeout: 60000 });
      if (r.code !== 0) {
        exec("/bin/rm", ["-f", out]);
        this.forget(out);
        throw new Error(r.stderr.trim() || "画像を縮められませんでした");
      }
      const size = Number((await exec("/usr/bin/stat", ["-f", "%z", out])).stdout.trim());
      if (size <= MAX_BYTES) return rel;
      if (!side) {
        const got = await exec("/usr/bin/sips", ["-g", "pixelWidth", "-g", "pixelHeight", out]);
        side = Math.max(Number(got.stdout.match(/pixelWidth: (\d+)/)?.[1]) || 0, Number(got.stdout.match(/pixelHeight: (\d+)/)?.[1]) || 0);
      }
      exec("/bin/rm", ["-f", out]);
      this.forget(out);
    }
    throw new Error("画像を表示できる大きさ（16MB）まで小さくできませんでした");
  }

  // 同じフォルダの画像を名前順（数字は数として）に並べる
  listSiblings(cx) {
    const dir = dirname(this.file);
    cx.spawn(async (cx) => {
      const r = await exec("/bin/ls", ["-1", dir]).catch(() => null);
      if (!r || dirname(this.file) !== dir) return;
      // 今の画像は、隠しファイルや一覧の形でない拡張子（Open… では何でも選べる）でも入れる。入れないと、めくりの位置が -1 になる
      const current = basename(this.file);
      this.siblings = r.stdout.split("\n").filter((n) => n === current || (n && !n.startsWith(".") && IMAGE_EXT.test(n)))
        .sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" })).map((n) => `${dir}/${n}`);
      cx.notify();
    });
  }

  // フォルダを見張る。今の画像が書き換わったら読み直し、画像が増えたり消えたりしたら、めくる順を作り直す
  follow(cx) {
    this.watch?.cancel();
    const dir = dirname(this.file);
    cx.spawn(async (cx) => {
      while (this.file && dirname(this.file) === dir) {
        let changed;
        try {
          this.watch = watchFolder(dir);
          changed = await this.watch;
        } catch {
          await cx.sleep(2000);
          continue;
        }
        if (!changed.length || !this.file || dirname(this.file) !== dir) return; // cancel された・別のフォルダに移った
        await cx.sleep(150);
        if (changed.some((p) => p === this.file)) {
          const st = await exec("/usr/bin/stat", ["-f", "%Fm", this.file]).catch(() => null);
          const mtime = st?.code === 0 ? st.stdout.trim() : null;
          if (mtime && mtime !== this.img?.mtime) this.load(cx);
        }
        if (changed.some((p) => p === dir || IMAGE_EXT.test(p))) this.listSiblings(cx);
      }
    });
  }

  step(delta, cx) {
    const n = this.siblings.length;
    if (!n) return;
    const i = this.siblings.indexOf(this.file);
    const next = this.siblings[i < 0 ? 0 : (i + delta + n) % n];
    if (next !== this.file) this.switchTo(next, cx);
  }

  // ダイアログで開いたか（窓いっぱいを受け取り、カードを自分で描く）
  get overlay() { return Boolean(props()?.overlay); }

  // 画像を置ける広さ [幅, 高さ]。タブではペインから余白を引き、ダイアログでは窓からあきと見出しを引く
  room() {
    const [edge, pad] = this.overlay ? [MARGIN, 0] : [0, PAD];
    return [Math.max(40, this.width - edge * 2 - pad * 2), Math.max(40, this.height - edge * 2 - HEADER_H - pad * 2)];
  }

  // ペインに収める倍率（等倍より大きくはしない）
  fitZoom() {
    if (!this.img) return 1;
    const [aw, ah] = this.room();
    return Math.min(1, aw / this.img.w, ah / this.img.h);
  }

  // ダイアログのカードの大きさ [幅, 高さ]。画像（w×h）と見出しにぴったり合わせ、窓からはみ出す分はスクロールにする
  card(w, h) {
    const [aw, ah] = this.room();
    return [Math.min(Math.max(w, CARD_MIN_W), aw), HEADER_H + Math.min(Math.max(h, CARD_MIN_H - HEADER_H), ah)];
  }

  zoomBy(f) {
    const z = (this.zoom ?? this.fitZoom()) * f;
    this.zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z));
  }

  render(cx) {
    const t = theme();
    const mono = settings().font_family ?? settings().font ?? "JetBrains Mono";
    const button = (id, label, onClick, active = false) => div().id(id).h(24).px(8).flex().flex_none().items_center().rounded(5).text_size(12)
      .cursor_pointer().bg(active ? t.selected : t.chrome).text_color(active ? t.foreground : t.muted)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click((_e, cx) => { onClick(cx); cx.notify(); }).child(label);
    const zoom = this.zoom ?? this.fitZoom();
    const index = this.siblings.indexOf(this.file);
    const info = this.img ? `${this.img.known ? `${this.img.w}×${this.img.h}` : "size ?"} · ${human(this.img.bytes)}${this.img.scaled ? " · 16MB を超えるので小さくして表示" : ""}` : "";

    const header = h_flex().h(HEADER_H).flex_none().px(12).gap(8).items_center().border_b(1).border_color(t.border).bg(t.chrome)
      .child(div().flex_shrink_1().min_w(0).max_w(320).truncate().text_size(12.5).font_semibold().text_color(t.foreground).child(this.file ? basename(this.file) : "Image View"))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.dim).child(info))
      .when(this.siblings.length > 1, (el) => el
        .child(button("prev", "←", (cx) => this.step(-1, cx)))
        .child(div().flex_none().text_size(11.5).text_color(t.dim).child(`${index + 1} / ${this.siblings.length}`))
        .child(button("next", "→", (cx) => this.step(1, cx))))
      .when(Boolean(this.img), (el) => el
        .child(button("zoom-out", "−", () => this.zoomBy(1 / 1.25)))
        .child(div().flex_none().w(44).text_size(11.5).text_color(t.muted).flex().justify_center().child(`${Math.round(zoom * 100)}%`))
        .child(button("zoom-in", "+", () => this.zoomBy(1.25)))
        .child(button("fit", "Fit", () => { this.zoom = null; }, this.zoom === null))
        .child(button("actual", "1:1", () => { this.zoom = 1; }, this.zoom === 1)))
      .when(Boolean(this.file), (el) => el.child(button("reveal", "Finder", () => exec("/usr/bin/open", ["-R", this.file]))))
      .child(button("open", "Open…", (cx) => this.open(cx)))
      // ダイアログで開いたとき（open-choice の 1 番）は、閉じるボタンも出す（Esc でも閉じる）
      .when(Boolean(props()?.overlay), (el) => el.child(button("close", "×", () => closeOverlay(props().overlay))));

    // 画像の欄の大きさ。タブではペインいっぱい、ダイアログではカード（画像に合わせる）から見出しを引いたもの
    const shown = this.img && !this.error ? [Math.max(1, Math.round(this.img.w * zoom)), Math.max(1, Math.round(this.img.h * zoom))] : [0, 0];
    const [cardW, cardH] = this.card(...shown);
    const [areaW, areaH] = this.overlay ? [cardW, cardH - HEADER_H] : [this.width, Math.max(40, this.height - HEADER_H)];
    const pad = this.overlay ? 0 : PAD;

    let body;
    if (!this.file) {
      body = v_flex().flex_1().items_center().justify_center().gap(10).text_color(t.muted).text_size(13)
        .child("画像のファイルを選んでください")
        .child(button("open-center", "Open…", (cx) => this.open(cx)));
    } else if (this.error) {
      body = div().p(14).font_family(mono).text_size(12).text_color(t.ansi1).child(`${this.error}\n${this.file}`);
    } else if (!this.img) {
      body = v_flex().flex_1().items_center().justify_center().text_color(t.muted).text_size(13).child("読み込み中…");
    } else {
      const [w, h] = shown;
      // 画像が欄より小さいときは真ん中に置き、大きいときは縦横にスクロールする。
      // 中の箱を「画像と余白」か「欄」の大きいほうにして、その中で真ん中に置く（flex の真ん中寄せだけだと、はみ出した左上が切れる）
      body = div().id("scroll").flex_1().min_h(0).overflow_scroll()
        .child(div().w(Math.max(w + pad * 2, areaW)).h(Math.max(h + pad * 2, areaH)).flex().items_center().justify_center()
          // 透過した画像が背景に溶けないよう、画像の後ろに少し明るい面を敷く
          .child(div().w(w).h(h).flex_none().bg(t.raised).child(image(this.img.path).w(w).h(h))));
    }

    // ダイアログでは、窓いっぱいの透明な面の真ん中に、画像に合わせたカードを置く。カードの外を押したら閉じる
    const root = this.overlay
      // frame: "none" のダイアログは後ろを暗くしないので、半透明の黒を自分で敷く
      ? div().id("root").size_full().flex().items_center().justify_center().bg("#00000080")
        .on_mouse_down("left", () => closeOverlay(props().overlay))
        .child(v_flex().id("card").w(cardW).h(cardH).flex_none().bg(t.background).rounded(10).overflow_hidden()
          .border(1).border_color(t.border).shadow_xl()
          .on_mouse_down("left", (_e, cx) => { this.handle.focus(); cx.stop_propagation(); })
          .child(header).child(body))
      : v_flex().id("root").size_full().bg(t.background)
        .on_mouse_down("left", () => this.handle.focus())
        .child(header).child(body);
    return root.track_focus(this.handle)
      .on_size_change((size, cx) => {
        const z = settings().zoom || 1;
        const w = size.width / z, h = size.height / z;
        if (Math.abs(w - this.width) > 2 || Math.abs(h - this.height) > 2) { this.width = w; this.height = h; cx.notify(); }
      })
      .on_scroll_wheel((e, cx) => {
        if (!e.modifiers.platform || !this.img || !e.delta.y) return;
        this.zoomBy(e.delta.y > 0 ? 1.1 : 1 / 1.1);
        cx.stop_propagation();
        cx.notify();
      })
      .on_key_down((e, cx) => {
        if (e.modifiers.platform || e.modifiers.control || e.modifiers.alt) return;
        const ch = e.key_char;
        let handled = true;
        if (e.key === "right" || e.key === "l") this.step(1, cx);
        else if (e.key === "left" || e.key === "h") this.step(-1, cx);
        else if (ch === "+" || ch === "=") this.zoomBy(1.25);
        else if (ch === "-") this.zoomBy(1 / 1.25);
        else if (ch === "0") this.zoom = null;
        else if (ch === "1") this.zoom = 1;
        else handled = false;
        if (handled) { cx.stop_propagation(); cx.notify(); }
      });
  }
}
