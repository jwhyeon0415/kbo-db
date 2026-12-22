# 운영 안내서

매일 확인할 것, 문제가 생겼을 때 볼 순서, 복구 절차. 가상 일정으로 돌린 시나리오에서 확인한 내용이다.

## 구성

| 부분 | 하는 일 | 켜고 끄기 |
|---|---|---|
| `postgres` | DB. 포트 55432 (이 컴퓨터에서만 접속) | `docker compose up -d --wait` / `docker compose stop` |
| `vendor` | 가상 업체 서버 | `docker compose --profile scenario up --build` |
| `runner` | 자동 실행기. 한 시간마다 할 일을 찾는다 | 위와 같음 |

| 역할 | 할 수 있는 일 |
|---|---|
| `kbo_reader` | 읽기만. 조회 API가 쓴다 |
| `kbo_loader` | 읽기와 쓰기. 표 구조는 바꿀 수 없고 정정 이력과 실행 이력은 지울 수 없다 |
| `kbo` (관리자) | 표 구조 변경, 백업, 복구 |

## 하루 일정 (시애틀 시각)

| 시각 | 일 |
|---|---|
| 12:00 | 경기 전 점검: 끝나지 않은 날짜, 연결 수, 디스크, 마지막 백업 |
| 다음 날 03:00 | 수집 → 적재 → 검사 → 업체 B 연결 → 요약 → 리포트 |
| 04:00 | 최근 3일 파일을 다시 받아 바뀐 날짜 찾기 |
| 05:00 | 이때까지 오지 않은 파일은 "늦음"으로 기록 |
| 06:00 | 백업. 최근 7개를 남긴다 |

실패한 날짜는 1시간마다 **실패한 단계부터** 다시 실행한다.

## 매일 아침 확인

1. `GET /daily/runs`: 어제 날짜가 `success`이고 `complete`가 `true`인가?
2. `GET /daily/incidents`: `clock_resolved_at`이 비어 있는 장애가 있나?
3. `GET /daily/player-links?status=review`: 확인을 기다리는 선수가 있나? 맞는 사람을 정했으면
   `python -m kbo_db.daily confirm <업체 번호> <MLBAM 번호>`

## 문제별 대응

먼저 `GET /daily/runs/{날짜}`에서 멈춘 단계와 오류를 본다.

| 증상 | 확인 | 조치 |
|---|---|---|
| `collect_a`가 `waiting` | 업체 공개가 늦은 것 | 기다린다. 도착하면 자동으로 이어진다. 하루가 넘으면 업체에 문의 |
| `load_a` 실패, "필요한 열이 없음" | 업체가 열 이름을 바꿈 | 업체에 확인. 앞으로도 새 이름을 쓴다면 `COLUMNS`(`src/kbo_db/statcast/load.py`)를 고친다. 추측해서 연결하지 않는다 |
| `check_b` 실패, "구속 중앙값" | 오류의 비율이 1.61이면 단위가 바뀐 것 | 업체에 다시 보내 달라고 한다. 업체 A 처리는 계속된다 |
| `complete`가 `false` | 파일이 일부만 옴 | 새 파일이 오면 04:00에 자동으로 채워진다. 그때까지 리포트에 "불완전"이 표시된다 |
| 단계가 `running`에서 멈춤 | 실행기가 죽음 | 실행기를 다시 켠다. 적재는 하루가 한 트랜잭션이라 반쯤 들어간 데이터는 없다 |
| 조회가 느림 | `pg_stat_activity`에서 오래 도는 조회 | API 조회는 5초가 넘으면 스스로 끊긴다 |

## 백업과 복구

```bash
python -m kbo_db.backup      # 백업하고, 새 DB에 복구해 표마다 행 수와 내용 해시를 대조
```

백업 파일은 `data/backup/`에 있다. 복구는 **새 이름의 DB에** 한다. 쓰던 DB를 덮어쓰지 않으므로 잘못 복구해도 되돌릴 수 있다.

```bash
# 1. 새 DB 만들기
docker exec kbo-db-postgres createdb -U kbo -T template0 kbo_restored
# 2. 복구
docker exec -i kbo-db-postgres pg_restore -U kbo -d kbo_restored --exit-on-error < data/backup/<파일 이름>
# 3. 확인: 마지막 적재 날짜와 행 수
docker exec kbo-db-postgres psql -U kbo -d kbo_restored -c \
  "SELECT max(game_date), sum(loaded_rows) FROM statcast.loaded_days"
# 4. 프로그램이 새 DB를 보게 하기
export DATABASE_URL=postgresql://kbo:kbo@localhost:55432/kbo_restored
# 5. 백업 뒤에 들어온 날짜 채우기. 없는 날짜만 적재된다
python -m kbo_db.statcast.load
```

이 순서대로 연습한 결과(2026-12-22, 전체 DB 435만 행, 백업 파일 127MB): 복구 14초, 백업 뒤에 들어온 하루 채우기 2초. 채운 뒤의 투구 214만 행은 원본과 해시까지 같았다. 연습용 DB는 `docker exec kbo-db-postgres dropdb -U kbo kbo_restored`로 지운다.


새 서버에 복구할 때는 역할이 먼저 있어야 한다. `python -m kbo_db.migrate`를 빈 DB에 한 번 실행하면 만들어진다.

## 스키마 바꾸기

1. `sql/migrations/`에 다음 번호로 `0005_이름.sql`과 되돌리는 `0005_이름.down.sql`을 만든다. 적용한 파일은 고치지 않는다.
2. `pytest tests/test_migrate.py`: 빈 DB와 쓰던 DB가 같은 구조가 되는지, 되돌려지는지 확인한다.
3. 백업한 뒤 `python -m kbo_db.migrate`. 문제가 있으면 `python -m kbo_db.migrate --to 4`로 되돌린다.

## 지난 날짜 다시 처리

검사 규칙이나 변환(`src/kbo_db/statcast/load.py`의 `COLUMNS`, `ERROR_RULES`, `WARN_RULES`)을 바꾸면, 원본이 그대로라 평소 적재는 지난 날짜를 건너뛴다. 새 규칙을 지난 날짜에도 적용하려면 다시 처리한다. 표에 드러나지 않는 변환을 바꿨다면 같은 파일의 `VERSION`을 올린다.

```bash
python -m kbo_db.statcast.reprocess                                              # 옛 규칙으로 처리한 날짜가 며칠인지
python -m kbo_db.statcast.reprocess --from 2026-09-01 --to 2026-09-30 --dry-run  # 바뀔 투구 수 미리 보기
python -m kbo_db.statcast.reprocess --from 2026-09-01 --to 2026-09-30 --run
```

처리하는 동안에도 조회할 수 있고, 멈추면 다시 실행해 남은 날짜부터 이어 간다. 투구가 빠지거나 늘어난 날짜는 업체 B 연결도 다시 해야 한다. 지운 투구는 `ops.corrections`에서 되찾을 수 있다. [처리하는 동안의 조회 측정](../reports/reprocess.md)
