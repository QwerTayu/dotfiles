// open-choice: Cmd+クリックしたローカルのパスを、どう開くか選ぶダイアログ（link.js が開く）。
//   画像と PDF: 1. Herdr で見る（image-view・pdf-view のダイアログ）  2. 既定のアプリで開く（open）  3. Finder で場所を開く（open -R）
//   ほか:       1. 既定のアプリで開く  2. Finder で場所を開く
// 数字のキーでも選べる。Enter は 1、Esc で閉じる。
import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { props, exec, theme, closeOverlay, openOverlay } from "herdr";

const basename = (p) => p.replace(/\/+$/, "").split("/").pop() || p;
// Herdr のビュワーで見られるファイル（拡張子 -> mod と、選択肢に出す名前）。
// 画像の拡張子は image-view の IMAGE_EXT と同じにする（mod どうしは import できない）。変えるときは両方直す（tests/open-choice.test.mjs が比べる）
// size: ダイアログの開き方。image-view は窓いっぱいを枠なしで受け取り、画像の大きさのカードを自分で描く
// （ダイアログを開いたあとで大きさを変える API がなく、窓の大きさも mod からは読めないため）
const VIEWERS = [
  { ext: /\.(png|jpe?g|gif|webp|svg|bmp|tiff?|heic|heif|avif|ico)$/i, mod: "image-view", name: "Image View", size: { frame: "none", width: 1, height: 1 } },
  { ext: /\.pdf$/i, mod: "pdf-view", name: "PDF View", size: { width: 0.85, height: 0.88 } },
];

export default class OpenChoice extends View {
  init(_props, cx) {
    this.path = props()?.path ?? "";
    this.handle = cx.focus_handle();
    this.handle.focus();
    this.error = null;
    this.busy = false; // open を走らせている間は、もう一度選ばせない（2 回押すと open と open -R が両方走る）
    const viewer = VIEWERS.find((v) => v.ext.test(this.path));
    this.options = [
      ...(viewer ? [{ label: "View in Herdr", hint: viewer.name, viewer: viewer.mod, size: viewer.size }] : []),
      { label: "Open with the default app", hint: "open", args: [this.path] },
      { label: "Reveal in Finder", hint: "open -R", args: ["-R", this.path] },
    ];
  }

  async run(args, cx) {
    const r = await exec("/usr/bin/open", args).catch((e) => ({ code: 1, stderr: String(e) }));
    if (r.code !== 0) { this.error = r.stderr.trim() || "Could not open it"; this.busy = false; cx.notify(); return; }
    closeOverlay(props().overlay);
  }

  choose(n, cx) {
    const o = this.options[n - 1];
    if (this.busy || !o) return;
    this.busy = true;
    if (o.viewer) {
      openOverlay({ mod: o.viewer, props: { file: this.path }, kind: "dialog", ...o.size });
      closeOverlay(props().overlay);
      return;
    }
    cx.spawn(async (cx) => this.run(o.args, cx));
  }

  render(_cx) {
    const t = theme();
    const option = (n, label, hint) => h_flex().id(`opt-${n}`).h(40).px(12).gap(10).items_center().rounded(7).cursor_pointer()
      .bg(t.raised).hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => this.choose(n, cx))
      .child(div().w(18).flex_none().text_size(12).text_color(t.dim).child(String(n)))
      .child(v_flex().flex_1().min_w(0)
        .child(div().text_size(13).text_color(t.foreground).child(label))
        .child(div().text_size(11.5).text_color(t.dim).truncate().child(hint)));
    return v_flex().id("root").w_full().p(14).gap(8).bg(t.popover).track_focus(this.handle)
      // 修飾キーなしの数字（選択肢の数まで）と Enter だけを受ける（Cmd+1 などはアプリに渡す）。押しっぱなしのくり返しは受けない
      .on_key_down((e, cx) => {
        const k = e.keystroke;
        const n = k === "enter" ? 1 : /^[1-9]$/.test(k) ? Number(k) : 0;
        if (!n || n > this.options.length) return;
        cx.stop_propagation();
        if (!e.is_held) this.choose(n, cx);
      })
      .child(div().text_size(14).font_semibold().text_color(t.foreground).truncate().child(basename(this.path)))
      .child(div().text_size(11.5).text_color(t.dim).truncate().child(this.path))
      .child(div().h(4))
      .children(this.options.map((o, i) => option(i + 1, o.label, o.hint)))
      .when(Boolean(this.error), (e) => e.child(div().text_size(12).text_color(t.ansi1).child(this.error)));
  }
}
