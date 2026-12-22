# ERD

열 전체는 [`sql/schema/`](../sql/schema)에 있고, 여기에는 키와 대표 열만 적는다.

## kbo — KBO 시즌 기록

```mermaid
erDiagram
    franchises ||--o{ teams : "이름이 바뀌어도 같은 구단"
    teams ||--o{ team_seasons : ""
    team_seasons ||--o{ player_seasons : ""
    players ||--o{ player_seasons : ""
    player_seasons ||--o| batting : ""
    player_seasons ||--o| pitching : ""
    player_seasons ||--o{ fielding : "포지션마다 한 행"
    player_seasons ||--o| baserunning : ""

    franchises {
        smallint franchise_id PK
        text name UK
    }
    teams {
        smallint team_id PK
        smallint franchise_id FK
        text name UK
        smallint first_season
        smallint last_season
    }
    team_seasons {
        smallint season PK
        smallint team_id PK, FK
        smallint regular_rank
        smallint final_rank "원본에 없으면 NULL"
    }
    players {
        int player_id PK
        text name UK
        smallint name_seq UK "같은 이름의 몇 번째 사람"
        text identity_status "clear / review"
    }
    player_seasons {
        int player_season_id PK
        int player_id FK
        smallint season FK, UK
        smallint team_id FK, UK
        text player_name UK
        smallint homonym_no UK "같은 팀·시즌 동명이인 번호"
    }
    batting {
        int player_season_id PK, FK
        smallint pa
        smallint ab
        smallint hits
        smallint tb "생성 열"
    }
    pitching {
        int player_season_id PK, FK
        smallint outs "이닝 × 3"
        smallint er
        smallint wins
    }
    fielding {
        int player_season_id PK, FK
        text position PK
        smallint outs
        smallint errors
    }
    baserunning {
        int player_season_id PK, FK
        smallint sb
        smallint cs
        smallint sb_attempts "생성 열"
    }
```

## ops — 적재 이력과 품질

```mermaid
erDiagram
    load_runs ||--o{ quality_results : "규칙별 검사·실패 수"
    load_runs ||--o{ quarantine : "적재하지 않은 행"
    load_runs ||--o{ source_selection : "팀·시즌마다 고른 원본"

    load_runs {
        int run_id PK
        text pipeline
        text status "running / success / failed"
        jsonb changes "표별 추가·변경·삭제"
    }
    quality_results {
        int run_id PK, FK
        text dataset PK
        text rule PK
        text severity "error / warn"
        bigint checked
        bigint failed
    }
    quarantine {
        bigint quarantine_id PK
        int run_id FK
        text_array rules
        text source "파일[시트]#행"
        jsonb payload
    }
    source_selection {
        int run_id PK, FK
        text dataset PK
        smallint season PK
        text team PK
        text chosen
        jsonb rejected
    }
```
