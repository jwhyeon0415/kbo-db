"""experiments.json을 마크다운으로. 숫자는 모두 측정 파일에서 읽고, 선택과 이유만 여기에 적는다."""

NOTES: dict[str, dict[str, str]] = {
    "insert": {
        "question": "DB에 어떻게 넣을까",
        "problem": "투구는 한 시즌에 70만 행이 넘는다. 넣는 방법에 따라 적재 시간이 크게 달라진다.",
        "method": "같은 투구를 INSERT 세 가지 방식과 COPY로 넣었다. 한 행씩 넣는 방법은 오래 걸려 5,000행만 쟀다.",
        "choice": "COPY. 행 수가 적든 많든 가장 빨랐고, 정정처럼 일부만 바꿀 때도 임시 표에 COPY한 뒤 비교할 수 있다.",
        "unless": "몇 행씩 수시로 들어오거나, 행마다 성공 여부를 따로 알아야 하면 INSERT가 맞다.",
    },
    "incremental": {
        "question": "매일 전부 다시 넣을까",
        "problem": "매일 하루치만 늘어나고, 가끔 지난 기록이 정정된다.",
        "method": "9월 한 달치를 적재해 둔 상태에서 하루가 추가되거나 정정됐을 때, 전체 재적재와 바뀐 날짜만 적재를 비교했다.",
        "choice": "바뀐 날짜만. 원본 파일의 해시로 바뀐 날짜를 찾는다. 데이터가 쌓일수록 전체 재적재와의 차이가 커진다.",
        "unless": "변환 규칙이 바뀌면 원본이 그대로여도 기간을 정해 다시 넣어야 한다.",
    },
    "workers": {
        "question": "몇 개를 동시에 넣을까",
        "problem": "날짜끼리는 서로 의존하지 않아 동시에 넣을 수 있지만, 연결을 늘리는 만큼 빨라지지는 않는다.",
        "method": "9월 한 달치를 연결 1, 2, 4, 8개로 나눠 적재했다.",
        "choice": "여러 해를 한꺼번에 넣을 때만 4개를 쓰고, 매일 실행은 1개로 한다. 8개는 4개보다 조금 빠르지만 DB 연결을 두 배로 쓴다. 하루치는 1초 안에 끝나 나눌 이유가 없다.",
        "unless": "DB 서버의 CPU나 디스크가 다르면 알맞은 수도 달라지므로 그 환경에서 다시 재야 한다.",
    },
    "transform": {
        "question": "변환은 어디서 할까",
        "problem": "원본 CSV를 투수·카운트·구종별 요약으로 바꾸는 일은 파이썬에서도 DB에서도 할 수 있다.",
        "method": "14일치 원본을 읽어 요약을 DB에 저장하기까지를 순수 파이썬, pandas, SQL로 만들어 비교했다.",
        "choice": "SQL. 이 크기에서는 pandas가 더 빨랐지만 차이가 1초보다 작다. 투구는 어차피 DB에 넣으므로, 넣은 데이터를 SQL로 요약하면 같은 데이터를 두 번 읽지 않고 의존성도 늘지 않는다.",
        "unless": "투구를 DB에 남기지 않고 요약만 필요하면 pandas가 낫다.",
    },
    "storage": {
        "question": "원본을 어떤 형식으로 보관할까",
        "problem": "받은 원본을 그대로 둘지, 분석에 맞는 열 단위 형식으로 바꿔 둘지 정해야 한다.",
        "method": "9월 원본을 csv.gz와 Parquet로 두고 크기와 읽는 시간을 비교했다. 첫 번째 읽기는 준비 시간이 섞여 빼고 쟀다.",
        "choice": "csv.gz. 받은 내용과 글자 하나까지 같아야 해시로 정정을 찾고 다시 적재할 수 있다. 읽기는 적재할 때 한 번뿐이고, 분석은 DB에서 한다.",
        "unless": "파일을 직접 여러 번 분석하거나 몇 개 열만 자주 읽으면 Parquet가 낫다.",
    },
    "aggregate": {
        "question": "집계를 미리 해 둘까",
        "problem": "리포트는 같은 집계를 반복해서 읽는다. 미리 만들어 두면 빠르지만 원본이 바뀔 때 함께 고쳐야 한다.",
        "method": "2026 시즌 전체를 넣고 조회 두 가지와 갱신을 비교했다.",
        "choice": "날짜 단위로 갱신하는 요약 표. 바뀐 날짜만 다시 만들면 되므로 최신으로 유지하는 부담이 작다.",
        "unless": "투수 한 명만 가끔 보는 정도면 인덱스로 충분하고, 요약 표는 관리할 것만 늘린다.",
    },
    "recover": {
        "question": "실패하면 처음부터 다시 할까",
        "problem": "단계 9개 가운데 뒤쪽에서 실패하면 앞 단계는 이미 끝나 있다.",
        "method": "마지막 단계에서 실패한 하루를 처음부터 다시 할 때와 실패한 단계부터 이어 갈 때를 비교했다. 가상 업체 서버가 같은 컴퓨터에 있어 내려받는 시간은 거의 들지 않는다.",
        "choice": "실패한 단계부터. 단계마다 결과와 상태를 DB에 저장해 두었기 때문에 가능하다.",
        "unless": "받은 자료 자체가 틀렸다면 이어 가도 같은 곳에서 실패하므로 수집부터 다시 한다.",
    },
}


def value(m: dict) -> str:
    if "value" in m:
        return f"{m['value']:,.1f}"
    scale, unit = (1, "초") if m["median"] >= 1 else (1000, "ms")
    middle, low, high = (m[k] * scale for k in ("median", "min", "max"))
    digits = 2 if middle < 10 else 1 if middle < 100 else 0
    return f"{middle:,.{digits}f} {unit} ({low:,.{digits}f}–{high:,.{digits}f})"


def base(m: dict) -> float:
    return m.get("value", m.get("median"))


def markdown(saved: dict) -> str:
    out = [
        "# 파이프라인 방법 비교", "",
        "`python -m kbo_db.experiments`가 만드는 파일이다.", "",
        f"개인 컴퓨터에서 잰 값이다: {saved['machine']}.",
        f"방법마다 {saved['runs']}번 재서 중앙값(최소–최대)을 적었다. 순서를 번갈아 바꿔 가며 쟀고,"
        " 방법마다 결과가 같은 것을 확인했다 (DB에 넣는 실험은 내용 해시, 조회는 결과 전체, 파일 읽기는 행 수와 합계).", "",
    ]  # fmt: skip
    for n, (name, note) in enumerate(NOTES.items(), 1):
        if name not in saved["results"]:
            continue
        out += [
            f"## {n}. {note['question']}",
            "",
            f"**문제.** {note['problem']}",
            "",
            f"**방법.** {note['method']}",
            "",
        ]
        for title, group in saved["results"][name].items():
            slowest = max(base(m) for m in group.values())
            out += [f"| {title} | 결과 | 가장 큰 값 대비 |", "|---|---:|---:|"]
            out += [f"| {way} | {value(m)} | {slowest / base(m):.1f}배 작음 |" if base(m) < slowest else f"| {way} | {value(m)} | - |"
                    for way, m in group.items()]  # fmt: skip
            out.append("")
        out += [f"**선택.** {note['choice']}", "", f"**선택이 바뀌는 조건.** {note['unless']}", ""]
    return "\n".join(out).rstrip() + "\n"
