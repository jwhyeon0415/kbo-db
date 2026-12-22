// 공개 화면이 함께 쓰는 표와 그래프. 외부 라이브러리 없이 SVG로 그린다.
const $ = (id) => document.getElementById(id);
const get = async (url) => { const r = await fetch(url); if (!r.ok) throw new Error(r.status); return r.json(); };
const fixed = (v, n) => (v === null || v === undefined ? "-" : v.toFixed(n));
const el = (tag, attrs = {}, ...children) => {
  const svg = ["svg", "g", "path", "line", "circle", "rect", "text"].includes(tag);
  const node = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...children);
  return node;
};

function fill(table, columns, rows) {
  const head = el("tr", {}, ...columns.map(([name, , cls]) => el("th", { scope: "col", class: cls || "" }, name)));
  const body = rows.map((row) => el("tr", {}, ...columns.map(([, value, cls]) => {
    const v = value(row);
    return el("td", { class: cls || "" }, v instanceof Node ? v : String(v));
  })));
  table.replaceChildren(head, ...body);
}

function ticks(lo, hi) {
  const raw = (hi - lo) / 3 || 1, unit = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * unit).find((s) => s >= raw);
  const out = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(v);
  return out;
}

// series: [{name, color, values, mark: "line" | "dot" | "both"}], values는 xs와 같은 길이이고 null은 건너뛴다
function lineChart({ title, xs, xLabel, series, format, invert = false, min, max, at: marks }) {
  const W = 440, H = 200, L = 46, R = 14, T = 12, B = 26;
  const known = series.flatMap((s) => s.values).filter((v) => v !== null);
  let lo = min ?? Math.min(...known), hi = max ?? Math.max(...known);
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
  if (min === undefined) lo -= pad;
  if (max === undefined) hi += pad;
  const x = (i) => L + (xs.length === 1 ? 0.5 : i / (xs.length - 1)) * (W - L - R);
  const y = (v) => { const p = (v - lo) / (hi - lo); return T + (invert ? p : 1 - p) * (H - T - B); };
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `${title}. 좌우 화살표로 값을 볼 수 있고, 아래 표에도 같은 값이 있습니다.` });
  for (const v of marks ?? ticks(lo, hi)) {
    svg.append(el("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }), el("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, format(v)));
  }
  svg.append(el("line", { class: "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
  const every = Math.ceil(xs.length / 8);
  xs.forEach((v, i) => { if (i % every === 0) svg.append(el("text", { x: x(i), y: H - 8, "text-anchor": "middle" }, v)); });
  for (const s of series) {
    if (s.mark !== "dot") {
      let d = "", pen = "M";
      s.values.forEach((v, i) => { if (v === null) { pen = "M"; return; } d += `${pen}${x(i)},${y(v)}`; pen = "L"; });
      svg.append(el("path", { class: "line", d, style: `stroke:${s.color}` }));
    }
    if (s.mark !== "line") s.values.forEach((v, i) => {
      if (v !== null) svg.append(el("circle", { cx: x(i), cy: y(v), r: 4, style: `fill:${s.color};stroke:var(--surface);stroke-width:1.5` }));
    });
  }
  const cross = el("line", { class: "cross", y1: T, y2: H - B, visibility: "hidden" });
  svg.append(cross);
  const tip = el("div", { class: "tip", hidden: "" });
  const box = el("div", { class: "chart" }, el("h3", {}, title), svg, tip);
  let at = -1;
  const show = (i) => {
    at = Math.max(0, Math.min(xs.length - 1, i));
    cross.setAttribute("x1", x(at)); cross.setAttribute("x2", x(at)); cross.setAttribute("visibility", "visible");
    tip.replaceChildren(el("div", {}, xLabel(xs[at])), ...series.map((s) => {
      const b = el("b", {}, s.values[at] === null ? "-" : format(s.values[at]));
      return el("div", {}, b, ` ${s.name}`);
    }));
    tip.hidden = false;
    const r = svg.getBoundingClientRect(), p = box.getBoundingClientRect();
    const left = r.left - p.left + (x(at) / W) * r.width;
    tip.style.top = `${r.top - p.top}px`;
    tip.style.left = `${left + 10 + tip.offsetWidth > p.width ? Math.max(0, left - tip.offsetWidth - 10) : left + 10}px`;
  };
  const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); at = -1; };
  svg.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect();
    show(Math.round((((e.clientX - r.left) / r.width) * W - L) / (W - L - R) * (xs.length - 1)));
  });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => { if (at < 0) show(xs.length - 1); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (move) { e.preventDefault(); show(at + move); }
  });
  return box;
}
