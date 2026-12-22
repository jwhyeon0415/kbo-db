# KBO 데이터 품질 리포트

`python -m kbo_db.kbo.load`가 만드는 파일이다.

## 적재 결과

| 표 | 행 수 |
|---|---:|
| franchises | 12 |
| teams | 23 |
| team_seasons | 333 |
| player_seasons | 15,572 |
| players | 3,286 |
| batting | 10,473 |
| pitching | 6,818 |
| fielding | 15,231 |
| baserunning | 6,825 |

선수 3,286명 중 704명은 동명이인 등으로 확인이 필요해 `review`로 표시했다.

## 규칙별 결과

| 자료 | 규칙 | 심각도 | 검사 | 실패 |
|---|---|---|---:|---:|
| batting | 값 형식 | error | 10,482 | 0 |
| batting | 필수 값 | error | 10,482 | 0 |
| batting | 음수 없음 | error | 10,482 | 0 |
| batting | 타수 ≤ 타석 | error | 10,482 | 0 |
| batting | 안타 ≤ 타수 | error | 10,482 | 0 |
| batting | 장타 ≤ 안타 | error | 10,482 | 0 |
| batting | 루타 계산 | error | 6,567 | 0 |
| batting | 비율 0~1 | error | 10,482 | 0 |
| batting | 타석 구성 | warn | 6,567 | 53 |
| batting | 타율 재계산 | warn | 8,843 | 0 |
| batting | 장타율 재계산 | warn | 5,047 | 0 |
| pitching | 값 형식 | error | 6,818 | 0 |
| pitching | 필수 값 | error | 6,818 | 0 |
| pitching | 음수 없음 | error | 6,818 | 0 |
| pitching | 자책 ≤ 실점 | error | 6,818 | 0 |
| pitching | 피홈런 ≤ 피안타 | error | 6,818 | 0 |
| pitching | 승+패 ≤ 경기 | error | 6,818 | 0 |
| pitching | 세이브·홀드 ≤ 경기 | error | 6,818 | 0 |
| pitching | 아웃 ≤ 상대 타자 | warn | 6,537 | 3 |
| pitching | 평균자책점 재계산 | warn | 6,773 | 0 |
| pitching | WHIP 재계산 | warn | 4,477 | 0 |
| fielding | 값 형식 | error | 15,290 | 0 |
| fielding | 필수 값 | error | 15,290 | 0 |
| fielding | 음수 없음 | error | 15,290 | 0 |
| fielding | 포지션 이름 | error | 15,290 | 0 |
| fielding | 선발 ≤ 경기 | error | 15,290 | 0 |
| fielding | 수비율 재계산 | warn | 13,516 | 0 |
| baserunning | 값 형식 | error | 6,834 | 0 |
| baserunning | 필수 값 | error | 6,834 | 0 |
| baserunning | 음수 없음 | error | 6,834 | 0 |
| baserunning | 시도 = 성공+실패 | error | 6,834 | 0 |
| baserunning | 도루성공률 재계산 | warn | 3,374 | 0 |
| league | 리그 승 = 패 | warn | 41 | 0 |
| league | 리그 타자 안타 = 투수 안타 | warn | 41 | 1 |
| league | 리그 타자 홈런 = 투수 홈런 | warn | 41 | 0 |
| league | 리그 타자 볼넷 = 투수 볼넷 | warn | 41 | 1 |
| league | 리그 타자 몸에 맞는 공 = 투수 몸에 맞는 공 | warn | 41 | 0 |
| league | 리그 타자 삼진 = 투수 삼진 | warn | 41 | 0 |
| batting | 동명이인 구분 | error | 10,482 | 9 |
| pitching | 동명이인 구분 | error | 6,818 | 0 |
| fielding | 동명이인 구분 | error | 15,290 | 59 |
| baserunning | 동명이인 구분 | error | 6,834 | 9 |

error에 걸린 행은 적재하지 않고 `ops.quarantine`에 원본 위치와 이유를 남긴다.

## 격리한 행

| 자료 | 이유 | 행 수 |
|---|---|---:|
| baserunning | 동명이인 구분 불가 | 9 |
| batting | 동명이인 구분 불가 | 9 |
| fielding | 동명이인 구분 불가 | 59 |

## 리그 합계가 맞지 않는 시즌

| 규칙 | 시즌 | 차이 |
|---|---|---:|
| 리그 타자 안타 = 투수 안타 | 1991 | +7 |
| 리그 타자 볼넷 = 투수 볼넷 | 1991 | +1 |

## 기본 원본 대신 다른 원본을 쓴 곳

| 자료 | 시즌 | 팀 | 쓴 원본 | 제외한 원본과 이유 |
|---|---|---|---|---|
| pitching | 1982 | MBC | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1982 | OB | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1982 | 롯데 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1982 | 삼미 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1982 | 삼성 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1982 | 해태 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | MBC | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | OB | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | 롯데 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | 삼미 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | 삼성 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1983 | 해태 | pitcher_record | pit_by_team1: 자료 없음 |
| pitching | 1984 | 삼성 | pitcher_record | pit_by_team1: 자료 없음 |
| fielding | 2013 | SK | defence_record | def_by_team1: 같은 쪽 중복 30행 |
| fielding | 2013 | 롯데 | defence_record | def_by_team1: 같은 쪽 중복 30행 |
| fielding | 2019 | LG | defence_record | def_by_team1: 같은 쪽 중복 30행 |
