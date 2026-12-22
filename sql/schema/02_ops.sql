-- 적재 이력과 품질 결과. 기록 표와 달리 실행할 때마다 쌓인다.
CREATE SCHEMA IF NOT EXISTS ops;

CREATE TABLE IF NOT EXISTS ops.load_runs (
    run_id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pipeline    text        NOT NULL CHECK (pipeline IN ('kbo', 'statcast')),
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status      text        NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'success', 'failed')),
    changes     jsonb,      -- 표별 추가·변경·삭제 행 수
    error       text
);

CREATE TABLE IF NOT EXISTS ops.quality_results (
    run_id   integer NOT NULL REFERENCES ops.load_runs ON DELETE CASCADE,
    dataset  text    NOT NULL,
    rule     text    NOT NULL,
    severity text    NOT NULL CHECK (severity IN ('error', 'warn')),
    checked  bigint  NOT NULL,
    failed   bigint  NOT NULL CHECK (failed BETWEEN 0 AND checked),
    PRIMARY KEY (run_id, dataset, rule)
);

-- error 규칙에 걸려 적재하지 않은 행. 원본 위치와 이유를 남긴다.
CREATE TABLE IF NOT EXISTS ops.quarantine (
    quarantine_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id   integer NOT NULL REFERENCES ops.load_runs ON DELETE CASCADE,
    dataset  text    NOT NULL,
    rules    text[]  NOT NULL,
    source   text    NOT NULL,
    payload  jsonb   NOT NULL
);
CREATE INDEX IF NOT EXISTS quarantine_run_idx ON ops.quarantine (run_id);

-- 팀·시즌마다 어느 원본을 골랐는지
CREATE TABLE IF NOT EXISTS ops.source_selection (
    run_id   integer  NOT NULL REFERENCES ops.load_runs ON DELETE CASCADE,
    dataset  text     NOT NULL,
    season   smallint NOT NULL,
    team     text     NOT NULL,
    chosen   text     NOT NULL,
    rejected jsonb    NOT NULL,   -- {"원본": "제외한 이유"}
    PRIMARY KEY (run_id, dataset, season, team)
);
