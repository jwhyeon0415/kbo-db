# 성능 측정: real

`python -m kbo_db.bench real`가 만드는 파일이다.

PostgreSQL 17.12 (Docker), shared_buffers=1GB, work_mem=4MB, max_parallel_workers_per_gather=2. 캐시를 채운 뒤 7번 실행한 중앙값.
블록은 8KB 단위로 읽은 양이다.

## 실데이터 2,141,219행

| 쿼리 | 단일 표 | 단일 표 + 인덱스 | 시즌 파티션 | 시즌 파티션 + 인덱스 |
|---|---:|---:|---:|---:|
| Q1 투수 한 명의 한 시즌 구종 요약 | 31.0 ms<br>43,964블록<br>Seq Scan | 0.6 ms<br>191블록<br>Bitmap Heap Scan | 12.5 ms<br>14,798블록<br>Seq Scan | 0.7 ms<br>189블록<br>Bitmap Heap Scan |
| Q2 타자·투수 맞대결 전체 기간 | 28.1 ms<br>43,848블록<br>Seq Scan | 0.2 ms<br>29블록<br>Bitmap Heap Scan | 28.5 ms<br>43,849블록<br>Seq Scan × 3 | 0.2 ms<br>38블록<br>Bitmap Heap Scan × 3 |
| Q3 한 달 리그 전체 구종별 구속 | 33.0 ms<br>43,864블록<br>Seq Scan | 36.2 ms<br>43,864블록<br>Seq Scan | 16.7 ms<br>14,698블록<br>Seq Scan | 16.4 ms<br>14,698블록<br>Seq Scan |
| Q4 한 시즌 리그 전체 구종별 구속 | 62.1 ms<br>43,864블록<br>Seq Scan | 63.7 ms<br>43,864블록<br>Seq Scan | 46.4 ms<br>14,698블록<br>Seq Scan | 47.1 ms<br>14,698블록<br>Seq Scan |
