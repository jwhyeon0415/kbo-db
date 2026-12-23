# 데이터 사전

`python -m kbo_db.dictionary`가 DB 주석에서 만드는 파일이다. 설명을 고치려면 새 마이그레이션에 `COMMENT`를 추가한다.

## 데이터가 만들어지는 순서

```mermaid
flowchart LR
    KR[KBO 기록실 원본] -->|kbo.load| K[kbo.* 기록 표] --> KV[kbo.v_* 뷰]
    A[업체 A CSV] -->|collect_a, load_a| SP[statcast.pitches]
    A -->|load_a| SG[statcast.games, players]
    B[업체 B JSON, 합성] -->|collect_b, load_b| BP[vendor_b.pitches, players]
    BP -->|link_b| BL[vendor_b.player_links, pitch_links]
    SP -->|link_b| BL --> VP[vendor_b.v_paired]
    SP -->|summarize| M[mart.pitch_counts, pitcher_games]
    M -->|report| R[mart.reports]
    SP --> PA[statcast.v_plate_appearances] -->|metrics| MT[mart.run_expectancy, woba_*, team_woba]
    MT --> X
    KV --> X[공개 화면의 집계 파일]
    SP -->|export_public| X
```

## kbo — KBO 시즌 기록

### kbo.baserunning

한 행: 한 선수의 한 시즌 주루 기록. 2001년부터  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_season_id** | integer | ✓ | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| games | smallint | ✓ | 출장 경기 수 |
| sb_attempts | smallint |  | 도루 시도 = 성공 + 실패 |
| sb | smallint | ✓ | 도루 성공 |
| cs | smallint | ✓ | 도루 실패 |
| outs_on_base | smallint | ✓ | 주루사 |
| pickoffs | smallint | ✓ | 견제로 아웃된 수 |

### kbo.batting

한 행: 한 선수의 한 시즌 타격 기록  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_season_id** | integer | ✓ | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| games | smallint | ✓ | 출장 경기 수 |
| pa | smallint | ✓ | 타석 |
| ab | smallint | ✓ | 타수 |
| runs | smallint |  | 득점 |
| hits | smallint | ✓ | 안타 |
| doubles | smallint | ✓ | 2루타 |
| triples | smallint | ✓ | 3루타 |
| hr | smallint | ✓ | 홈런 |
| tb | smallint |  | 루타. 안타·장타에서 계산 |
| rbi | smallint | ✓ | 타점 |
| sac | smallint |  | 희생번트. 2002년부터 있다 |
| sf | smallint |  | 희생플라이. 2002년부터 있다 |
| bb | smallint | ✓ | 볼넷(투수는 내준 볼넷) |
| ibb | smallint |  | 고의4구. 2002년부터 있다 |
| hbp | smallint | ✓ | 몸에 맞는 공 |
| so | smallint | ✓ | 삼진(투수는 잡은 삼진) |
| gdp | smallint | ✓ | 병살타 |
| sb | smallint |  | 도루 성공. 2001년까지. 이후는 baserunning에 있다 |
| cs | smallint |  | 도루 실패. 2001년까지. 이후는 baserunning에 있다 |
| multi_hit_games | smallint |  | 안타를 2개 이상 친 경기 수 |
| risp_avg | numeric(4,3) |  | 득점권 타율 |
| pinch_hit_avg | numeric(4,3) |  | 대타 타율 |

### kbo.fielding

한 행: 한 선수의 한 시즌 한 포지션 수비 기록  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_season_id** | integer | ✓ | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| **position** | text | ✓ | 수비 위치 |
| games | smallint | ✓ | 출장 경기 수 |
| starts | smallint | ✓ | 선발 출장 |
| outs | smallint | ✓ | 수비한 아웃카운트. 수비 이닝 × 3 |
| errors | smallint | ✓ | 실책 |
| pickoffs | smallint | ✓ | 견제사 |
| putouts | smallint | ✓ | 자살(풋아웃) |
| assists | smallint | ✓ | 보살 |
| double_plays | smallint | ✓ | 병살 참여 |
| passed_balls | smallint | ✓ | 포일(포수) |
| sb_allowed | smallint | ✓ | 도루 허용(포수) |
| cs_caught | smallint | ✓ | 도루 저지(포수) |

### kbo.franchises

한 행: 구단 계보 하나. 이름이 바뀌어도 같은 구단이면 같은 행  
출처: KBO 기록실 원본, 직접 정한 계보 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **franchise_id** | smallint | ✓ | 구단 번호. 이름이 바뀌어도 이어진다 |
| name | text | ✓ | 구단의 현재 이름 |

### kbo.pitching

한 행: 한 선수의 한 시즌 투구 기록  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_season_id** | integer | ✓ | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| games | smallint | ✓ | 출장 경기 수 |
| wins | smallint | ✓ | 승 |
| losses | smallint | ✓ | 패 |
| saves | smallint | ✓ | 세이브 |
| holds | smallint | ✓ | 홀드 |
| outs | smallint | ✓ | 잡은 아웃카운트. 이닝 × 3 |
| hits | smallint | ✓ | 피안타 |
| hr | smallint | ✓ | 피홈런 |
| bb | smallint | ✓ | 볼넷(투수는 내준 볼넷) |
| hbp | smallint | ✓ | 몸에 맞는 공 |
| so | smallint | ✓ | 삼진(투수는 잡은 삼진) |
| runs | smallint | ✓ | 실점 |
| er | smallint | ✓ | 자책점 |
| tbf | smallint |  | 상대한 타자 수. 원본에 없는 시즌은 비어 있다 |
| cg | smallint |  | 완투. 원본에 없는 시즌은 비어 있다 |
| sho | smallint |  | 완봉. 원본에 없는 시즌은 비어 있다 |
| qs | smallint |  | 퀄리티스타트. 원본에 없는 시즌은 비어 있다 |
| bsv | smallint |  | 블론세이브. 원본에 없는 시즌은 비어 있다 |
| np | integer |  | 투구 수. 원본에 없는 시즌은 비어 있다 |
| wp | smallint |  | 폭투. 원본에 없는 시즌은 비어 있다 |
| bk | smallint |  | 보크. 원본에 없는 시즌은 비어 있다 |

### kbo.player_seasons

한 행: 한 선수의 한 시즌 한 팀. 모든 기록 표의 부모  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_season_id** | integer | ✓ | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| player_id | integer | ✓ | 선수 번호. 이 DB에서 만든 값 |
| season | smallint | ✓ | 시즌(연도) |
| team_id | smallint | ✓ | 팀명 번호 |
| player_name | text | ✓ | 그 시즌 원본에 적힌 이름 |
| homonym_no | smallint | ✓ | 같은 팀·시즌의 동명이인 번호 |

### kbo.players

한 행: 선수 한 명. 원본에 선수 번호가 없어 이름·소속·시즌으로 추정  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **player_id** | integer | ✓ | 선수 번호. 이 DB에서 만든 값 |
| name | text | ✓ | 선수 이름 |
| name_seq | smallint | ✓ | 같은 이름 가운데 몇 번째 사람인지 |
| identity_status | text | ✓ | clear: 한 사람으로 확정, review: 확인이 필요함 |

### kbo.team_seasons

한 행: 한 팀의 한 시즌  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **season** | smallint | ✓ | 시즌(연도) |
| **team_id** | smallint | ✓ | 팀명 번호 |
| regular_rank | smallint | ✓ | 정규시즌 순위 |
| final_rank | smallint |  | 포스트시즌까지 반영한 최종 순위. 원본에 없으면 비어 있다 |

### kbo.teams

한 행: 팀명 하나. OB와 두산은 다른 행이고 구단 번호가 같다  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **team_id** | smallint | ✓ | 팀명 번호 |
| franchise_id | smallint | ✓ | 구단 번호. 이름이 바뀌어도 이어진다 |
| name | text | ✓ | 팀명 |
| first_season | smallint | ✓ | 이 이름을 쓴 첫 시즌 |
| last_season | smallint | ✓ | 이 이름을 쓴 마지막 시즌 |

### kbo.v_batting (뷰)

한 행: 선수 시즌 타격에 팀 이름과 비율 기록을 붙인 뷰  
출처: kbo.batting, kbo.baserunning · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| player_id | integer |  | 선수 번호. 이 DB에서 만든 값 |
| player_season_id | integer |  | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| season | smallint |  | 시즌(연도) |
| team_id | smallint |  | 팀명 번호 |
| team | text |  | 그 시즌의 팀명 |
| franchise_id | smallint |  | 구단 번호. 이름이 바뀌어도 이어진다 |
| player_name | text |  | 그 시즌 원본에 적힌 이름 |
| games | smallint |  | 출장 경기 수 |
| pa | smallint |  | 타석 |
| ab | smallint |  | 타수 |
| runs | smallint |  | 득점 |
| hits | smallint |  | 안타 |
| doubles | smallint |  | 2루타 |
| triples | smallint |  | 3루타 |
| hr | smallint |  | 홈런 |
| tb | smallint |  | 루타. 안타·장타에서 계산 |
| rbi | smallint |  | 타점 |
| bb | smallint |  | 볼넷(투수는 내준 볼넷) |
| hbp | smallint |  | 몸에 맞는 공 |
| so | smallint |  | 삼진(투수는 잡은 삼진) |
| sf | smallint |  | 희생플라이. 2002년부터 있다 |
| gdp | smallint |  | 병살타 |
| sb | smallint |  | 도루 성공 |
| cs | smallint |  | 도루 실패 |
| avg | numeric |  | 타율 = 안타 / 타수 |
| obp | numeric |  | 출루율. 희생플라이가 없는 2001년까지는 비어 있다 |
| slg | numeric |  | 장타율 = 루타 / 타수 |

### kbo.v_pitching (뷰)

한 행: 선수 시즌 투구에 팀 이름과 비율 기록을 붙인 뷰  
출처: kbo.pitching · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| player_id | integer |  | 선수 번호. 이 DB에서 만든 값 |
| player_season_id | integer |  | 선수·시즌·팀 번호. 기록 표를 잇는 키 |
| season | smallint |  | 시즌(연도) |
| team_id | smallint |  | 팀명 번호 |
| team | text |  | 그 시즌의 팀명 |
| franchise_id | smallint |  | 구단 번호. 이름이 바뀌어도 이어진다 |
| player_name | text |  | 그 시즌 원본에 적힌 이름 |
| games | smallint |  | 출장 경기 수 |
| wins | smallint |  | 승 |
| losses | smallint |  | 패 |
| saves | smallint |  | 세이브 |
| holds | smallint |  | 홀드 |
| outs | smallint |  | 잡은 아웃카운트. 이닝 × 3 |
| hits | smallint |  | 피안타 |
| hr | smallint |  | 피홈런 |
| bb | smallint |  | 볼넷(투수는 내준 볼넷) |
| hbp | smallint |  | 몸에 맞는 공 |
| so | smallint |  | 삼진(투수는 잡은 삼진) |
| runs | smallint |  | 실점 |
| er | smallint |  | 자책점 |
| ip | text |  | 이닝 표기. 예: 5 1/3 |
| era | numeric |  | 평균자책점 = 자책점 × 27 / 아웃카운트 |
| whip | numeric |  | 이닝당 출루 허용 = (피안타 + 볼넷) × 3 / 아웃카운트 |

### kbo.v_team_metrics (뷰)

한 행: 한 팀의 한 시즌 지표. 입력이 없는 시즌은 비어 있다. 반올림하지 않은 값  
출처: kbo.batting, kbo.pitching · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| season | smallint |  | 시즌(연도) |
| team_id | smallint |  | 팀명 번호 |
| team | text |  | 그 시즌의 팀명 |
| franchise_id | smallint |  | 구단 번호. 이름이 바뀌어도 이어진다 |
| regular_rank | smallint |  | 정규시즌 순위 |
| outs | bigint |  | 투수들이 잡은 아웃카운트. 이닝 × 3 |
| era | numeric |  | 평균자책점 |
| fip | numeric |  | FIP = (13 × 피홈런 + 3 × (볼넷 + 사구) − 2 × 삼진) / 이닝 + 시즌 상수 |
| fip_constant | numeric |  | 리그 FIP가 리그 평균자책점과 같아지게 하는 시즌별 값 |
| babip | numeric |  | 타자 BABIP = (안타 − 홈런) / (타수 − 삼진 − 홈런 + 희생플라이). 희생플라이가 없는 2001년까지는 비어 있다 |
| runs | bigint |  | 득점. 원본에 없는 2001년까지는 비어 있다 |
| runs_allowed | bigint |  | 실점 |
| win_pct | numeric |  | 승률 = 승 / (승 + 패). 소속 투수 기록의 합으로 계산 |
| pythagorean_pct | numeric |  | 득점과 실점으로 계산한 예상 승률. 지수 1.83 |

### kbo.v_team_seasons (뷰)

한 행: 한 팀의 한 시즌 집계. 소속 선수 기록의 합이라 공식 팀 기록과 조금 다를 수 있다  
출처: kbo.v_batting, kbo.v_pitching · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| season | smallint |  | 시즌(연도) |
| team_id | smallint |  | 팀명 번호 |
| team | text |  | 그 시즌의 팀명 |
| franchise_id | smallint |  | 구단 번호. 이름이 바뀌어도 이어진다 |
| franchise | text |  | 구단의 현재 이름 |
| regular_rank | smallint |  | 정규시즌 순위 |
| final_rank | smallint |  | 포스트시즌까지 반영한 최종 순위. 원본에 없으면 비어 있다 |
| pitcher_wins | bigint |  | 소속 투수의 승 합계 |
| pitcher_losses | bigint |  | 소속 투수의 패 합계 |
| pa | bigint |  | 타석 |
| ab | bigint |  | 타수 |
| hits | bigint |  | 안타 |
| hr | bigint |  | 홈런 |
| rbi | bigint |  | 타점 |
| bb | bigint |  | 볼넷(투수는 내준 볼넷) |
| so | bigint |  | 삼진(투수는 잡은 삼진) |
| sb | bigint |  | 도루 성공 |
| avg | numeric |  | 타율 = 안타 / 타수 |
| slg | numeric |  | 장타율 = 루타 / 타수 |
| runs_allowed | bigint |  | 실점 |
| so_pitched | bigint |  | 투수가 잡은 삼진 |
| hr_allowed | bigint |  | 피홈런 |
| era | numeric |  | 평균자책점 = 자책점 × 27 / 아웃카운트 |
| whip | numeric |  | 이닝당 출루 허용 = (피안타 + 볼넷) × 3 / 아웃카운트 |

## statcast — MLB 투구 데이터 (업체 A)

### statcast.games

한 행: MLB 경기 하나  
출처: Baseball Savant CSV · 만드는 단계: load_a

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_pk** | integer | ✓ | MLB 경기 번호 |
| game_date | date | ✓ | 경기 날짜. 구장 현지 기준 |
| home_team | text | ✓ | 홈 팀 약자 |
| away_team | text | ✓ | 원정 팀 약자 |

### statcast.loaded_days

한 행: 적재한 날짜 하나. 해시가 같으면 다시 넣지 않는다  
출처: 원본 파일 · 만드는 단계: load_a

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 경기 날짜. 구장 현지 기준 |
| sha256 | text | ✓ | 적재한 원본 내용의 해시 |
| source_rows | integer | ✓ | 원본 행 수. 적재 행 + 격리 행과 같다 |
| loaded_rows | integer | ✓ | 적재한 행 수 |
| quarantined | integer | ✓ | 격리한 행 수 |
| checks | jsonb | ✓ | 규칙별 [검사 수, 실패 수] |
| loaded_at | timestamp with time zone | ✓ | 적재한 시각 |
| rules | text |  | 처리할 때 쓴 변환·검사 규칙의 해시. 지금 규칙과 다르면 다시 처리할 대상이다 |

### statcast.pitches

한 행: 투구 하나. 시즌 단위 파티션  
출처: Baseball Savant CSV · 만드는 단계: load_a

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 경기 날짜. 구장 현지 기준 |
| **game_pk** | integer | ✓ | MLB 경기 번호 |
| pitcher | integer | ✓ | 투수의 MLB 선수 번호 |
| batter | integer | ✓ | 타자의 MLB 선수 번호 |
| on_1b | integer |  | 1루 주자의 선수 번호. 없으면 비어 있다 |
| on_2b | integer |  | 2루 주자의 선수 번호. 없으면 비어 있다 |
| on_3b | integer |  | 3루 주자의 선수 번호. 없으면 비어 있다 |
| release_speed | real |  | 구속(mph) |
| effective_speed | real |  | 익스텐션을 반영한 체감 구속(mph) |
| release_extension | real |  | 투수판에서 공을 놓은 곳까지 앞으로 나온 거리(ft) |
| release_pos_x | real |  | 공을 놓은 가로 위치(ft). 포수가 보는 방향 |
| release_pos_z | real |  | 공을 놓은 높이(ft) |
| pfx_x | real |  | 가로 움직임(ft). 포수가 보는 방향 |
| pfx_z | real |  | 세로 움직임(ft). 회전이 없는 공과 비교 |
| plate_x | real |  | 홈플레이트를 지난 가로 위치(ft). 가운데가 0, 포수가 보는 방향 |
| plate_z | real |  | 홈플레이트를 지난 높이(ft) |
| sz_top | real |  | 그 타자의 스트라이크존 위쪽 높이(ft) |
| sz_bot | real |  | 그 타자의 스트라이크존 아래쪽 높이(ft) |
| arm_angle | real |  | 팔 각도(도) |
| launch_speed | real |  | 타구 속도(mph) |
| launch_angle | real |  | 타구 각도(도) |
| bat_speed | real |  | 배트 속도(mph) |
| swing_length | real |  | 스윙 길이(ft) |
| xwoba | real |  | 타구 속도와 각도로 계산한 기대 wOBA. 원본 열은 estimated_woba_using_speedangle |
| woba_value | real |  | 타석 결과의 wOBA 값 |
| delta_run_exp | real |  | 이 투구로 바뀐 기대 득점 |
| **at_bat_number** | smallint | ✓ | 경기 안의 타석 순번 |
| **pitch_number** | smallint | ✓ | 타석 안의 투구 순번 |
| inning | smallint | ✓ | 이닝 |
| outs_when_up | smallint | ✓ | 투구 전 아웃카운트 |
| balls | smallint | ✓ | 투구 전 볼 |
| strikes | smallint | ✓ | 투구 전 스트라이크 |
| release_spin_rate | smallint |  | 회전수(rpm) |
| spin_axis | smallint |  | 회전축 방향(도, 0~360) |
| zone | smallint |  | 공이 지난 구역 번호. 1~9는 존 안, 11~14는 존 밖 |
| hit_distance_sc | smallint |  | 타구 거리(ft) |
| woba_denom | smallint |  | wOBA 계산에 들어가는 타석이면 1 |
| home_score | smallint |  | 투구 전 홈 팀 점수 |
| away_score | smallint |  | 투구 전 원정 팀 점수 |
| is_top | boolean | ✓ | 초 공격이면 true |
| stand | text | ✓ | 타석 방향. L 왼쪽, R 오른쪽 |
| p_throws | text | ✓ | 던지는 손. L 왼손, R 오른손 |
| pitch_type | text |  | 구종 약자. 측정되지 않으면 비어 있다 |
| type | text | ✓ | 투구 결과. B 볼, S 스트라이크, X 인플레이 |
| description | text | ✓ | 투구 결과 설명 |
| events | text |  | 타석의 마지막 투구일 때 타석 결과 |
| bb_type | text |  | 타구 종류 |

### statcast.players

한 행: MLB 선수 한 명  
출처: Baseball Savant CSV · 만드는 단계: load_a

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **mlbam_id** | integer | ✓ | MLB 선수 번호 |
| name | text |  | 이름(성, 이름). 원본에 투수 이름만 있어 타자로만 나온 선수는 비어 있다 |

### statcast.v_plate_appearances (뷰)

한 행: 타석 하나. 시작할 때, 마지막 공, 다음 타석의 상황  
출처: statcast.pitches · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| season | integer |  | 시즌(연도) |
| game_pk | integer |  | MLB 경기 번호 |
| at_bat_number | smallint |  | 경기 안 타석 순번 |
| inning | smallint |  | 이닝 |
| is_top | boolean |  | 초 공격이면 true |
| pitches | integer |  | 타석의 투구 수 |
| start_bases | integer |  | 첫 공 때의 주자. 1루 1 + 2루 2 + 3루 4 |
| start_outs | integer |  | 첫 공 때의 아웃카운트 |
| start_score | integer |  | 첫 공 때 공격 팀 점수 |
| last_bases | integer |  | 마지막 공 때의 주자. 1루 1 + 2루 2 + 3루 4 |
| last_outs | integer |  | 마지막 공 때의 아웃카운트 |
| last_score | integer |  | 마지막 공 때 공격 팀 점수 |
| next_at_bat | smallint |  | 같은 경기의 다음 타석 순번. 경기의 마지막 타석이면 비어 있다 |
| next_score | integer |  | 다음 타석을 시작할 때 이 공격 팀의 점수. 경기의 마지막 타석이면 비어 있다 |
| next_bases | integer |  | 다음 타석의 주자. 이닝의 공격이 끝났으면 비어 있다 |
| next_outs | integer |  | 다음 타석의 아웃카운트. 이닝의 공격이 끝났으면 비어 있다 |
| events | integer |  | 타석 안에 적힌 결과의 수. 주루 아웃으로 이닝이 끝나면 0 |
| event | text |  | 원본의 타석 결과 |
| result | text |  | 지표에 쓰는 분류. REACH 실책·야수선택 출루, SAC 희생번트, OTHER 계산에서 제외 |
| source_value | numeric |  | 원본의 wOBA 값 |
| source_denom | integer |  | 원본에서 wOBA 분모에 들어가면 1 |

## vendor_b — 업체 B의 합성 데이터와 연결

### vendor_b.pitch_links

한 행: 업체 B 투구와 업체 A 투구의 대응  
출처: vendor_b.pitches, statcast.pitches · 만드는 단계: link_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **session** | text | ✓ | 업체 B의 측정 묶음 번호 |
| **seq** | integer | ✓ | 묶음 안의 순번 |
| game_date | date | ✓ | 경기 날짜. 구장 현지 기준 |
| game_pk | integer |  | MLB 경기 번호 |
| at_bat_number | smallint |  | 이어진 업체 A 투구의 타석 순번 |
| pitch_number | smallint |  | 이어진 업체 A 투구의 타석 안 순번 |
| reason | text |  | 잇지 못한 이유. 이었으면 비어 있다 |

### vendor_b.pitches

한 행: 업체 B가 잰 투구 하나 (합성). 단위를 mph와 ft로 바꾼 값  
출처: 업체 B JSON · 만드는 단계: load_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| game_date | date | ✓ | 경기 날짜. 구장 현지 기준 |
| **session** | text | ✓ | 업체 B의 측정 묶음 번호 |
| **seq** | integer | ✓ | 묶음 안의 순번 |
| device | text | ✓ | 측정한 장비 |
| game_pk | integer | ✓ | MLB 경기 번호 |
| vendor_player_id | text | ✓ | 업체 B의 선수 번호 |
| thrown_at | timestamp with time zone | ✓ | 던진 시각 |
| release_speed | real |  | 구속(mph). 원본은 km/h |
| release_spin_rate | real |  | 회전수(rpm) |
| plate_x | real |  | 홈플레이트를 지난 가로 위치(ft). 원본은 cm |
| plate_z | real |  | 홈플레이트를 지난 높이(ft). 원본은 cm |
| pitch_class | text | ✓ | 업체 B의 구종 분류 |

### vendor_b.player_links

한 행: 업체 B 선수와 MLB 선수의 대응  
출처: vendor_b.players, statcast.players · 만드는 단계: link_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **vendor_player_id** | text | ✓ | 업체 B의 선수 번호 |
| mlbam_id | integer |  | 이어진 MLB 선수 번호. 확인 대기면 비어 있다 |
| status | text | ✓ | auto 자동, confirmed 사람이 확정, review 확인 대기 |
| method | text | ✓ | 이름을 맞춘 방법 |
| candidates | integer[] | ✓ | 후보 선수 번호 |

### vendor_b.players

한 행: 업체 B 선수 명단의 한 명 (합성)  
출처: 업체 B JSON · 만드는 단계: load_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **vendor_player_id** | text | ✓ | 업체 B의 선수 번호 |
| name | text | ✓ | 업체 B가 적은 이름. 표기가 일정하지 않다 |
| throws | text | ✓ | 던지는 손. L 왼손, R 오른손 |
| team | text | ✓ | 팀 약자 |

### vendor_b.v_paired (뷰)

한 행: 두 장비가 함께 잰 투구 하나  
출처: vendor_b.pitch_links · 만드는 단계: 조회할 때 계산

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| game_date | date |  | 경기 날짜. 구장 현지 기준 |
| game_pk | integer |  | MLB 경기 번호 |
| at_bat_number | smallint |  | 이어진 업체 A 투구의 타석 순번 |
| pitch_number | smallint |  | 이어진 업체 A 투구의 타석 안 순번 |
| device | text |  | 측정한 장비 |
| pitcher | integer |  | 투수의 MLB 선수 번호 |
| pitch_type | text |  | 업체 A의 구종 약자 |
| pitch_class | text |  | 업체 B의 구종 분류 |
| speed_a | real |  | 업체 A 구속(mph) |
| speed_b | real |  | 업체 B 구속(mph) |
| speed_gap | real |  | 업체 B − 업체 A 구속(mph) |
| plate_x_a | real |  | 업체 A 가로 위치(ft) |
| plate_x_b | real |  | 업체 B 가로 위치(ft) |
| plate_z_a | real |  | 업체 A 높이(ft) |
| plate_z_b | real |  | 업체 B 높이(ft) |

## mart — 조회용 요약

### mart.pitch_counts

한 행: 투수의 하루 투구를 타석 방향·구종·카운트로 나눈 요약  
출처: statcast.pitches · 만드는 단계: summarize

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 경기 날짜 |
| **pitcher** | integer | ✓ | 투수의 MLB 선수 번호 |
| **stand** | text | ✓ | 타석 방향. L 왼쪽, R 오른쪽 |
| **pitch_type** | text | ✓ | 구종 약자. 측정되지 않았으면 ? |
| **balls** | smallint | ✓ | 투구 전 볼 |
| **strikes** | smallint | ✓ | 투구 전 스트라이크 |
| pitches | integer | ✓ | 투구 수 |
| swings | integer | ✓ | 스윙 수 |
| whiffs | integer | ✓ | 헛스윙 수 |
| speed_n | integer | ✓ | 구속이 측정된 투구 수 |
| speed_sum | double precision | ✓ | 구속의 합(mph). 평균은 speed_sum / speed_n |

### mart.pitcher_games

한 행: 투수의 한 경기 등판 요약  
출처: statcast.pitches, statcast.games · 만드는 단계: summarize

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 경기 날짜 |
| **game_pk** | integer | ✓ | MLB 경기 번호 |
| **pitcher** | integer | ✓ | 투수의 MLB 선수 번호 |
| team | text | ✓ | 팀 약자 |
| is_starter | boolean | ✓ | 그 팀에서 가장 먼저 던졌으면 true |
| pitches | integer | ✓ | 투구 수 |
| batters | integer | ✓ | 상대한 타석 수 |

### mart.reports

한 행: 아침에 만드는 다음 상대 리포트. 다시 처리하면 새 버전이 생긴다  
출처: mart, ops.schedule · 만드는 단계: report

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 이 날짜까지의 기록으로 만들었다 |
| **team** | text | ✓ | 팀 약자 |
| **version** | integer | ✓ | 같은 날짜를 다시 만들면 1씩 늘어난다 |
| next_game | date | ✓ | 다음 경기 날짜 |
| opponent | text | ✓ | 다음 상대 팀 약자 |
| complete | boolean | ✓ | false면 업체 자료가 덜 온 채로 만든 리포트 |
| payload | jsonb | ✓ | 리포트 내용 |

### mart.run_expectancy

한 행: 한 시즌의 주자·아웃 상황 하나. 1~8회  
출처: statcast.v_plate_appearances · 만드는 단계: metrics

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **season** | smallint | ✓ | 시즌(연도) |
| **bases** | smallint | ✓ | 주자. 1루 1 + 2루 2 + 3루 4 |
| **outs** | smallint | ✓ | 아웃카운트 |
| plate_appearances | integer | ✓ | 이 상황에서 시작한 타석 수 |
| runs | integer | ✓ | 그 타석부터 이닝이 끝날 때까지 난 점수의 합. 득점 기대값은 runs / plate_appearances |

### mart.team_woba

한 행: 한 팀의 한 시즌 타격 wOBA  
출처: statcast.v_plate_appearances, mart.woba_weights · 만드는 단계: metrics

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **season** | smallint | ✓ | 시즌(연도) |
| **team** | text | ✓ | 공격 팀 약자 |
| plate_appearances | integer | ✓ | wOBA 분모에 들어간 타석 수 |
| woba | numeric(8,5) | ✓ | 직접 구한 가중치로 계산한 wOBA |
| source_same_rule | numeric(8,5) |  | 원본 값에서 실책·야수선택 출루의 점수를 뺀 wOBA |

### mart.woba_seasons

한 행: 한 시즌의 리그 wOBA와 계산에 쓴 양  
출처: statcast.v_plate_appearances, mart.woba_weights · 만드는 단계: metrics

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **season** | smallint | ✓ | 시즌(연도) |
| pitches | integer | ✓ | 투구 수 |
| plate_appearances | integer | ✓ | 타석 수 |
| used | integer | ✓ | 득점 기대값에 쓴 타석 수. 1~8회 가운데 끝까지 기록된 공격 |
| out_value | numeric(8,5) | ✓ | 아웃의 평균 득점 가치 |
| scale | numeric(8,5) | ✓ | 리그 wOBA를 리그 출루율에 맞추는 배율 |
| woba | numeric(8,5) | ✓ | 리그 wOBA. 정의상 리그 출루율과 같다 |
| source_woba | numeric(8,5) |  | 원본 값으로 구한 리그 wOBA. 실책·야수선택 출루에도 점수를 준다 |
| source_same_rule | numeric(8,5) |  | 원본 값에서 실책·야수선택 출루의 점수를 뺀 리그 wOBA |

### mart.woba_weights

한 행: 한 시즌의 타석 결과 하나와 득점 가치  
출처: statcast.v_plate_appearances, mart.run_expectancy · 만드는 단계: metrics

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **season** | smallint | ✓ | 시즌(연도) |
| **result** | text | ✓ | 타석 결과. BB는 고의4구 제외 |
| plate_appearances | integer | ✓ | 시즌 전체에서 나온 횟수 |
| run_value | numeric(8,5) | ✓ | 득점 가치. 득점 기대값의 변화 + 난 점수의 평균 |
| weight | numeric(8,5) | ✓ | wOBA 가중치 = (득점 가치 − 아웃의 득점 가치) × scale |
| source_weight | numeric(8,5) |  | 원본에 적힌 가중치 |

## ops — 실행·품질·장애 기록

### ops.backups

한 행: 백업 파일 하나와 복구 확인 결과  
출처: 실행 기록 · 만드는 단계: 백업

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **file** | text | ✓ | 백업 파일 이름 |
| clock_at | timestamp with time zone | ✓ | 백업한 가상 시각 |
| bytes | bigint | ✓ | 파일 크기(바이트) |
| dump_seconds | real | ✓ | 백업에 걸린 시간(초) |
| restore_seconds | real |  | 새 DB에 복구하는 데 걸린 시간(초) |
| verified | boolean |  | 복구한 DB가 원본과 같은지. 확인 전에는 비어 있다 |
| detail | jsonb |  | 표별 대조 결과 |

### ops.corrections

한 행: 업체가 고쳐 보냈거나 다시 처리해 바뀐 투구 하나. 지우지 않는다  
출처: statcast.pitches · 만드는 단계: load_a

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **correction_id** | bigint | ✓ | 정정 번호 |
| run_id | integer | ✓ | 적재 실행 번호 |
| game_date | date | ✓ | 처리한 경기 날짜 |
| game_pk | integer | ✓ | MLB 경기 번호 |
| at_bat_number | smallint | ✓ | 경기 안의 타석 순번 |
| pitch_number | smallint | ✓ | 타석 안의 투구 순번 |
| op | text | ✓ | update는 값이 바뀜, delete는 투구가 없어짐 |
| changes | jsonb | ✓ | 열마다 [이전 값, 이후 값]. delete면 지운 행 전체 |

### ops.daily_metrics

한 행: 하루의 품질 지표 하나와 평소 범위  
출처: statcast.pitches, vendor_b.pitches · 만드는 단계: check_a, check_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 처리한 경기 날짜 |
| **source** | text | ✓ | 검사한 자료 또는 실행 전 점검 |
| **metric** | text | ✓ | 지표 이름 |
| value | real |  | 그날의 값 |
| low | real |  | 평소 범위의 아래쪽. 비어 있으면 제한 없음 |
| high | real |  | 평소 범위의 위쪽. 비어 있으면 제한 없음 |
| ok | boolean | ✓ | 평소 범위 안이면 true |

### ops.daily_runs

한 행: 하루치 처리 하나  
출처: 실행 기록 · 만드는 단계: 단계 실행기

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 처리한 경기 날짜 |
| status | text | ✓ | waiting, running, success, failed |
| complete | boolean | ✓ | false면 업체 자료가 덜 온 채로 만든 결과 |
| runs | integer | ✓ | 이 날짜를 실행한 횟수 |
| clock_started_at | timestamp with time zone |  | 시작한 가상 시각 |
| clock_finished_at | timestamp with time zone |  | 끝난 가상 시각 |
| clock_retry_at | timestamp with time zone |  | 다음에 다시 시도할 가상 시각 |

### ops.incidents

한 행: 장애 하나  
출처: 실행 기록 · 만드는 단계: 단계 실행기

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **incident_id** | integer | ✓ | 장애 번호 |
| game_date | date | ✓ | 처리한 경기 날짜 |
| kind | text | ✓ | 장애 종류 |
| detected_by | text | ✓ | 무엇으로 알아냈는지 |
| detail | text | ✓ | 무슨 일이 있었는지 |
| impact | text | ✓ | 데이터와 리포트에 준 영향 |
| action | text |  | 해결한 방법. 해결 전에는 비어 있다 |
| clock_detected_at | timestamp with time zone | ✓ | 알아낸 가상 시각 |
| clock_resolved_at | timestamp with time zone |  | 해결한 가상 시각. 해결 전에는 비어 있다 |

### ops.load_runs

한 행: 적재 실행 한 번  
출처: 실행 기록 · 만드는 단계: 모든 적재

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **run_id** | integer | ✓ | 적재 실행 번호 |
| pipeline | text | ✓ | 적재 종류 |
| started_at | timestamp with time zone | ✓ | 시작 시각 |
| finished_at | timestamp with time zone |  | 끝난 시각 |
| status | text | ✓ | running, success, failed |
| changes | jsonb |  | 추가·변경·삭제한 행 수 |
| error | text |  | 실패했을 때의 오류 내용 |

### ops.quality_results

한 행: 적재 한 번의 규칙별 검사 결과  
출처: 실행 기록 · 만드는 단계: 모든 적재

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **run_id** | integer | ✓ | 적재 실행 번호 |
| **dataset** | text | ✓ | 검사한 자료 이름 |
| **rule** | text | ✓ | 규칙 이름 |
| severity | text | ✓ | error는 격리, warn은 적재하고 건수만 남김 |
| checked | bigint | ✓ | 검사한 수 |
| failed | bigint | ✓ | 걸린 수 |

### ops.quarantine

한 행: 오류 규칙에 걸려 넣지 않은 원본 행 하나  
출처: 원본 파일 · 만드는 단계: 모든 적재

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **quarantine_id** | bigint | ✓ | 격리 번호 |
| run_id | integer | ✓ | 적재 실행 번호 |
| dataset | text | ✓ | 검사한 자료 이름 |
| rules | text[] | ✓ | 걸린 규칙 이름 |
| source | text | ✓ | 원본 파일과 위치 |
| payload | jsonb | ✓ | 원본 행의 내용 |

### ops.received_files

한 행: 업체에서 받은 파일 하나  
출처: 업체 A·B 파일 · 만드는 단계: collect_a, collect_b

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **source** | text | ✓ | 자료를 보낸 곳 |
| **game_date** | date | ✓ | 처리한 경기 날짜 |
| **delivery** | integer | ✓ | 업체가 그날 자료를 보낸 순번 |
| **sha256** | text | ✓ | 파일 내용의 해시 |
| rows | integer | ✓ | 파일의 행 수 |
| status | text | ✓ | accepted, duplicate(같은 내용), rejected(형식이 맞지 않음) |
| clock_received_at | timestamp with time zone | ✓ | 받은 가상 시각 |

### ops.schedule

한 행: 일정에 있는 경기 하나  
출처: 업체 서버의 일정 · 만드는 단계: 실행 준비

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_pk** | integer | ✓ | MLB 경기 번호 |
| game_date | date | ✓ | 처리한 경기 날짜 |
| home_team | text | ✓ | 홈 팀 약자 |
| away_team | text | ✓ | 원정 팀 약자 |
| home_starter | integer |  | 홈 팀 선발 투수의 선수 번호 |
| away_starter | integer |  | 원정 팀 선발 투수의 선수 번호 |

### ops.source_selection

한 행: 팀·시즌마다 고른 KBO 원본  
출처: KBO 기록실 원본 · 만드는 단계: kbo.load

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **run_id** | integer | ✓ | 적재 실행 번호 |
| **dataset** | text | ✓ | 검사한 자료 이름 |
| **season** | smallint | ✓ | 시즌(연도) |
| **team** | text | ✓ | 팀명 |
| chosen | text | ✓ | 고른 원본 |
| rejected | jsonb | ✓ | 제외한 원본과 이유 |

### ops.step_attempts

한 행: 단계를 실행한 한 번. 지우지 않는다  
출처: 실행 기록 · 만드는 단계: 단계 실행기

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **attempt_id** | bigint | ✓ | 시도 번호 |
| game_date | date | ✓ | 처리한 경기 날짜 |
| step | text | ✓ | 단계 이름 |
| status | text | ✓ | 그 시도의 결과 |
| clock_at | timestamp with time zone | ✓ | 실행한 가상 시각 |
| seconds | real | ✓ | 걸린 시간(초). 가상 시간이 아닌 실제 시간 |
| error | text |  | 실패했을 때의 오류 내용 |
| result | jsonb |  | 단계가 남긴 결과 |

### ops.step_runs

한 행: 하루 안의 단계 하나의 현재 상태  
출처: 실행 기록 · 만드는 단계: 단계 실행기

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **game_date** | date | ✓ | 처리한 경기 날짜 |
| **step** | text | ✓ | 단계 이름 |
| position | smallint | ✓ | 단계 순서 |
| status | text | ✓ | waiting, running, success, failed, skipped(할 일이 없음) |
| attempts | integer | ✓ | 실행한 횟수 |
| seconds | real |  | 걸린 시간(초). 가상 시간이 아닌 실제 시간 |
| error | text |  | 실패했을 때의 오류 내용 |
| result | jsonb |  | 단계가 남긴 결과 |

## public — 스키마 변경 이력

### public.schema_migrations

한 행: 적용한 스키마 변경 하나  
출처: sql/migrations · 만드는 단계: migrate

| 열 | 타입 | 필수 | 뜻 |
|---|---|:-:|---|
| **version** | integer | ✓ | 변경 번호 |
| name | text | ✓ | 파일 이름 |
| sha256 | text | ✓ | 적용할 때의 파일 해시. 달라지면 멈춘다 |
| applied_at | timestamp with time zone | ✓ | 적용한 시각 |

굵은 글씨는 기본 키다. 뷰의 열은 필수 여부가 표시되지 않는다.
