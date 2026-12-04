// 描画の部品の代わり。どのメソッドを呼んでも同じものを返す（render が最後まで走るかだけを見る）
export const el = () => {
  const p = new Proxy(function () {}, {
    get(_t, k) {
      if (k === "when") return (c, f) => (c ? f(p) : p);
      return () => p;
    },
  });
  return p;
};
export class View {}
export const div = () => el();
export const image = () => el();
export const svg = () => el();
