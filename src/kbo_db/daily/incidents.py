"""장애 기록. 발생 → 감지 → 영향 → 조치 → 재발 방지를 실행 결과에서 바로 남긴다."""

from datetime import date, datetime

# 종류: (이름, 재발 방지)
KINDS = {
    "late": ("파일이 늦게 옴", "마감 시각(05:00)까지 오지 않으면 기록하고, 올 때까지 1시간마다 확인한다"),
    "renamed": ("열 이름이 바뀜", "적재 전에 필요한 열이 모두 있는지 검사하고, 없으면 그날 적재를 멈춘다"),
    "duplicate": ("같은 파일을 두 번 보냄", "내용 해시가 같은 파일은 받은 기록만 남기고 적재하지 않는다"),
    "partial": ("행이 일부만 옴", "일정에 있는 경기 수, 경기당 투구 수, 타석 안 투구 번호를 평소와 비교한다"),
    "unit": ("단위가 바뀜", "허용 범위 검사로는 잡히지 않아, 같은 경기의 업체 A 구속 중앙값과 비교한다"),
    "interrupted": ("처리 도중 강제 종료", "하루를 한 트랜잭션으로 넣고, 다시 켜지면 끝나지 않은 단계부터 이어 간다"),
    "correction": ("기록 정정", "최근 3일 파일을 매일 다시 받아 해시를 비교하고, 바뀐 투구만 고치며 이전 값을 남긴다"),
    "anomaly": ("평소와 다른 값", "지표별 평소 범위를 날마다 다시 계산한다"),
    "error": ("처리 실패", "오류 내용을 남기고 1시간 뒤 실패한 단계부터 다시 실행한다"),
}


def open_incident(conn, day: date, kind: str, by: str, detail: str, impact: str, now: datetime) -> bool:
    """이미 열려 있으면 그대로 둔다. 새로 열었으면 True."""
    return bool(
        conn.execute(
            "INSERT INTO ops.incidents (game_date, kind, detected_by, detail, impact, clock_detected_at)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (day, kind, by, detail, impact, now),
        ).rowcount
    )


def close_incident(conn, day: date, kinds: tuple[str, ...], action: str, now: datetime) -> int:
    return conn.execute(
        "UPDATE ops.incidents SET action = %s, clock_resolved_at = %s"
        " WHERE game_date = %s AND kind = ANY(%s) AND clock_resolved_at IS NULL",
        (action, now, day, list(kinds)),
    ).rowcount
