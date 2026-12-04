// ターミナルに出た PDF のパスを Cmd を押しながらクリックしたら、pdf-view をダイアログで開く。
// リモートのパスや、ファイルとして解決できないものは "pass" して、次の link_handlers（open-choice など）に任せる。
import { openOverlay } from "herdr";

export async function handleLink(click) {
  const path = click?.link?.path;
  if (!path || click?.source?.machine) return "pass";
  openOverlay({ mod: "pdf-view", props: { file: path }, kind: "dialog", width: 0.85, height: 0.88 });
  return "handled";
}
