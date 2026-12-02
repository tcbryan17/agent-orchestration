-- The run history: one append-only table, one row per Event (docs/decisions/0005).
--
-- Typed columns for what we filter and order by, JSONB for the free-form payload. `cost_usd`
-- is NUMERIC so money stays exact (a float column would change the audit hash). Each run has
-- its own hash chain: `prev_hash` is the previous row's `hash` in the same run (64 zeros for
-- seq 0), so erasing a whole run deletes a complete chain and breaks no other.
CREATE TABLE events (
    run_id     uuid        NOT NULL,
    seq        integer     NOT NULL,
    event_id   uuid        NOT NULL UNIQUE,
    parent_id  uuid,
    ts         timestamptz NOT NULL,
    agent      text        NOT NULL,
    type       text        NOT NULL,
    text       text        NOT NULL,
    payload    jsonb       NOT NULL,
    model      text,
    usage      jsonb,
    cost_usd   numeric,
    latency_ms integer,
    prev_hash  char(64)    NOT NULL,
    hash       char(64)    NOT NULL,
    PRIMARY KEY (run_id, seq)
);

-- Append-only is enforced by the database, not by our code. Run these once as the owner role
-- (see docs/deployment.md), replacing the placeholder role names:
--
--   -- the role the API connects as: can add and read rows, nothing else
--   GRANT SELECT, INSERT ON events TO app_role;
--
--   -- a separate role for the retention job (scripts/purge_runs.py): can also delete
--   GRANT SELECT, DELETE ON events TO retention_role;
--
-- With no UPDATE or DELETE grant, a bug or an injected agent cannot rewrite history, and the
-- hash chain only has to defend against someone with owner access.
