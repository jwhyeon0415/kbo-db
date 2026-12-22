DROP SCHEMA mart CASCADE;
DROP SCHEMA vendor_b CASCADE;
DROP TABLE ops.backups, ops.schedule, ops.received_files, ops.corrections, ops.daily_metrics, ops.incidents,
    ops.step_attempts, ops.step_runs, ops.daily_runs;
DELETE FROM ops.load_runs WHERE pipeline = 'vendor_b';
ALTER TABLE ops.load_runs DROP CONSTRAINT load_runs_pipeline_check;
ALTER TABLE ops.load_runs ADD CONSTRAINT load_runs_pipeline_check CHECK (pipeline IN ('kbo', 'statcast'));
