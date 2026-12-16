import { el } from "./gpui-kit.mjs";
import { state } from "./herdr.mjs";
export const v_flex = () => el();
export const h_flex = () => el();
export const TextView = { markdown: () => el() };
export const v_virtual_list = (_id, n, heights, key, render) => {
  state.list = { n, heights };
  if (heights.length !== n || heights.some((h) => !Number.isFinite(h))) throw new Error(`v_virtual_list: bad heights ${JSON.stringify(heights)}`);
  render({ start: 0, end: Math.min(n, 3) });
  return el();
};
export const Scrollbar = { vertical: () => el(), horizontal: () => el(), new: () => el() };
export const VirtualListScrollHandle = { new: () => ({ offset: () => ({ x: 0, y: 0 }), scroll_to_item() {}, release() {} }) };
export const ScrollHandle = { new: () => ({ scroll_to_item() {} }) };
