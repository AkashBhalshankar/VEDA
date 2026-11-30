"""SQLite schema (VEDA.md section 11). To change it: bump SCHEMA_VERSION and add a step to MIGRATIONS."""

SCHEMA_VERSION = 5

MIGRATIONS = {
    1: """
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS action_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, tool TEXT NOT NULL,
        args_json TEXT, result_json TEXT, undo_json TEXT, status TEXT NOT NULL DEFAULT 'pending');
    CREATE TABLE IF NOT EXISTS notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, text TEXT NOT NULL, tags TEXT);
    CREATE TABLE IF NOT EXISTS todos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, text TEXT NOT NULL,
        due TEXT, done INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, text TEXT NOT NULL,
        remind_at TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, amount REAL NOT NULL,
        category TEXT, note TEXT);
    CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, company TEXT NOT NULL, role TEXT, status TEXT,
        applied_on TEXT, followup_on TEXT, link TEXT, notes TEXT);
    CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, stack TEXT, notes TEXT);
    CREATE TABLE IF NOT EXISTS health_history (
        ts TEXT NOT NULL, cpu REAL, ram REAL, disk REAL, temp REAL, score INTEGER);
    CREATE INDEX IF NOT EXISTS idx_action_log_ts ON action_log(ts);
    CREATE INDEX IF NOT EXISTS idx_health_history_ts ON health_history(ts);
    """,
    2: """
    ALTER TABLE reminders ADD COLUMN repeat TEXT;
    CREATE TABLE IF NOT EXISTS focus_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT NOT NULL, minutes INTEGER NOT NULL,
        completed INTEGER NOT NULL DEFAULT 0);
    CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(done, remind_at);
    """,
    3: """
    CREATE TABLE IF NOT EXISTS journal (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, text TEXT NOT NULL, mood TEXT);
    CREATE TABLE IF NOT EXISTS prep_goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, due TEXT,
        created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS prep_topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id INTEGER NOT NULL REFERENCES prep_goals(id) ON DELETE CASCADE,
        name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'todo', revisions INTEGER NOT NULL DEFAULT 0,
        last_studied TEXT, UNIQUE(goal_id, name));
    CREATE TABLE IF NOT EXISTS prep_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, goal_id INTEGER, topic_id INTEGER,
        minutes INTEGER NOT NULL, note TEXT);
    CREATE INDEX IF NOT EXISTS idx_prep_log_ts ON prep_log(ts);
    CREATE INDEX IF NOT EXISTS idx_expenses_ts ON expenses(ts);
    """,
    4: """
    CREATE TABLE IF NOT EXISTS clipboard (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, text TEXT NOT NULL, sha TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_clipboard_sha ON clipboard(sha);
    """,
    5: """
    CREATE TABLE IF NOT EXISTS conversation (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user_text TEXT NOT NULL, reply TEXT NOT NULL,
        intent TEXT);
    CREATE INDEX IF NOT EXISTS idx_conversation_ts ON conversation(ts);
    """,
}

TABLES = (
    "settings", "action_log", "notes", "todos", "reminders", "expenses", "jobs", "projects", "health_history",
    "focus_sessions", "journal", "prep_goals", "prep_topics", "prep_log",
    "clipboard", "conversation",
)
