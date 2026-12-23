// 서비스 화면이 함께 쓰는 값과 도구. charts.js 다음에 불러온다.
const PITCH = { FF: "포심", SI: "싱커", FC: "커터", SL: "슬라이더", ST: "스위퍼", CU: "커브", CH: "체인지업", FS: "스플리터",
  KC: "너클커브", SV: "슬러브", KN: "너클볼", FA: "기타 직구", EP: "이퓨스", FO: "포크볼", CS: "느린 커브", SC: "스크루볼" };
const HAND = { R: "우투", L: "좌투" };
const SIDE = { L: "좌타자", R: "우타자" };
const GAMES = [["1", "1차전"], ["2", "2차전"], ["3", "3차전"]];
const sorry = "불러오기 실패. 새로고침 필요";

// 하나만 고르는 버튼 묶음
function choices(box, options, value, pick) {
  const buttons = options.map(([v, name]) => el("button", { type: "button", "aria-pressed": String(v === value) }, name));
  buttons.forEach((b, i) => b.addEventListener("click", () => {
    if (b.getAttribute("aria-pressed") === "true") return;
    buttons.forEach((o) => o.setAttribute("aria-pressed", String(o === b)));
    pick(options[i][0]);
  }));
  box.replaceChildren(...buttons);
}

// 늦게 온 응답이 새 화면을 덮지 않게 마지막 요청만 그린다
function latest(load, failed) {
  let last = 0;
  return async () => {
    const now = ++last;
    try { const put = await load(); if (now === last) put(); }
    catch (e) { console.error(e); if (now === last) failed(); }
  };
}

const zone = (title, rows) => heatmap({ title, rows, grid: CENTIMETERS });

// 운영 기록. 리포트는 업체 B를 기다리지 않으므로 두 갈래로 나눠 보여 준다
const LANES = [
  ["업체 A", { collect_a: "수집", load_a: "적재", check_a: "검사", summarize: "요약", report: "리포트" }],
  ["업체 B", { collect_b: "수집", load_b: "적재", check_b: "검사", link_b: "A와 연결" }],
];
const short = (d) => `${+d.slice(5, 7)}/${+d.slice(8, 10)}`;

// 이닝처럼 날짜가 옆으로 가는 전광판. 칸은 업체마다 그날 가장 많이 실행한 단계의 횟수, head는 날짜 칸에 넣을 링크나 버튼
function innings(steps, head) {
  const days = [...new Set(steps.map((r) => r.game_date))];
  const most = (d, names) => Math.max(...steps.filter((r) => r.game_date === d && r.step in names && r.status !== "skipped").map((r) => r.attempts), 0);
  return el("table", {},
    el("tr", {}, el("th", { scope: "col" }, "경기일"), ...days.map((d) => el("th", { scope: "col" }, head(d)))),
    ...LANES.map(([lane, names]) => el("tr", {}, el("th", { scope: "row" }, lane), ...days.map((d) => { const n = most(d, names); return el("td", {}, n > 1 ? el("b", {}, String(n)) : n ? "1" : "–"); }))));
}

// 가상 선수의 이름. 뒤에 붙은 (가상)은 작은 라벨로 바꾼다
const named = (name) => { const [who, mark] = name.split(" "); return [who, el("span", { class: "fake" }, mark.slice(1, -1))]; };

// 불펜 투수 한 명: 상태와 이유, 최근 7일 투구 수, 3일 합
const TONE = { "많이 던짐": "heavy", "확인": "look", "여유": "calm" };
function arm(r, played, full = true) {
  const days = r.days.map((n, i) => {
    const when = i === 6 ? "어제" : `${7 - i}일 전`;
    return el("li", { class: n ? "threw" : played[i] ? "" : "off", style: n ? `--n:${Math.min(1, n / 40)}` : "", "aria-label": `${when} ${n ? `${n}구` : played[i] ? "등판 없음" : "경기 없음"}` }, n ? String(n) : "");
  });
  return el("li", { class: "arm" },
    el("div", { class: "who" }, el("b", {}, ...named(r.name)), el("small", {}, HAND[r.throws])),
    el("div", { class: "how" }, el("span", { class: `tag ${TONE[r.status]}` }, r.status), el("small", {}, r.reason || "")),
    el("ol", { class: "week" }, ...days),
    el("p", { class: "sum" }, el("b", {}, String(r.pitches_3d)), "구"),
    ...(full ? [el("p", { class: "more" }, `7일 합 ${r.pitches_7d}구, ${r.rest_days === null ? "7일 이상 쉼" : r.rest_days ? `${r.rest_days}일 쉼` : "어제 등판"}${r.days_in_row > 1 ? `, ${r.days_in_row}일 연투` : ""}`)] : []));
}
const armHead = () => el("div", { class: "arm head", "aria-hidden": "true" }, el("span", {}, "투수"), el("span", {}, "상태"),
  el("div", { class: "week" }, ...["7일 전", "", "", "", "", "", "어제"].map((t) => el("span", {}, t))), el("span", { class: "sum" }, "3일 합"));
