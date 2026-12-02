import sqlite3
import asyncio
import logging
from datetime import datetime
from contextlib import closing
from config import DB_PATH, UPLOADS_DIR
from collections.abc import Iterator

logger = logging.getLogger("uvicorn")

def init_db() -> None:
    """Create the tables if they don't exist and insert default app settings."""
    try:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("""
                         CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
                )
                """)
            
            conn.execute("""
                         CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
                )
                """)
            conn.execute("""
                         INSERT OR IGNORE INTO app_settings (key, value) VALUES 
                         ('signups_enabled', '1'),
                         ('max_file_size_mb', '500'),
                         ('max_text_length', '5000'),
                         ('default_ttl_minutes', '120'),
                         ('max_ttl_minutes', '120')
                """)
            
            conn.execute("""
                         CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                type TEXT NOT NULL,
                name TEXT NOT NULL,
                mime_type TEXT,
                stored_path TEXT,
                text_content TEXT, 
                size INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
                )
                """)
            
            conn.execute("""
                         CREATE TABLE IF NOT EXISTS sessions (
                user_id TEXT NOT NULL,
                token_hash TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
                )
                """)
            conn.commit()
            
    except sqlite3.OperationalError:
        logger.exception("Failed to open database")
        raise

def get_db() -> Iterator[sqlite3.Connection]:
    """Open a database connection for one request, then close it."""
    try:
        # (=False) -> allow use across threads (sync dependency, async endpoint); one request per connection 
        with closing(sqlite3.connect(DB_PATH, check_same_thread=False)) as conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.row_factory = sqlite3.Row
            yield conn
            
    except sqlite3.OperationalError:
        logger.exception("Database error")
        raise


    
def select_app_settings(
    conn: sqlite3.Connection
) -> dict[str, int]:
    """Get all app settings as {key: value}, with values converted to int."""
    rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    app_settings = {row["key"]:int(row["value"]) for row in rows}
    return app_settings

def update_app_setting(
    key: str, 
    value: int, 
    conn:sqlite3.Connection
) -> None:
    """Set one app setting's value."""
    conn.execute("UPDATE app_settings SET value = ? WHERE key = ?", [value, key])
    conn.commit()
    
async def cleanup_loop() -> None:
    """Every 30 seconds, delete expired entries, their files and expired sessions."""
    while True:
        try:
            cleanup_expired()
        except Exception:
            logger.exception("Cleanup failed")
        await asyncio.sleep(30)
    
def cleanup_expired() -> None:
    """Delete expired entries (and their files on disk) and expired sessions."""
    now = int(datetime.now().timestamp())
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.row_factory = sqlite3.Row

        # delete expired files from disk
        files = conn.execute(
            "SELECT id FROM entries WHERE type = 'file' AND expires_at <= ?", [now]
        ).fetchall()
        for f in files:
            (UPLOADS_DIR / f["id"]).unlink(missing_ok=True)

        # delete all expired rows
        deleted = conn.execute("DELETE FROM entries WHERE expires_at <= ?", [now])
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", [now])
        conn.commit()

        if deleted.rowcount:
            logger.info(f"Cleanup: {deleted.rowcount} expired entries deleted")


def db_has_users(
    conn: sqlite3.Connection
) -> bool:
    """Return True if at least one user exists (setup is done)."""
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None        

def setup_admin(
    user_id: str, 
    username: str, 
    password_hash: str, 
    role: str, 
    conn: sqlite3.Connection
) -> bool:
    """Create the first admin only if no users exist. Returns False if setup was already done."""
    # insert conditional on check whether a single user exists
    cursor = conn.execute("""
       INSERT INTO users (id, username, password_hash, role)
       SELECT ?, ?, ?, ?
       WHERE NOT EXISTS (SELECT 1 FROM users)
    """, [user_id, username, password_hash, role])
    conn.commit()
    return cursor.rowcount == 1

def update_password_hash(
    user_id: str,
    password_hash: str,
    conn: sqlite3.Connection
) -> None:
    """Replace a user's password hash in the database."""
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        [password_hash, user_id],
    )
    conn.commit()
    
def insert_user(
    user_id: str, 
    username: str, 
    password_hash: str, 
    role: str, 
    conn: sqlite3.Connection
) -> None:
    """Create a user. Raises sqlite3.IntegrityError if the username is taken."""
    conn.execute(
        "INSERT INTO users (id, username, password_hash, role) VALUES (?, ?, ?, ?)",
        [user_id, username, password_hash, role],
    )
    conn.commit()

def insert_session_to_db(
    user_id: str, 
    token_hash: str, 
    expires_at: int, 
    conn: sqlite3.Connection
) -> None:
    """Save a new session (hashed token and expiry timestamp) for a user."""
    conn.execute("""
       INSERT INTO sessions (user_id, token_hash, expires_at)
       VALUES (?, ?, ?)
    """, [user_id, token_hash, expires_at])
    conn.commit()

def select_user_by_id(
    user_id: str,
    conn: sqlite3.Connection
) -> sqlite3.Row | None:    
    """Get a user's id, username, password_hash and role, or None if not found."""
    return conn.execute("""
       SELECT id, username, password_hash, role
       FROM users
       WHERE id = ?
    """, [user_id]).fetchone()

def select_user_by_username(
    username: str, 
    conn: sqlite3.Connection
) -> sqlite3.Row | None:
    """Get a user's id, password_hash and role by username, or None if not found."""
    return conn.execute("""
       SELECT id, password_hash, role
       FROM users
       WHERE username = ?
    """, [username]).fetchone()
    
def select_session_by_token_hash(
    token_hash: str, 
    now: int, 
    conn: sqlite3.Connection
) -> sqlite3.Row | None:
    """Get an unexpired session's user_id, token_hash and expires_at, or None if missing or expired."""
    return conn.execute("""
       SELECT user_id, token_hash, expires_at
       FROM sessions
       WHERE token_hash = ? AND expires_at > ?
    """, [token_hash, now]).fetchone()
    
def delete_session_by_token_hash(
    token_hash: str, 
    conn: sqlite3.Connection
) -> None:
    """Delete a session (log out)."""
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", [token_hash])
    conn.commit()