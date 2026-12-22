-- 매일 실행에 필요한 표: 실행 상태, 장애, 지표, 업체 B, 요약
ALTER TABLE ops.load_runs DROP CONSTRAINT load_runs_pipeline_check;
ALTER TABLE ops.load_runs ADD CONSTRAINT load_runs_pipeline_check CHECK (pipeline IN ('kbo', 'statcast', 'vendor_b'));

-- 하루치 처리 하나. *_at 가운데 clock_이 붙은 열은 가상 시계의 시각이다.
CREATE TABLE ops.daily_runs (
    game_date       date        PRIMARY KEY,
    status          text        NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'running', 'success', 'failed')),
    complete        boolean     NOT NULL DEFAULT true,   -- false면 업체 자료가 덜 온 채로 만든 결과
    runs            integer     NOT NULL DEFAULT 0,
    clock_started_at  timestamptz,
    clock_finished_at timestamptz,
    clock_retry_at    timestamptz
);

-- 하루 안의 단계별 현재 상태
CREATE TABLE ops.step_runs (
    game_date   date     NOT NULL REFERENCES ops.daily_runs ON DELETE CASCADE,
    step        text     NOT NULL,
    position    smallint NOT NULL,
    status      text     NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'running', 'success', 'failed', 'skipped')),
    attempts    integer  NOT NULL DEFAULT 0,
    seconds     real,
    error       text,
    result      jsonb,
    PRIMARY KEY (game_date, step)
);

-- 단계를 실행할 때마다 한 줄. 재시도와 다시 처리한 기록이 남는다.
CREATE TABLE ops.step_attempts (
    attempt_id  bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    game_date   date        NOT NULL,
    step        text        NOT NULL,
    status      text        NOT NULL,
    clock_at    timestamptz NOT NULL,
    seconds     real        NOT NULL,
    error       text,
    result      jsonb
);
CREATE INDEX step_attempts_day_idx ON ops.step_attempts (game_date, step);

CREATE TABLE ops.incidents (
    incident_id integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    game_date   date        NOT NULL,
    kind        text        NOT NULL,
    detected_by text        NOT NULL,
    detail      text        NOT NULL,
    impact      text        NOT NULL,
    action      text,
    clock_detected_at timestamptz NOT NULL,
    clock_resolved_at timestamptz
);
-- 같은 날 같은 문제는 해결될 때까지 한 건으로 본다
CREATE UNIQUE INDEX incidents_open_idx ON ops.incidents (game_date, kind) WHERE clock_resolved_at IS NULL;

-- 하루의 품질 지표와 평소 범위. 값이 범위를 벗어나면 ok가 false다.
CREATE TABLE ops.daily_metrics (
    game_date date    NOT NULL,
    source    text    NOT NULL,
    metric    text    NOT NULL,
    value     real,
    low       real,
    high      real,
    ok        boolean NOT NULL,
    PRIMARY KEY (game_date, source, metric)
);

-- 업체가 이미 적재한 기록을 고쳐 보냈을 때 바뀐 투구
CREATE TABLE ops.corrections (
    correction_id bigint   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        integer  NOT NULL REFERENCES ops.load_runs ON DELETE CASCADE,
    game_date     date     NOT NULL,
    game_pk       integer  NOT NULL,
    at_bat_number smallint NOT NULL,
    pitch_number  smallint NOT NULL,
    op            text     NOT NULL CHECK (op IN ('update', 'delete')),
    changes       jsonb    NOT NULL   -- {열: [이전 값, 이후 값]}
);
CREATE INDEX corrections_day_idx ON ops.corrections (game_date);

-- 업체에서 받은 파일
CREATE TABLE ops.received_files (
    source      text        NOT NULL,
    game_date   date        NOT NULL,
    delivery    integer     NOT NULL,
    sha256      text        NOT NULL,
    rows        integer     NOT NULL,
    status      text        NOT NULL CHECK (status IN ('accepted', 'duplicate', 'rejected')),
    clock_received_at timestamptz NOT NULL,
    PRIMARY KEY (source, game_date, delivery, sha256)
);

CREATE TABLE ops.schedule (
    game_pk     integer PRIMARY KEY,
    game_date   date    NOT NULL,
    home_team   text    NOT NULL,
    away_team   text    NOT NULL,
    home_starter integer,
    away_starter integer
);
CREATE INDEX schedule_day_idx ON ops.schedule (game_date);

CREATE TABLE ops.backups (
    file            text        PRIMARY KEY,
    clock_at        timestamptz NOT NULL,
    bytes           bigint      NOT NULL,
    dump_seconds    real        NOT NULL,
    restore_seconds real,
    verified        boolean,     -- 복구한 DB가 원본과 같은지. NULL이면 아직 확인하지 않음
    detail          jsonb
);

-- 업체 B: 휴대용 장비 (합성 데이터)
CREATE SCHEMA vendor_b;

CREATE TABLE vendor_b.players (
    vendor_player_id text PRIMARY KEY,
    name     text NOT NULL,
    throws   text NOT NULL CHECK (throws IN ('L', 'R')),
    team     text NOT NULL
);

-- 업체 선수와 우리 선수의 대응. 확실하지 않으면 mlbam_id를 비우고 후보만 남긴다.
CREATE TABLE vendor_b.player_links (
    vendor_player_id text PRIMARY KEY REFERENCES vendor_b.players,
    mlbam_id   integer REFERENCES statcast.players,
    status     text NOT NULL CHECK (status IN ('auto', 'confirmed', 'review')),
    method     text NOT NULL,
    candidates integer[] NOT NULL DEFAULT '{}',
    CHECK ((status = 'review') = (mlbam_id IS NULL))
);

-- 업체 B가 잰 투구 하나. 단위는 표준(mph, ft)으로 바꾼 값이다.
CREATE TABLE vendor_b.pitches (
    game_date   date        NOT NULL,       -- 구장 현지 날짜. 원본은 UTC라 하루 밀릴 수 있다
    session     text        NOT NULL,
    seq         integer     NOT NULL,
    device      text        NOT NULL,
    game_pk     integer     NOT NULL REFERENCES statcast.games,
    vendor_player_id text   NOT NULL REFERENCES vendor_b.players,
    thrown_at   timestamptz NOT NULL,
    release_speed     real,
    release_spin_rate real,
    plate_x     real,
    plate_z     real,
    pitch_class text        NOT NULL,
    PRIMARY KEY (session, seq)
);
CREATE INDEX vendor_b_pitches_day_idx ON vendor_b.pitches (game_date);

-- 업체 B 투구 ↔ 업체 A 투구. 잇지 못하면 이유를 남긴다.
CREATE TABLE vendor_b.pitch_links (
    session text    NOT NULL,
    seq     integer NOT NULL,
    game_date     date NOT NULL,
    game_pk       integer,
    at_bat_number smallint,
    pitch_number  smallint,
    reason  text,
    PRIMARY KEY (session, seq),
    FOREIGN KEY (session, seq) REFERENCES vendor_b.pitches ON DELETE CASCADE,
    CHECK ((game_pk IS NULL) = (reason IS NOT NULL))
);
CREATE UNIQUE INDEX pitch_links_a_idx ON vendor_b.pitch_links (game_date, game_pk, at_bat_number, pitch_number)
    WHERE game_pk IS NOT NULL;

-- 두 장비가 잰 같은 투구
CREATE VIEW vendor_b.v_paired AS
SELECT l.game_date, l.game_pk, l.at_bat_number, l.pitch_number, b.device, a.pitcher, a.pitch_type, b.pitch_class,
       a.release_speed AS speed_a, b.release_speed AS speed_b, b.release_speed - a.release_speed AS speed_gap,
       a.plate_x AS plate_x_a, b.plate_x AS plate_x_b, a.plate_z AS plate_z_a, b.plate_z AS plate_z_b
FROM vendor_b.pitch_links l
JOIN vendor_b.pitches b USING (session, seq)
JOIN statcast.pitches a ON (a.game_date, a.game_pk, a.at_bat_number, a.pitch_number)
                         = (l.game_date, l.game_pk, l.at_bat_number, l.pitch_number);

-- 조회용 요약. 바뀐 날짜만 지우고 다시 만든다.
CREATE SCHEMA mart;

CREATE TABLE mart.pitch_counts (
    game_date  date     NOT NULL,
    pitcher    integer  NOT NULL,
    stand      text     NOT NULL,
    pitch_type text     NOT NULL,   -- 측정되지 않은 투구는 '?'
    balls      smallint NOT NULL,
    strikes    smallint NOT NULL,
    pitches    integer  NOT NULL,
    swings     integer  NOT NULL,
    whiffs     integer  NOT NULL,
    speed_n    integer  NOT NULL,
    speed_sum  double precision NOT NULL,
    PRIMARY KEY (pitcher, game_date, stand, pitch_type, balls, strikes)
);
CREATE INDEX pitch_counts_day_idx ON mart.pitch_counts (game_date);

CREATE TABLE mart.pitcher_games (
    game_date  date     NOT NULL,
    game_pk    integer  NOT NULL,
    pitcher    integer  NOT NULL,
    team       text     NOT NULL,
    is_starter boolean  NOT NULL,
    pitches    integer  NOT NULL,
    batters    integer  NOT NULL,
    PRIMARY KEY (game_date, game_pk, pitcher)
);
CREATE INDEX pitcher_games_team_idx ON mart.pitcher_games (team, game_date);

-- 아침에 만드는 다음 상대 리포트. 다시 처리하면 version이 올라간다.
CREATE TABLE mart.reports (
    game_date     date    NOT NULL,   -- 이 날짜까지의 기록으로 만들었다
    team          text    NOT NULL,
    version       integer NOT NULL,
    next_game     date    NOT NULL,
    opponent      text    NOT NULL,
    complete      boolean NOT NULL,
    payload       jsonb   NOT NULL,
    PRIMARY KEY (game_date, team, version)
);
