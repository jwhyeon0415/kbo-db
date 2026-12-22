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
  const raw = (hi - lo) / 5 || 1, unit = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * unit).find((s) => s >= raw);
  const out = [];
  for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(v);
  return out;
}

// series: [{name, color, values, mark: "line" | "dot" | "both"}], values는 xs와 같은 길이이고 null은 건너뛴다
// band: {name, low, high}는 선 뒤에 까는 범위. onPick을 주면 누르거나 Enter로 고를 수 있고, 돌려준 상자의 pick(i)로 고른 자리를 표시한다
function lineChart({ title, xs, xLabel, series, format, invert = false, min, max, at: marks, band, onPick }) {
  const W = 440, H = 200, L = 46, R = 14, T = 12, B = 26;
  const known = [...series.flatMap((s) => s.values), ...(band ? [...band.low, ...band.high] : [])].filter((v) => v !== null);
  let lo = min ?? Math.min(...known), hi = max ?? Math.max(...known);
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
  if (min === undefined) lo -= pad;
  if (max === undefined) hi += pad;
  const x = (i) => L + (xs.length === 1 ? 0.5 : i / (xs.length - 1)) * (W - L - R);
  const y = (v) => { const p = (v - lo) / (hi - lo); return T + (invert ? p : 1 - p) * (H - T - B); };
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `${title}. 좌우 화살표로 값을 볼 수 있고, ${onPick ? "Enter로 그날을 고를 수 있습니다. " : ""}아래 표에도 같은 값이 있습니다.` });
  if (band) svg.append(el("path", { class: "band", d: `M${band.high.map((v, i) => `${x(i)},${y(v)}`).join("L")}L${band.low.map((v, i) => `${x(i)},${y(v)}`).reverse().join("L")}Z` }));
  const picked = el("line", { class: "picked", y1: T, y2: H - B, visibility: "hidden" });
  svg.append(picked);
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
      svg.append(el("path", { class: "line", d, style: `stroke:${s.color}${s.dash ? `;stroke-dasharray:${s.dash};stroke-width:1.5` : ""}` }));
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
    }), ...(band ? [el("div", {}, `${band.name} ${format(band.low[at])}~${format(band.high[at])}`)] : []));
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
    if (e.key === "Enter" && onPick && at >= 0) onPick(at);
  });
  if (onPick) {
    svg.style.cursor = "pointer";
    svg.addEventListener("click", () => { if (at >= 0) onPick(at); });
  }
  box.pick = (i) => { picked.setAttribute("x1", x(i)); picked.setAttribute("x2", x(i)); picked.setAttribute("visibility", "visible"); };
  return box;
}

// 점이나 칸 하나하나에 설명을 붙인다. 마우스와 화살표 키 모두로 볼 수 있다
function explore(title, svg, items, width, step) {
  const tip = el("div", { class: "tip", hidden: "" }), box = el("div", { class: "chart" }, el("h3", {}, title), svg, tip);
  let at = -1;
  const show = (i) => {
    if (at >= 0) items[at].node.style.stroke = "";
    at = Math.max(0, Math.min(items.length - 1, i));
    const { node, x, y, lines } = items[at];
    node.style.stroke = "var(--fg)";
    tip.replaceChildren(...lines.map((t) => el("div", {}, t)));
    tip.hidden = false;
    const r = svg.getBoundingClientRect(), p = box.getBoundingClientRect(), k = r.width / width, left = r.left - p.left + x * k;
    tip.style.top = `${Math.max(0, r.top - p.top + y * k - tip.offsetHeight - 12)}px`;
    tip.style.left = `${Math.max(0, Math.min(p.width - tip.offsetWidth, left + 12))}px`;
  };
  const hide = () => { if (at >= 0) items[at].node.style.stroke = ""; at = -1; tip.hidden = true; };
  svg.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect(), k = width / r.width, x = (e.clientX - r.left) * k, y = (e.clientY - r.top) * k;
    const far = items.map((q) => Math.hypot(q.x - x, q.y - y)), best = far.indexOf(Math.min(...far));
    if (far[best] < 40) show(best); else hide();
  });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => { if (at < 0) show(0); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const move = step(e.key, at);
    if (move !== null) { e.preventDefault(); show(move); }
  });
  return box;
}

// 홈플레이트를 지난 위치. 비율이 높을수록 진하다. grid는 칸 번호의 범위(위쪽 끝은 포함하지 않음), 칸 크기, 눈금이다
// 스트라이크존은 홈플레이트 너비 17인치에 공 반지름을 더한 폭, 높이 1.5~3.5ft
const FEET = { x: [-10, 10], z: [-2, 22], cell: 16, per: 0.25, unit: "ft", digits: 1, zone: [0.83, 1.5, 3.5], xs: [-2, -1, 0, 1, 2], zs: [0, 1, 2, 3, 4, 5] };
const CENTIMETERS = { x: [-6, 6], z: [-1, 11], cell: 28, per: 15, unit: "cm", digits: 0, zone: [25.3, 45.7, 106.7], xs: [-60, -30, 0, 30, 60], zs: [0, 30, 60, 90, 120, 150] };
function heatmap({ title, rows, grid = FEET }) {
  const { x: [x0, x1], z: [z0, z1], cell: C, per, unit, digits, zone: [side, low, high] } = grid;
  const W = (x1 - x0) * C + 50, H = (z1 - z0) * C + 34, X = (x) => 40 + (x - x0) * C, Y = (z) => 6 + (z1 - 1 - z) * C;
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `${title} 위치 분포. 화살표 키로 칸마다 값을 볼 수 있습니다.` });
  const top = Math.max(...rows.map((r) => r.pct));
  const items = rows.map((r) => {
    const node = el("rect", { class: "cell", x: X(r.x), y: Y(r.z), width: C, height: C, style: `fill:color-mix(in oklab, var(--s1) ${Math.round(4 + 96 * r.pct / top)}%, var(--surface))` });
    svg.append(node);
    return { node, r, x: X(r.x) + C / 2, y: Y(r.z) + C / 2, lines: [`${r.pct.toFixed(2)}%`, `가로 ${((r.x + 0.5) * per).toFixed(digits)}${unit}, 높이 ${((r.z + 0.5) * per).toFixed(digits)}${unit}`, `${r.pitches.toLocaleString()}구`] };
  });
  svg.append(el("rect", { class: "zone", x: X(-side / per), y: Y(high / per) + C, width: (2 * side / per) * C, height: ((high - low) / per) * C }));
  for (const z of grid.zs) svg.append(el("text", { x: 34, y: Y(z / per) + C + 4, "text-anchor": "end" }, `${z}${unit === "ft" ? "ft" : ""}`));
  for (const x of grid.xs) svg.append(el("text", { x: X(x / per), y: H - 6, "text-anchor": "middle" }, `${x}`));
  items.sort((a, b) => b.r.pct - a.r.pct);  // 처음 고르는 칸은 비율이 가장 높은 칸
  const step = (key, at) => {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[key];
    if (!d || at < 0) return null;
    const i = items.findIndex((q) => q.r.x === items[at].r.x + d[0] && q.r.z === items[at].r.z + d[1]);
    return i < 0 ? at : i;
  };
  return explore(title, svg, items, W, step);
}

function scatter({ title, points }) {
  const W = 440, H = 400, L = 40, R = 16, T = 12, B = 30, M = 22;
  const X = (v) => L + ((v + M) / (2 * M)) * (W - L - R), Y = (v) => T + ((M - v) / (2 * M)) * (H - T - B);
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `${title}. 좌우 화살표로 구종마다 값을 볼 수 있고, 아래 표에도 같은 값이 있습니다.` });
  for (const v of [-20, -10, 0, 10, 20]) {
    svg.append(el("line", { class: v ? "grid" : "cross", x1: L, x2: W - R, y1: Y(v), y2: Y(v) }), el("line", { class: v ? "grid" : "cross", y1: T, y2: H - B, x1: X(v), x2: X(v) }),
      el("text", { x: L - 6, y: Y(v) + 4, "text-anchor": "end" }, String(v)), el("text", { x: X(v), y: H - 10, "text-anchor": "middle" }, String(v)));
  }
  const placed = [];
  const items = points.map((p) => {
    const x = X(p.x), y = Y(p.y), node = el("circle", { cx: x, cy: y, r: 5, style: "fill:var(--s1)" });
    svg.append(node);
    // 이름이 겹치면 다른 자리에 적는다
    const w = p.name.length * 12, spots = [[9, 4], [-9 - w, 4], [-w / 2, -10], [-w / 2, 20]];
    const hit = ([dx, dy]) => placed.some((q) => x + dx < q[2] && x + dx + w > q[0] && y + dy - 11 < q[3] && y + dy + 2 > q[1]) || points.some((o) => o !== p && X(o.x) > x + dx - 5 && X(o.x) < x + dx + w + 5 && Y(o.y) > y + dy - 15 && Y(o.y) < y + dy + 6);
    const [dx, dy] = spots.find((s) => !hit(s)) ?? spots[0];
    placed.push([x + dx, y + dy - 11, x + dx + w, y + dy + 2]);
    svg.append(el("text", { x: x + dx, y: y + dy }, p.name));
    return { node, x, y, lines: [`${p.name} ${p.note}`, `가로 ${p.x.toFixed(1)}, 세로 ${p.y.toFixed(1)}`] };
  });
  return explore(title, svg, items, W, (key, at) => ({ ArrowLeft: at - 1, ArrowRight: at + 1 }[key] ?? null));
}
