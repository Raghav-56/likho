CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    duration_seconds REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    preview_for TEXT REFERENCES runs(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    engine TEXT NOT NULL,
    route_engine TEXT NOT NULL,
    route_quality TEXT NOT NULL,
    route_variant INTEGER NOT NULL DEFAULT 0,
    actual_engine TEXT,
    language TEXT NOT NULL,
    detected_language TEXT,
    script TEXT NOT NULL,
    output_script TEXT,
    quality TEXT NOT NULL,
    urgency TEXT NOT NULL DEFAULT 'hour',
    due_at REAL NOT NULL DEFAULT 0,
    translate INTEGER NOT NULL,
    model_id TEXT,
    model_revision TEXT,
    text TEXT NOT NULL DEFAULT '',
    edited_text TEXT,
    translation TEXT,
    segments TEXT NOT NULL DEFAULT '[]',
    earlier TEXT,
    error TEXT,
    fallback_reason TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    route_attempts INTEGER NOT NULL DEFAULT 0,
    chunks_done INTEGER NOT NULL DEFAULT 0,
    chunks_total INTEGER,
    chunk_plan TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    elapsed_seconds REAL,
    ready_at REAL NOT NULL,
    lease_token TEXT,
    lease_until REAL
);

CREATE INDEX IF NOT EXISTS runs_note ON runs(note_id);
CREATE INDEX IF NOT EXISTS runs_ready ON runs(status, ready_at);
CREATE INDEX IF NOT EXISTS runs_lease ON runs(lease_until) WHERE lease_token IS NOT NULL;

CREATE TABLE IF NOT EXISTS chunks (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY (run_id, chunk_index)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS removals (
    note_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id TEXT NOT NULL,
    kind TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    defaults TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kaggle_usage (
    id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    seconds REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_inbox (
    update_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    note_id TEXT REFERENCES notes(id) ON DELETE SET NULL,
    run_id TEXT REFERENCES runs(id) ON DELETE SET NULL,
    sent INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS worker_lanes (
    lane TEXT PRIMARY KEY,
    seen_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS password_auth (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS signin_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    attempted_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS signin_attempts_time ON signin_attempts(attempted_at);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint TEXT PRIMARY KEY,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    expires_at REAL,
    session_hash TEXT REFERENCES sessions(token_hash) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS push_outbox (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL REFERENCES push_subscriptions(endpoint) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    ready_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    sent_at REAL,
    PRIMARY KEY (run_id, endpoint)
);

CREATE INDEX IF NOT EXISTS push_outbox_ready ON push_outbox(ready_at) WHERE sent_at IS NULL;
