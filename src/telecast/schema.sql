CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_user_id INTEGER UNIQUE NOT NULL,
    created_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    channel_username TEXT NOT NULL,
    channel_id INTEGER NOT NULL,
    channel_title TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL,
    channel_username TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    cleaned_text TEXT,
    highlight TEXT,
    narrated_text TEXT,
    llm_status TEXT NOT NULL DEFAULT 'pending',
    llm_model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (channel_id, message_id)
);

CREATE TABLE IF NOT EXISTS tts_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    tts_model TEXT NOT NULL,
    voice TEXT NOT NULL,
    audio_format TEXT NOT NULL,
    telegram_file_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (post_id, tts_model, voice, audio_format),
    FOREIGN KEY (post_id) REFERENCES posts (id)
);

CREATE TABLE IF NOT EXISTS collector_state (
    channel_id INTEGER PRIMARY KEY,
    last_message_id INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    posts_collected INTEGER NOT NULL DEFAULT 0,
    llm_total INTEGER NOT NULL DEFAULT 0,
    llm_ok INTEGER NOT NULL DEFAULT 0,
    llm_failed INTEGER NOT NULL DEFAULT 0,
    tts_prefetched INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS digest_audio_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mode TEXT NOT NULL,
    digest_hash TEXT NOT NULL,
    tts_model TEXT NOT NULL,
    voice TEXT NOT NULL,
    audio_format TEXT NOT NULL,
    telegram_file_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, mode, digest_hash, tts_model, voice, audio_format),
    FOREIGN KEY (user_id) REFERENCES users (id)
);
