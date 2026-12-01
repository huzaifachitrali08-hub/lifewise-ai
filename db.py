import hashlib
import os
import hmac
import re
import secrets
import threading
from pathlib import Path


def _supabase_db_url():
    """Read the server-side Supabase PostgreSQL URL without exposing it to users."""
    value = os.getenv("SUPABASE_DB_URL") or os.getenv("DATABASE_URL")
    if value:
        return value
    try:
        import streamlit as st
        return st.secrets.get("SUPABASE_DB_URL") or st.secrets.get("DATABASE_URL")
    except Exception:
        return None


class _PGCursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self._inserted_id = None
    @property
    def lastrowid(self):
        if self._inserted_id is None:
            row = self._cursor.fetchone()
            self._inserted_id = row["id"] if row else None
        return self._inserted_id
    @property
    def rowcount(self): return self._cursor.rowcount
    def fetchone(self): return self._cursor.fetchone()
    def fetchall(self): return self._cursor.fetchall()


class _PGConnection:
    """Small DB-API adapter backed by a pooled PostgreSQL connection."""
    _ID_INSERT_TABLES = {"users", "user_memories", "user_goals", "goal_actions", "goal_problems", "goal_evidence"}
    def __init__(self, pool_or_raw):
        self.pool = pool_or_raw if hasattr(pool_or_raw, "connection") else None
        self.raw = pool_or_raw if self.pool is None else None
        self._connection_context = None

    def __enter__(self):
        if self.pool is not None:
            self._connection_context = self.pool.connection()
            self.raw = self._connection_context.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._connection_context is not None:
            return self._connection_context.__exit__(exc_type, exc, tb)
        if self.raw is not None and hasattr(self.raw, "__exit__"):
            return self.raw.__exit__(exc_type, exc, tb)
        return False
    def execute(self, sql, params=()):
        query = sql.replace("?", "%s")
        query = re.sub(r"\s+COLLATE\s+NOCASE", "", query, flags=re.I)
        query = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", query, flags=re.I)
        if re.match(r"\s*INSERT\s+INTO", query, flags=re.I) and re.search(r"INSERT\s+INTO\s+(users|user_memories|user_goals|goal_actions|goal_problems|goal_evidence)\b", query, flags=re.I) and "RETURNING" not in query.upper():
            query = query.rstrip().rstrip(";") + " RETURNING id"
        if re.match(r"\s*INSERT\s+INTO", query, flags=re.I) and "OR IGNORE" not in query.upper() and sql.lstrip().upper().startswith("INSERT OR IGNORE"):
            query += " ON CONFLICT DO NOTHING"
        elif sql.lstrip().upper().startswith("INSERT OR IGNORE"):
            query = query.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        return _PGCursor(self.raw.execute(query, params))
    def executemany(self, sql, params):
        query = sql.replace("?", "%s")
        query = re.sub(r"\s+COLLATE\s+NOCASE", "", query, flags=re.I)
        # psycopg 3 exposes executemany() on Cursor, not Connection.
        # Keep the raw-executemany fallback for lightweight DB-API test doubles.
        cursor_factory = getattr(self.raw, "cursor", None)
        cursor = cursor_factory() if callable(cursor_factory) else self.raw
        cursor.executemany(query, params)
        return _PGCursor(cursor)

PBKDF2_ITERATIONS = 310_000


_PG_POOL = None
_PG_POOL_URL_FINGERPRINT = None
_PG_POOL_LOCK = threading.Lock()


def _get_postgres_pool(database_url):
    """Create/reuse a small pool, rebuilding it if the configured DB URL changes."""
    global _PG_POOL, _PG_POOL_URL_FINGERPRINT
    fingerprint = hashlib.sha256(database_url.encode("utf-8")).hexdigest()
    with _PG_POOL_LOCK:
        if _PG_POOL is not None and _PG_POOL_URL_FINGERPRINT != fingerprint:
            # Never log the URL. Closing the previous pool prevents stale .env or
            # Streamlit-secret configuration from silently pointing at another DB.
            _PG_POOL.close()
            _PG_POOL = None
        if _PG_POOL is None:
            try:
                from psycopg.rows import dict_row
                from psycopg_pool import ConnectionPool
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL pooling dependencies are missing. Install requirements.txt."
                ) from exc
            _PG_POOL = ConnectionPool(
                conninfo=database_url,
                min_size=1,
                max_size=5,
                timeout=10,
                kwargs={
                    "row_factory": dict_row,
                    "connect_timeout": 15,
                    "sslmode": "require",
                    "prepare_threshold": None,
                },
                open=True,
            )
            _PG_POOL_URL_FINGERPRINT = fingerprint
    return _PG_POOL


def connect():
    """Return a pooled PostgreSQL connection. LIFEWISE AI is PostgreSQL-only."""
    database_url = _supabase_db_url()
    if not database_url:
        raise RuntimeError(
            "Supabase PostgreSQL is not configured. Set SUPABASE_DB_URL "
            "or DATABASE_URL in your environment or Streamlit secrets."
        )
    return _PGConnection(_get_postgres_pool(database_url))


def init_db():
    """Apply the idempotent PostgreSQL schema; no SQLite fallback is supported."""
    schema_path = Path(__file__).with_name("supabase_schema.sql")
    if not schema_path.exists():
        raise RuntimeError("supabase_schema.sql is missing from the deployment package.")

    # The shipped schema contains ordinary DDL statements and no procedural
    # function bodies, so semicolon splitting is safe for this project schema.
    schema_sql = schema_path.read_text(encoding="utf-8")
    schema_sql = re.sub(r"(?m)^\s*--.*?$", "", schema_sql)
    statements = [part.strip() for part in schema_sql.split(";") if part.strip()]
    with connect() as conn:
        for statement in statements:
            conn.execute(statement)


def _hash_password(password, salt_hex=None):
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return digest.hex(), salt.hex()


def _valid_email(email):
    email = email.strip()
    return len(email) <= 254 and re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+", email
    ) is not None


def _verify_password(password, stored_hash, stored_salt):
    """Verify the current PBKDF2-SHA256 format without leaking comparison details."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    if isinstance(stored_salt, memoryview):
        stored_salt = stored_salt.tobytes()
    if isinstance(stored_salt, bytes):
        stored_salt = stored_salt.decode("ascii", errors="strict")
    if not isinstance(stored_salt, str):
        return False
    try:
        candidate_hash, _ = _hash_password(password, stored_salt)
    except (ValueError, TypeError, UnicodeError):
        return False
    return hmac.compare_digest(candidate_hash, stored_hash.strip().lower())


def register_user(email, password):
    email = (email or "").strip().lower()
    if not _valid_email(email):
        return False, "Please enter a valid email address.", None
    if not isinstance(password, str) or len(password) < 8:
        return False, "Password must contain at least 8 characters.", None
    password_hash, salt = _hash_password(password)
    try:
        # User and profile are created in one PostgreSQL transaction. Explicit
        # RETURNING avoids relying on a driver-specific lastrowid implementation.
        with connect() as conn:
            inserted = conn.execute(
                """INSERT INTO users
                   (username, email, password_hash, password_salt)
                   VALUES (?, ?, ?, ?) RETURNING id""",
                (email, email, password_hash, salt)
            ).fetchone()
            if not inserted or inserted.get("id") is None:
                raise RuntimeError("PostgreSQL did not return the new account ID.")
            user_id = int(inserted["id"])
            conn.execute(
                "INSERT INTO user_profiles(user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                (user_id,)
            )
            # Verify the exact row before commit. This catches schema/driver
            # mismatches at account creation rather than producing a broken login.
            saved = conn.execute(
                "SELECT id, email, password_hash, password_salt FROM users WHERE id=?",
                (user_id,)
            ).fetchone()
            profile = conn.execute(
                "SELECT user_id FROM user_profiles WHERE user_id=?", (user_id,)
            ).fetchone()
            if not saved or not profile or not _verify_password(
                password, saved["password_hash"], saved["password_salt"]
            ):
                raise RuntimeError(
                    "Account verification failed before commit. No account was confirmed."
                )
        return True, "Account created and verified successfully.", {
            "id": user_id, "email": email, "username": email
        }
    except Exception as exc:
        try:
            import psycopg
            integrity_error = isinstance(exc, psycopg.IntegrityError)
        except ImportError:
            integrity_error = False
        if integrity_error:
            return False, "This email address is already registered. Please log in.", None
        raise


def authenticate_user(email, password):
    email = (email or "").strip().lower()
    if not email or not isinstance(password, str) or not password:
        return None
    with connect() as conn:
        row = conn.execute(
            """SELECT id, username, email, password_hash, password_salt
               FROM users
               WHERE LOWER(NULLIF(BTRIM(email), '')) = LOWER(?)
                  OR LOWER(username) = LOWER(?)
               LIMIT 1""",
            (email, email)
        ).fetchone()
    if not row or not _verify_password(
        password, row.get("password_hash"), row.get("password_salt")
    ):
        return None
    # Older PostgreSQL accounts may be missing a profile row if an earlier
    # registration was interrupted. Repair only this dependent row after a
    # successful password check; never alter the account or password record.
    with connect() as conn:
        conn.execute(
            "INSERT INTO user_profiles(user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
            (int(row["id"]),)
        )
    return {
        "id": int(row["id"]),
        "email": row.get("email") or row["username"],
        "username": row.get("email") or row["username"]
    }


# PROFILE
def get_profile(user_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM user_profiles WHERE user_id=?", (user_id,)
        ).fetchone()
        return dict(row) if row else {}


def save_profile(user_id, name, education, interests, skills, preferences,
                 age=None, gender="", location=""):
    """Save profile details; age, gender and location are optional."""
    age_value = int(age) if age not in (None, "", 0, "0") else None
    if age_value is not None and not 13 <= age_value <= 120:
        raise ValueError("Please enter an age between 13 and 120, or leave it blank.")
    with connect() as conn:
        conn.execute("""
            INSERT INTO user_profiles
                (user_id, name, education, interests, skills, preferences, age, gender, location)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                name=excluded.name, education=excluded.education,
                interests=excluded.interests, skills=excluded.skills,
                preferences=excluded.preferences, age=excluded.age,
                gender=excluded.gender, location=excluded.location
        """, (
            user_id, name.strip(), education.strip(), interests.strip(),
            skills.strip(), preferences.strip(), age_value,
            (gender or "").strip(), (location or "").strip()
        ))


def save_profile_photo(user_id, photo_bytes):
    """Save or clear a user's profile image in their own profile row."""
    with connect() as conn:
        conn.execute(
            "UPDATE user_profiles SET profile_photo=? WHERE user_id=?",
            (photo_bytes, user_id)
        )


def save_community_visibility(user_id, visible):
    with connect() as conn:
        conn.execute(
            "UPDATE user_profiles SET community_visible=? WHERE user_id=?",
            (int(bool(visible)), user_id)
        )


def list_public_users(query="", exclude_user_id=None, limit=50):
    """Return discoverable profile fields only; never expose email or private data."""
    sql = """
        SELECT u.id, p.name, p.education, p.interests, p.skills, p.age,
               p.gender, p.location, p.profile_photo
        FROM users u JOIN user_profiles p ON p.user_id=u.id
        WHERE p.community_visible=1
    """
    params = []
    if exclude_user_id is not None:
        sql += " AND u.id<>?"
        params.append(exclude_user_id)
    if query and query.strip():
        term = f"%{query.strip()}%"
        sql += " AND (p.name ILIKE ? OR p.interests ILIKE ? OR p.education ILIKE ? OR p.location ILIKE ?)"
        params.extend([term, term, term, term])
    sql += " ORDER BY p.name LIMIT ?"
    params.append(int(limit))
    with connect() as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def get_public_user(user_id):
    """Fetch one opted-in member profile without scanning the directory."""
    with connect() as conn:
        row = conn.execute(
            """SELECT u.id, p.name, p.education, p.interests, p.skills, p.age,
                      p.gender, p.location, p.profile_photo
               FROM users u JOIN user_profiles p ON p.user_id=u.id
               WHERE u.id=? AND p.community_visible=1""",
            (int(user_id),)
        ).fetchone()
        return dict(row) if row else None


def send_direct_message(sender_id, recipient_id, content, attachment=None):
    content = str(content).strip()
    if not content and attachment is None:
        raise ValueError("Write a message or attach a file.")
    if len(content) > 4000:
        raise ValueError("Message must be 4,000 characters or fewer.")
    if int(sender_id) == int(recipient_id):
        raise ValueError("You cannot message your own account.")
    with connect() as conn:
        recipient = conn.execute("SELECT id FROM users WHERE id=?", (recipient_id,)).fetchone()
        if not recipient:
            raise ValueError("This user account could not be found.")
        conn.execute(
            """INSERT INTO direct_messages
               (sender_id, recipient_id, content, attachment_name, attachment_mime, attachment_size, attachment_data)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (sender_id, recipient_id, content,
             attachment.get("name") if attachment else None,
             attachment.get("mime") if attachment else None,
             attachment.get("size") if attachment else None,
             attachment.get("data") if attachment else None)
        )


def get_direct_messages(user_id, other_user_id, limit=100):
    """Only the two participants can retrieve this private conversation."""
    with connect() as conn:
        rows = conn.execute("""
            SELECT m.id, m.sender_id, m.recipient_id, m.content, m.created_at,
                   m.read_at, m.attachment_name, m.attachment_mime,
                   m.attachment_size, p.name AS sender_name,
                   p.profile_photo AS sender_photo
            FROM direct_messages m
            JOIN user_profiles p ON p.user_id=m.sender_id
            WHERE ((m.sender_id=? AND m.recipient_id=?)
                OR (m.sender_id=? AND m.recipient_id=?))
              AND NOT EXISTS (
                SELECT 1 FROM direct_message_hidden h
                WHERE h.message_id=m.id AND h.user_id=?
              )
            ORDER BY m.id DESC LIMIT ?
        """, (user_id, other_user_id, other_user_id, user_id, user_id, int(limit))).fetchall()
        return [dict(row) for row in reversed(rows)]


def get_direct_message_attachment(user_id, other_user_id, message_id):
    """Fetch one attachment only after the caller requests its download."""
    with connect() as conn:
        row = conn.execute(
            """SELECT attachment_name, attachment_mime, attachment_size, attachment_data
               FROM direct_messages
               WHERE id=? AND ((sender_id=? AND recipient_id=?)
                            OR (sender_id=? AND recipient_id=?))""",
            (int(message_id), int(user_id), int(other_user_id),
             int(other_user_id), int(user_id))
        ).fetchone()
        return dict(row) if row else None


def list_conversations(user_id, limit=50):
    """Return compact conversation previews; never load attachment BLOBs here."""
    with connect() as conn:
        rows = conn.execute("""
            WITH pairs AS (
                SELECT DISTINCT recipient_id AS other_id
                FROM direct_messages WHERE sender_id=?
                UNION
                SELECT DISTINCT sender_id AS other_id
                FROM direct_messages WHERE recipient_id=?
            )
            SELECT pair.other_id, p.name, p.profile_photo,
                   latest.content, latest.created_at,
                   (SELECT COUNT(*) FROM direct_messages unread
                    WHERE unread.sender_id=pair.other_id
                      AND unread.recipient_id=? AND unread.read_at IS NULL) AS unread_count
            FROM pairs pair
            JOIN user_profiles p ON p.user_id=pair.other_id
            JOIN LATERAL (
                SELECT m.content, m.created_at, m.id
                FROM direct_messages m
                WHERE ((m.sender_id=? AND m.recipient_id=pair.other_id)
                    OR (m.sender_id=pair.other_id AND m.recipient_id=?))
                  AND NOT EXISTS (
                    SELECT 1 FROM direct_message_hidden h
                    WHERE h.message_id=m.id AND h.user_id=?
                  )
                ORDER BY m.id DESC LIMIT 1
            ) latest ON TRUE
            ORDER BY latest.id DESC LIMIT ?
        """, (user_id, user_id, user_id, user_id, user_id, user_id, int(limit))).fetchall()
        return [dict(row) for row in rows]


def send_community_message(sender_id, content="", image_bytes=None, attachment=None):
    """Publish a post to the shared room. Only opted-in members may post."""
    content = str(content or "").strip()
    if len(content) > 2000:
        raise ValueError("Message must be 2,000 characters or fewer.")
    if not content and image_bytes is None and attachment is None:
        raise ValueError("Write a message or attach a file or picture.")
    with connect() as conn:
        member = conn.execute(
            "SELECT community_visible FROM user_profiles WHERE user_id=?",
            (sender_id,)
        ).fetchone()
        if not member or not member["community_visible"]:
            raise ValueError("Enable Community visibility in your profile before posting.")
        conn.execute(
            """INSERT INTO community_messages
               (sender_id, content, image, attachment_name, attachment_mime, attachment_size, attachment_data)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (sender_id, content, image_bytes,
             attachment.get("name") if attachment else None,
             attachment.get("mime") if attachment else None,
             attachment.get("size") if attachment else None,
             attachment.get("data") if attachment else None)
        )


def list_community_messages(limit=100, viewer_id=None):
    """Return visible posts, excluding messages this viewer hid for themselves."""
    with connect() as conn:
        rows = conn.execute("""
            SELECT m.id, m.sender_id, m.content, m.image, m.created_at,
                   m.attachment_name, m.attachment_mime, m.attachment_size, m.attachment_data,
                   p.name AS sender_name, p.profile_photo
            FROM community_messages m
            JOIN user_profiles p ON p.user_id=m.sender_id
            LEFT JOIN community_message_hidden h
              ON h.message_id=m.id AND h.user_id=?
            WHERE p.community_visible=1 AND h.message_id IS NULL
            ORDER BY m.id DESC LIMIT ?
        """, (viewer_id if viewer_id is not None else -1, int(limit))).fetchall()
        return [dict(row) for row in reversed(rows)]


def delete_own_community_message(user_id, message_id):
    """Delete a community post only when the requesting user authored it."""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM community_messages WHERE id=? AND sender_id=?",
            (int(message_id), int(user_id))
        )
        return cur.rowcount > 0


def hide_community_messages_for_user(user_id):
    """Hide the current community history for this user only; others retain it."""
    with connect() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO community_message_hidden(user_id, message_id)
            SELECT ?, id FROM community_messages
        """, (int(user_id),))


def hide_direct_messages_for_user(user_id, other_user_id):
    """Hide a one-to-one conversation only for the requesting participant."""
    with connect() as conn:
        cursor = conn.execute(
            """INSERT OR IGNORE INTO direct_message_hidden(user_id, message_id)
               SELECT ?, id FROM direct_messages
               WHERE (sender_id=? AND recipient_id=?)
                  OR (sender_id=? AND recipient_id=?)""",
            (int(user_id), int(user_id), int(other_user_id),
             int(other_user_id), int(user_id))
        )
        return cursor.rowcount


def mark_direct_messages_read(user_id, other_user_id):
    with connect() as conn:
        conn.execute("""
            UPDATE direct_messages SET read_at=CURRENT_TIMESTAMP
            WHERE sender_id=? AND recipient_id=? AND read_at IS NULL
        """, (other_user_id, user_id))


def unread_direct_message_count(user_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM direct_messages WHERE recipient_id=? AND read_at IS NULL",
            (user_id,)
        ).fetchone()
        return int(row["n"])


# MEMORIES
def add_memory(user_id, content, category="General", approved=True):
    content = content.strip()
    category = category.strip() or "General"
    if not content:
        raise ValueError("Memory content cannot be empty.")
    with connect() as conn:
        cursor = conn.execute("""
            INSERT INTO user_memories (user_id, content, category, approved)
            VALUES (?, ?, ?, ?)
        """, (user_id, content, category, int(bool(approved))))
        return cursor.lastrowid


def list_memories(user_id, include_pending=True, category=None, query=None, limit=200):
    sql = "SELECT * FROM user_memories WHERE user_id=?"
    params = [user_id]
    if not include_pending:
        sql += " AND approved=1"
    if category and category != "All":
        sql += " AND category=?"
        params.append(category)
    if query and query.strip():
        term = f"%{query.strip()}%"
        sql += " AND (content LIKE ? OR category LIKE ?)"
        params.extend([term, term])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def get_approved_memories(user_id, limit=50):
    with connect() as conn:
        rows = conn.execute("""
            SELECT * FROM user_memories
            WHERE user_id=? AND approved=1 ORDER BY id DESC LIMIT ?
        """, (user_id, int(limit))).fetchall()
        return [dict(r) for r in rows]


def count_approved_memories(user_id):
    """Return the overview count without loading memory text or attachments."""
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM user_memories WHERE user_id=? AND approved=1",
            (user_id,),
        ).fetchone()
        return int(row["total"] if row else 0)


def update_memory(user_id, memory_id, content, category=None, approved=None):
    content = content.strip()
    if not content:
        raise ValueError("Memory content cannot be empty.")
    assignments, params = ["content=?"], [content]
    if category is not None:
        assignments.append("category=?")
        params.append(category.strip() or "General")
    if approved is not None:
        assignments.append("approved=?")
        params.append(int(bool(approved)))
    params.extend([memory_id, user_id])
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE user_memories SET {', '.join(assignments)} WHERE id=? AND user_id=?",
            params
        )
        return cur.rowcount > 0


def delete_memory(user_id, memory_id):
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM user_memories WHERE id=? AND user_id=?",
            (memory_id, user_id)
        )
        return cur.rowcount > 0


# GOALS
def add_goal(user_id, title, area, target_date=None, weekly_hours=5,
             starting_point="Beginner", success_measure="", plan_mode="Manual", assessment_context=""):
    title = title.strip()
    if not title:
        raise ValueError("Goal cannot be empty.")
    weekly_hours = max(1, min(int(weekly_hours), 40))
    with connect() as conn:
        cursor = conn.execute(
            """INSERT INTO user_goals
               (user_id, title, area, target_date, weekly_hours, starting_point,
                success_measure, plan_mode, assessment_context)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, title, area, target_date, weekly_hours, starting_point,
             success_measure.strip(), plan_mode, assessment_context.strip())
        )
        return cursor.lastrowid


def list_goals(user_id):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM user_goals WHERE user_id=? ORDER BY id DESC",
            (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def update_goal_status(user_id, goal_id, status):
    with connect() as conn:
        cur = conn.execute(
            "UPDATE user_goals SET status=? WHERE id=? AND user_id=?",
            (status, goal_id, user_id)
        )
        return cur.rowcount > 0


def delete_goal(user_id, goal_id):
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM user_goals WHERE id=? AND user_id=?",
            (goal_id, user_id)
        )
        return cur.rowcount > 0


# CHAT
def save_message(user_id, role, content):
    if role not in ("user", "assistant"):
        raise ValueError("Invalid message role.")
    with connect() as conn:
        conn.execute(
            "INSERT INTO user_messages(user_id, role, content) VALUES (?, ?, ?)",
            (user_id, role, content)
        )


def recent_messages(user_id, limit=30):
    """Return recent chat messages in chronological order, including timestamps."""
    with connect() as conn:
        rows = conn.execute("""
            SELECT role, content, created_at FROM user_messages
            WHERE user_id=? ORDER BY id DESC LIMIT ?
        """, (user_id, int(limit))).fetchall()
        return [dict(r) for r in reversed(rows)]


def clear_chat(user_id):
    with connect() as conn:
        conn.execute("DELETE FROM user_messages WHERE user_id=?", (user_id,))


# GOAL-TO-ACTION ENGINE
# Every operation is scoped to the signed-in user as well as the goal/action ID.
def add_goal_actions(user_id, goal_id, actions):
    with connect() as conn:
        owned = conn.execute(
            "SELECT id FROM user_goals WHERE id=? AND user_id=?",
            (goal_id, user_id)
        ).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        conn.executemany(
            """INSERT INTO goal_actions
               (user_id, goal_id, phase, title, description, due_date)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(user_id, goal_id, a["phase"], a["title"],
              a.get("description", ""), a.get("due_date")) for a in actions]
        )
        return len(actions)


def list_goal_actions(user_id, goal_id):
    with connect() as conn:
        rows = conn.execute(
            """SELECT * FROM goal_actions
               WHERE user_id=? AND goal_id=?
               ORDER BY CASE WHEN due_date IS NULL THEN 1 ELSE 0 END, due_date, id""",
            (user_id, goal_id)
        ).fetchall()
        return [dict(row) for row in rows]


def update_goal_action_status(user_id, action_id, status):
    """Persist an action transition and verify it before returning success.

    The explicit commit and read-back make the write boundary unambiguous:
    callers only report success after a SELECT sees the requested value.
    Ownership is enforced in the UPDATE itself.
    """
    allowed = ("Pending", "In Progress", "Completed")
    if status not in allowed:
        raise ValueError("Invalid action status.")

    with connect() as conn:
        cur = conn.execute(
            """UPDATE goal_actions
               SET status=?,
                   completed_at=CASE
                       WHEN ?='Completed' THEN COALESCE(completed_at, CURRENT_TIMESTAMP)
                       ELSE NULL
                   END
               WHERE id=? AND user_id=?""",
            (status, status, action_id, user_id)
        )
        if cur.rowcount != 1:
            return False

        saved = conn.execute(
            "SELECT status FROM goal_actions WHERE id=? AND user_id=?",
            (action_id, user_id)
        ).fetchone()
        return bool(saved and saved["status"] == status)


def add_custom_goal_action(user_id, goal_id, title, description="", due_date=None, phase="My actions"):
    title = title.strip()
    if not title:
        raise ValueError("Action title cannot be empty.")
    with connect() as conn:
        owned = conn.execute(
            "SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)
        ).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        cur = conn.execute(
            """INSERT INTO goal_actions
               (user_id, goal_id, phase, title, description, due_date)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, goal_id, phase.strip() or "My actions", title, description.strip(), due_date)
        )
        return cur.lastrowid


def delete_goal_action(user_id, action_id):
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM goal_actions WHERE id=? AND user_id=?", (action_id, user_id)
        )
        return cur.rowcount > 0


# GOAL COACH CHAT — messages are private to the signed-in user and selected goal.
def save_goal_coach_message(user_id, goal_id, role, content):
    if role not in ("user", "assistant"):
        raise ValueError("Invalid message role.")
    content = str(content or "").strip()
    if not content:
        raise ValueError("Message cannot be empty.")
    with connect() as conn:
        owned = conn.execute(
            "SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)
        ).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        conn.execute(
            "INSERT INTO goal_coach_messages(user_id, goal_id, role, content) VALUES (?, ?, ?, ?)",
            (user_id, goal_id, role, content)
        )

def list_goal_coach_messages(user_id, goal_id, limit=30):
    with connect() as conn:
        owned = conn.execute(
            "SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)
        ).fetchone()
        if not owned:
            return []
        rows = conn.execute(
            "SELECT role, content, created_at FROM goal_coach_messages WHERE user_id=? AND goal_id=? ORDER BY id DESC LIMIT ?",
            (user_id, goal_id, int(limit))
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

def clear_goal_coach_messages(user_id, goal_id):
    with connect() as conn:
        conn.execute(
            "DELETE FROM goal_coach_messages WHERE user_id=? AND goal_id=?",
            (user_id, goal_id)
        )


# V20: active goal execution support. All reads and writes are owner-scoped.
def save_goal_checkin(user_id, goal_id, checkin_date, completed_count=0, energy=3,
                      reflection="", blocker="", next_focus=""):
    with connect() as conn:
        owned = conn.execute("SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        conn.execute("""INSERT INTO goal_checkins
            (user_id, goal_id, checkin_date, completed_count, energy, reflection, blocker, next_focus)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, goal_id, checkin_date) DO UPDATE SET
            completed_count=excluded.completed_count, energy=excluded.energy,
            reflection=excluded.reflection, blocker=excluded.blocker, next_focus=excluded.next_focus""",
            (user_id, goal_id, str(checkin_date), max(0, int(completed_count)),
             max(1, min(5, int(energy))), str(reflection)[:4000], str(blocker)[:2000], str(next_focus)[:1000]))
        return True


def list_goal_checkins(user_id, goal_id, limit=30):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM goal_checkins WHERE user_id=? AND goal_id=? ORDER BY checkin_date DESC LIMIT ?",
                            (user_id, goal_id, int(limit))).fetchall()
        return [dict(r) for r in rows]


def add_goal_problem(user_id, goal_id, problem, impact="", solution=""):
    problem = str(problem or "").strip()
    if not problem:
        raise ValueError("Describe the problem first.")
    with connect() as conn:
        owned = conn.execute("SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        cur = conn.execute("INSERT INTO goal_problems(user_id,goal_id,problem,impact,solution) VALUES(?,?,?,?,?)",
                           (user_id, goal_id, problem[:4000], str(impact)[:2000], str(solution)[:8000]))
        return cur.lastrowid


def list_goal_problems(user_id, goal_id, limit=30):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM goal_problems WHERE user_id=? AND goal_id=? ORDER BY id DESC LIMIT ?",
                            (user_id, goal_id, int(limit))).fetchall()
        return [dict(r) for r in rows]


def update_goal_problem_status(user_id, problem_id, status):
    if status not in ("Open", "In progress", "Resolved"):
        raise ValueError("Invalid problem status.")
    with connect() as conn:
        cur = conn.execute("UPDATE goal_problems SET status=?, resolved_at=CASE WHEN ?='Resolved' THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=? AND user_id=?",
                           (status, status, problem_id, user_id))
        return cur.rowcount > 0


def add_goal_evidence(user_id, goal_id, title, description="", action_id=None,
                      file_name=None, mime_type=None, file_data=None):
    title = str(title or "").strip()
    if not title:
        raise ValueError("Evidence title is required.")
    with connect() as conn:
        owned = conn.execute("SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        if action_id is not None:
            action = conn.execute("SELECT id FROM goal_actions WHERE id=? AND goal_id=? AND user_id=?", (action_id, goal_id, user_id)).fetchone()
            if not action:
                raise ValueError("Selected action does not belong to this goal.")
        cur = conn.execute("""INSERT INTO goal_evidence
            (user_id,goal_id,action_id,title,description,file_name,mime_type,file_data)
            VALUES(?,?,?,?,?,?,?,?)""",
            (user_id, goal_id, action_id, title[:200], str(description)[:2000], file_name,
             mime_type, file_data))
        return cur.lastrowid


def list_goal_evidence(user_id, goal_id, limit=50):
    with connect() as conn:
        rows = conn.execute("""SELECT e.id,e.action_id,e.title,e.description,e.file_name,e.mime_type,
            length(e.file_data) AS file_size,e.created_at,a.title AS action_title
            FROM goal_evidence e LEFT JOIN goal_actions a ON a.id=e.action_id
            WHERE e.user_id=? AND e.goal_id=? ORDER BY e.id DESC LIMIT ?""",
            (user_id, goal_id, int(limit))).fetchall()
        return [dict(r) for r in rows]


def get_goal_evidence_file(user_id, evidence_id):
    with connect() as conn:
        row = conn.execute("SELECT file_name,mime_type,file_data FROM goal_evidence WHERE id=? AND user_id=?",
                           (evidence_id, user_id)).fetchone()
        return dict(row) if row else None


def reschedule_pending_goal_actions(user_id, goal_id, start_date, end_date):
    """Spread unfinished actions in order across a new feasible planning window."""
    from datetime import date, timedelta
    start = date.fromisoformat(str(start_date))
    end = date.fromisoformat(str(end_date))
    if end < start:
        raise ValueError("The revised end date must be on or after the start date.")
    with connect() as conn:
        owned = conn.execute("SELECT id FROM user_goals WHERE id=? AND user_id=?", (goal_id, user_id)).fetchone()
        if not owned:
            raise ValueError("Goal not found for this account.")
        rows = conn.execute("SELECT id FROM goal_actions WHERE user_id=? AND goal_id=? AND status!='Completed' ORDER BY CASE WHEN due_date IS NULL THEN 1 ELSE 0 END,due_date,id",
                            (user_id, goal_id)).fetchall()
        if not rows:
            return 0
        span = max(0, (end - start).days)
        total = len(rows)
        for index, row in enumerate(rows, start=1):
            due = start + timedelta(days=round(span * index / total))
            conn.execute("UPDATE goal_actions SET due_date=? WHERE id=? AND user_id=?",
                         (due.isoformat(), row["id"], user_id))
        conn.execute("UPDATE user_goals SET target_date=? WHERE id=? AND user_id=?",
                     (end.isoformat(), goal_id, user_id))
        return total
