-- Phase 8: proactive tasks (schedules and monitored conditions), their executions and user notifications.
-- Also records, per message, when the user submitted it and which model handled it (History tab).
-- Additive only: no existing table, column or row is dropped or rewritten; every new column is nullable.

ALTER TABLE messages ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS model TEXT;

-- Which proactive task (if any) started a workflow, and the permission profile it runs under.
ALTER TABLE workflows ADD COLUMN IF NOT EXISTS origin JSONB;

CREATE TABLE proactive_tasks (
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    kind                    TEXT NOT NULL CHECK (kind IN ('scheduled', 'monitor')),
    instructions            TEXT NOT NULL DEFAULT '',
    mode                    TEXT NOT NULL CHECK (mode IN ('agent', 'workflow', 'notify')),
    schedule                JSONB,
    condition               JSONB,
    check_interval_seconds  INTEGER CHECK (check_interval_seconds IS NULL OR check_interval_seconds >= 60),
    timezone                TEXT NOT NULL DEFAULT 'UTC',
    permissions             JSONB NOT NULL DEFAULT '{}',
    enabled                 BOOLEAN NOT NULL DEFAULT true,
    state                   TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'completed', 'failed')),
    max_runs                INTEGER CHECK (max_runs IS NULL OR max_runs >= 1),
    cooldown_seconds        INTEGER NOT NULL DEFAULT 0 CHECK (cooldown_seconds >= 0),
    max_failures            INTEGER NOT NULL DEFAULT 3 CHECK (max_failures >= 1),
    run_count               INTEGER NOT NULL DEFAULT 0,
    failure_count           INTEGER NOT NULL DEFAULT 0,
    next_run_at             TIMESTAMPTZ,
    last_run_at             TIMESTAMPTZ,
    last_status             TEXT,
    last_error              TEXT,
    last_checked_at         TIMESTAMPTZ,
    last_triggered_at       TIMESTAMPTZ,
    condition_state         JSONB NOT NULL DEFAULT '{}',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (
        (kind = 'scheduled' AND schedule IS NOT NULL)
        OR (kind = 'monitor' AND condition IS NOT NULL AND check_interval_seconds IS NOT NULL)
    )
);
-- The scheduler's only hot query: enabled, active tasks that are due.
CREATE INDEX idx_proactive_tasks_due ON proactive_tasks (next_run_at) WHERE enabled AND state = 'active';
CREATE INDEX idx_proactive_tasks_updated ON proactive_tasks (updated_at DESC);

CREATE TABLE proactive_executions (
    id             BIGSERIAL PRIMARY KEY,
    task_id        TEXT NOT NULL REFERENCES proactive_tasks (id) ON DELETE CASCADE,
    trigger        TEXT NOT NULL CHECK (trigger IN ('schedule', 'condition', 'manual')),
    -- One execution per trigger occurrence (e.g. 'schedule:<due time>'): a trigger can never run twice.
    trigger_key    TEXT NOT NULL,
    scheduled_for  TIMESTAMPTZ,
    status         TEXT NOT NULL CHECK (status IN
                   ('pending', 'running', 'waiting_for_approval', 'completed', 'failed', 'cancelled',
                    'skipped', 'timed_out', 'interrupted')),
    workflow_id    TEXT,
    detail         TEXT,
    result         TEXT,
    error          TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at     TIMESTAMPTZ,
    finished_at    TIMESTAMPTZ,
    duration_ms    INTEGER,
    UNIQUE (task_id, trigger_key)
);
-- At most one unfinished execution per task: the same task can never run concurrently.
CREATE UNIQUE INDEX uq_proactive_one_active_run ON proactive_executions (task_id)
    WHERE status IN ('pending', 'running', 'waiting_for_approval');
CREATE INDEX idx_proactive_exec_task ON proactive_executions (task_id, id DESC);
CREATE INDEX idx_proactive_exec_status ON proactive_executions (status, id DESC);
CREATE INDEX idx_proactive_exec_workflow ON proactive_executions (workflow_id) WHERE workflow_id IS NOT NULL;

CREATE TABLE notifications (
    id            BIGSERIAL PRIMARY KEY,
    kind          TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info', 'success', 'warning', 'error')),
    title         TEXT NOT NULL,
    body          TEXT NOT NULL DEFAULT '',
    task_id       TEXT REFERENCES proactive_tasks (id) ON DELETE SET NULL,
    execution_id  BIGINT REFERENCES proactive_executions (id) ON DELETE SET NULL,
    workflow_id   TEXT,
    -- The same event never produces two notifications.
    dedupe_key    TEXT NOT NULL UNIQUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at TIMESTAMPTZ
);
CREATE INDEX idx_notifications_unread ON notifications (created_at DESC) WHERE acknowledged_at IS NULL;
CREATE INDEX idx_notifications_created ON notifications (created_at DESC);
