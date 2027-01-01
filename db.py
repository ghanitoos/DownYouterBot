"""SQLite storage for LoadingDown: users, global cache, download history.

Design: downloaded files are NOT kept on this machine. Once a file is in a
Telegram cache channel (or sent directly), only its Telegram identifiers
(file_id and/or channel_id+message_id) are stored here, and the local file
is deleted. Repeat requests and the per-user history are served purely
from those identifiers.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Daily download limit resets at midnight in this timezone.
BERLIN = ZoneInfo("Europe/Berlin")


def berlin_day_bounds(now: datetime | None = None) -> tuple[str, str]:
    """UTC ISO bounds [start, end) of the current Europe/Berlin day.

    downloads.created_at is stored as UTC ISO text, so lexicographic
    comparison against these bounds selects exactly that Berlin day.
    """
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(BERLIN)
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return (start_local.astimezone(timezone.utc).isoformat(),
            end_local.astimezone(timezone.utc).isoformat())

def clamp_page(total: int, page: int, page_size: int) -> int:
    """Last valid page index for total items (0 when empty).

    Used after deleting an item so an emptied last page falls back to
    the previous one instead of showing a blank list.
    """
    if total <= 0 or page_size <= 0:
        return 0
    return max(0, min(page, (total - 1) // page_size))


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    first_name  TEXT,
    language    TEXT,
    created_at  TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    blocked_at  TEXT,
    phone       TEXT,
    referred_by INTEGER,
    custom_file_limit INTEGER,
    custom_size_limit_mb INTEGER,
    display_name TEXT,
    bio TEXT,
    videos_public INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS cache (
    media_id       TEXT NOT NULL,
    quality        TEXT NOT NULL,
    kind           TEXT NOT NULL DEFAULT 'video',
    title          TEXT,
    performer      TEXT,
    uploader       TEXT,
    duration       INTEGER,
    source         TEXT,
    upload_date    TEXT,
    caption        TEXT,
    source_url     TEXT,
    file_id        TEXT,
    channel_id     INTEGER,
    channel_msg_id INTEGER,
    size_bytes     INTEGER,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    PRIMARY KEY (media_id, quality)
);
CREATE TABLE IF NOT EXISTS downloads (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(user_id),
    media_id       TEXT NOT NULL,
    kind           TEXT NOT NULL DEFAULT 'video',
    quality        TEXT NOT NULL,
    title          TEXT,
    performer      TEXT,
    uploader       TEXT,
    duration       INTEGER,
    source         TEXT,
    upload_date    TEXT,
    source_url     TEXT,
    file_id        TEXT,
    channel_id     INTEGER,
    channel_msg_id INTEGER,
    size_bytes     INTEGER,
    created_at     TEXT NOT NULL,
    deleted_at     TEXT,
    origin         TEXT NOT NULL DEFAULT 'download',
    shared_from    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_downloads_user_date
    ON downloads(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_downloads_media ON downloads(media_id);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id            INTEGER NOT NULL,
    channel_id          TEXT NOT NULL,
    channel_title       TEXT,
    channel_url         TEXT,
    kind                TEXT NOT NULL DEFAULT 'video',
    quality             INTEGER NOT NULL DEFAULT 720,
    last_video_id       TEXT,
    last_video_title    TEXT,
    last_video_published TEXT,
    fail_video_id       TEXT,
    fail_count          INTEGER NOT NULL DEFAULT 0,
    last_checked_at     TEXT,
    created_at          TEXT NOT NULL,
    UNIQUE(admin_id, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_admin
    ON subscriptions(admin_id);
CREATE TABLE IF NOT EXISTS shares (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id             INTEGER NOT NULL,
    recipient_id          INTEGER NOT NULL,
    download_id           INTEGER,
    recipient_download_id INTEGER,
    created_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shares_sender_date
    ON shares(sender_id, created_at DESC);
CREATE TABLE IF NOT EXISTS likes (
    user_id    INTEGER NOT NULL,
    media_id   TEXT NOT NULL,
    quality    TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,
    vote       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, media_id, quality)
);
CREATE INDEX IF NOT EXISTS idx_likes_media
    ON likes(media_id, quality, active);
CREATE TABLE IF NOT EXISTS video_views (
    media_id TEXT NOT NULL,
    quality  TEXT NOT NULL,
    views    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (media_id, quality)
);
CREATE TABLE IF NOT EXISTS video_view_events (
    user_id        INTEGER NOT NULL,
    media_id       TEXT NOT NULL,
    quality        TEXT NOT NULL,
    last_viewed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, media_id, quality)
);
CREATE TABLE IF NOT EXISTS like_notifications (
    user_id    INTEGER NOT NULL,
    media_id   TEXT NOT NULL,
    quality    TEXT NOT NULL,
    owner_id   INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, media_id, quality, owner_id)
);
CREATE TABLE IF NOT EXISTS contact_links (
    user_a     INTEGER NOT NULL,
    user_b     INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_a, user_b),
    CHECK (user_a < user_b)
);
CREATE INDEX IF NOT EXISTS idx_contact_links_b
    ON contact_links(user_b);
CREATE TABLE IF NOT EXISTS removed_contacts (
    user_a     INTEGER NOT NULL,
    user_b     INTEGER NOT NULL,
    removed_by INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_a, user_b),
    CHECK (user_a < user_b)
);
CREATE INDEX IF NOT EXISTS idx_removed_contacts_b
    ON removed_contacts(user_b);
CREATE TABLE IF NOT EXISTS contact_requests (
    requester_id INTEGER NOT NULL,
    target_id    INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (requester_id, target_id)
);
CREATE INDEX IF NOT EXISTS idx_contact_requests_target
    ON contact_requests(target_id, status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _kind_of(quality: str) -> str:
    return "audio" if str(quality).startswith("audio") else "video"


class Database:
    """Thread-safe SQLite wrapper (bot handlers + worker threads)."""

    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self.db_path = data_dir / "bot.db"
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            self._migrate_columns()
            self._conn.commit()

    # Columns added after the first release; ALTER only when missing so
    # existing databases upgrade in place without losing history.
    _EXTRA_COLUMNS = {
        "users": {"phone": "TEXT", "blocked_at": "TEXT",
                  "referred_by": "INTEGER",
                  "custom_file_limit": "INTEGER",
                  "custom_size_limit_mb": "INTEGER",
                  "display_name": "TEXT", "bio": "TEXT",
                  "videos_public": "INTEGER NOT NULL DEFAULT 1"},
        "cache": {"uploader": "TEXT", "duration": "INTEGER",
                  "source": "TEXT", "upload_date": "TEXT",
                  "size_bytes": "INTEGER"},
        "downloads": {"performer": "TEXT", "uploader": "TEXT",
                      "duration": "INTEGER", "source": "TEXT",
                      "upload_date": "TEXT", "deleted_at": "TEXT",
                      "size_bytes": "INTEGER",
                      "origin": "TEXT NOT NULL DEFAULT 'download'",
                      "shared_from": "INTEGER"},
        # vote: 1 = like, -1 = dislike, 0 = no vote. Older rows only
        # had `active` (1 = liked); _migrate_columns backfills vote.
        "likes": {"vote": "INTEGER NOT NULL DEFAULT 0"},
    }

    def _migrate_columns(self) -> None:
        for table, columns in self._EXTRA_COLUMNS.items():
            existing = {row[1] for row in
                        self._conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in columns.items():
                if name not in existing:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        # Keep vote/active in sync for rows written before `vote`
        # existed: an old active=1 row is a like. Idempotent.
        self._conn.execute(
            "UPDATE likes SET vote=1 WHERE active=1 AND vote=0")
        self._conn.execute(
            "UPDATE likes SET vote=0 WHERE active=0 AND vote=1")

    # -- users ------------------------------------------------------------
    def upsert_user(self, user_id: int, username: str | None = None,
                    first_name: str | None = None,
                    language: str | None = None) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users(user_id, username, first_name, language,
                                  created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = COALESCE(excluded.username, users.username),
                    first_name = COALESCE(excluded.first_name, users.first_name),
                    language = COALESCE(excluded.language, users.language),
                    last_seen_at = excluded.last_seen_at
                """,
                (user_id, username, first_name, language, now, now),
            )
            self._conn.commit()

    def get_user(self, user_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE user_id=?", (user_id,)
            ).fetchone()
        return dict(row) if row else None

    def register_user(self, user_id: int, username: str | None = None,
                      first_name: str | None = None,
                      language: str | None = None) -> str | None:
        """Record a private-chat contact; report noteworthy transitions.

        Returns "new" the first time a user is ever seen, "returned" when
        a user who had blocked the bot contacts it again, else None.
        This is what drives the one-time admin notifications, so repeat
        /start presses by a known user return None.
        """
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT blocked_at FROM users WHERE user_id=?", (user_id,)
            ).fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO users(user_id, username, first_name, language,
                                      created_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, username, first_name, language, now, now),
                )
                self._conn.commit()
                return "new"
            was_blocked = row[0] is not None
            self._conn.execute(
                """
                UPDATE users SET
                    username = COALESCE(?, username),
                    first_name = COALESCE(?, first_name),
                    language = COALESCE(?, language),
                    last_seen_at = ?,
                    blocked_at = NULL
                WHERE user_id = ?
                """,
                (username, first_name, language, now, user_id),
            )
            self._conn.commit()
            return "returned" if was_blocked else None

    def set_blocked(self, user_id: int, blocked: bool,
                    username: str | None = None,
                    first_name: str | None = None) -> str | None:
        """Record a block/unblock transition from my_chat_member.

        Returns "blocked" / "returned" only on an actual change, so
        duplicate updates never re-notify the admins. A user who was
        never recorded (e.g. they blocked the bot before this feature
        existed) is inserted, and the transition is still reported.
        """
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT blocked_at FROM users WHERE user_id=?", (user_id,)
            ).fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO users(user_id, username, first_name,
                                      created_at, last_seen_at, blocked_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, username, first_name, now, now,
                     now if blocked else None),
                )
                self._conn.commit()
                return "blocked" if blocked else "returned"
            was_blocked = row[0] is not None
            if blocked == was_blocked:
                return None
            self._conn.execute(
                """
                UPDATE users SET
                    username = COALESCE(?, username),
                    first_name = COALESCE(?, first_name),
                    last_seen_at = ?,
                    blocked_at = ?
                WHERE user_id = ?
                """,
                (username, first_name, now, now if blocked else None,
                 user_id),
            )
            self._conn.commit()
            return "blocked" if blocked else "returned"

    def set_phone(self, user_id: int, phone: str,
                  username: str | None = None,
                  first_name: str | None = None) -> None:
        """Store a phone number the user shared via request_contact."""
        self.upsert_user(user_id, username=username, first_name=first_name)
        with self._lock:
            self._conn.execute(
                "UPDATE users SET phone=? WHERE user_id=?", (phone, user_id))
            self._conn.commit()

    def get_phone(self, user_id: int) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT phone FROM users WHERE user_id=?", (user_id,)
            ).fetchone()
        return row[0] if row and row[0] else None

    # -- referrals ----------------------------------------------------------
    def set_referrer(self, user_id: int, referrer_id: int) -> bool:
        """Record who invited a user, once only.

        Ignored for self-referrals, unknown referrers, and users who
        already have a referrer recorded.
        """
        if not referrer_id or referrer_id == user_id:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT referred_by FROM users WHERE user_id=?",
                (user_id,)).fetchone()
            if row is None or row[0] is not None:
                return False
            exists = self._conn.execute(
                "SELECT 1 FROM users WHERE user_id=?",
                (referrer_id,)).fetchone()
            if not exists:
                return False
            cur = self._conn.execute(
                "UPDATE users SET referred_by=? "
                "WHERE user_id=? AND referred_by IS NULL",
                (referrer_id, user_id))
            if cur.rowcount > 0:
                a, b = sorted((user_id, referrer_id))
                self._conn.execute(
                    "DELETE FROM removed_contacts "
                    "WHERE user_a=? AND user_b=?", (a, b))
            self._conn.commit()
            return cur.rowcount > 0

    def referral_count(self, user_id: int) -> int:
        with self._lock:
            return int(self._conn.execute(
                "SELECT COUNT(*) FROM users WHERE referred_by=?",
                (user_id,)).fetchone()[0])

    # -- per-user custom daily limits (set by an admin) ---------------------
    # NULL means "no custom limit" (base + referral bonus applies);
    # -1 means unlimited for that dimension; otherwise the value is the
    # exact daily cap (files, or megabytes) replacing base + bonus.
    def get_custom_limits(self, user_id: int) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT custom_file_limit, custom_size_limit_mb "
                "FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            return {"custom_file_limit": None,
                    "custom_size_limit_mb": None}
        return {"custom_file_limit": row[0],
                "custom_size_limit_mb": row[1]}

    def set_custom_file_limit(self, user_id: int,
                              value: int | None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET custom_file_limit=? WHERE user_id=?",
                (value, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def set_custom_size_limit_mb(self, user_id: int,
                                 value: int | None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET custom_size_limit_mb=? WHERE user_id=?",
                (value, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_custom_limits(self, user_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET custom_file_limit=NULL, "
                "custom_size_limit_mb=NULL WHERE user_id=?", (user_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # -- editable profile (display name, bio) ----------------------------
    # display_name/bio are NULL until the user sets them; the Telegram
    # first_name is the default display name. (The legacy videos_public
    # column is kept for compatibility but no longer has any effect:
    # contacts always see each other's video lists.)
    def set_display_name(self, user_id: int,
                         value: str | None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET display_name=? WHERE user_id=?",
                (value, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def set_bio(self, user_id: int, value: str | None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET bio=? WHERE user_id=?",
                (value, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def set_videos_public(self, user_id: int, public: bool) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET videos_public=? WHERE user_id=?",
                (1 if public else 0, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    # -- contacts ----------------------------------------------------------
    # A user's contacts are the people they invited, the person who
    # invited them, and anyone linked explicitly in contact_links
    # (an existing user who opened someone's invite link, or a contact
    # added by @username / numeric id). Sharing works both ways.
    # Removing a contact records the pair in removed_contacts, which
    # overrides both referral and explicit links in both directions
    # without touching referred_by (referral counts/rewards stay).
    # Re-adding (invite link or manual add) clears the removal.
    # Users who blocked the bot are excluded; phone numbers are never
    # exposed here.
    def list_contacts(self, user_id: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT u.user_id, u.username, u.first_name, u.language,
                       u.display_name, u.bio, u.videos_public, u.created_at,
                       CASE WHEN u.referred_by = ? THEN 'invited'
                            WHEN u.user_id = (SELECT referred_by FROM users
                                              WHERE user_id = ?)
                                THEN 'inviter'
                            ELSE 'linked' END AS relation
                FROM users u
                WHERE u.user_id != ?
                  AND u.blocked_at IS NULL
                  AND (u.referred_by = ?
                       OR u.user_id = (SELECT referred_by FROM users
                                       WHERE user_id = ?)
                       OR EXISTS (SELECT 1 FROM contact_links c
                                  WHERE (c.user_a = ? AND c.user_b = u.user_id)
                                     OR (c.user_b = ? AND c.user_a = u.user_id)))
                  AND NOT EXISTS (SELECT 1 FROM removed_contacts r
                                  WHERE (r.user_a = ? AND r.user_b = u.user_id)
                                     OR (r.user_b = ? AND r.user_a = u.user_id))
                ORDER BY relation DESC, COALESCE(u.display_name, u.first_name), u.username, u.user_id
                """, (user_id, user_id, user_id, user_id, user_id,
                      user_id, user_id, user_id, user_id)).fetchall()
        return [dict(r) for r in rows]

    def _is_contact_locked(self, user_id: int, other_id: int) -> bool:
        row = self._conn.execute(
            """
            SELECT 1 FROM users
            WHERE user_id = ? AND blocked_at IS NULL
              AND (referred_by = ?
                   OR user_id = (SELECT referred_by FROM users
                                 WHERE user_id = ?)
                   OR EXISTS (SELECT 1 FROM contact_links c
                              WHERE (c.user_a = ? AND c.user_b = ?)
                                 OR (c.user_a = ? AND c.user_b = ?)))
              AND NOT EXISTS (SELECT 1 FROM removed_contacts r
                              WHERE (r.user_a = ? AND r.user_b = ?)
                                 OR (r.user_a = ? AND r.user_b = ?))
            """, (other_id, user_id, user_id, user_id, other_id,
                  other_id, user_id, user_id, other_id,
                  other_id, user_id)).fetchone()
        return row is not None

    def is_contact(self, user_id: int, other_id: int) -> bool:
        if not other_id or other_id == user_id:
            return False
        with self._lock:
            return self._is_contact_locked(user_id, other_id)

    def link_contacts(self, user_id: int, other_id: int) -> str:
        """Make two existing users contacts of each other.

        Returns 'added', 'exists' (already contacts, via referral or a
        previous link; no duplicate row), 'self', 'not_found' or
        'blocked'. This never touches referred_by, so referral counts
        and rewards only ever grow from genuinely new users.
        """
        if not other_id or other_id == user_id:
            return "self"
        with self._lock:
            rows = {r[0]: r[1] for r in self._conn.execute(
                "SELECT user_id, blocked_at FROM users "
                "WHERE user_id IN (?, ?)", (user_id, other_id))}
            if other_id not in rows or user_id not in rows:
                return "not_found"
            if rows[other_id] is not None:
                return "blocked"
            if self._is_contact_locked(user_id, other_id):
                return "exists"
            a, b = sorted((user_id, other_id))
            # Re-adding after a removal lifts the removal, even when
            # the underlying relationship is the referral itself.
            self._conn.execute(
                "DELETE FROM removed_contacts "
                "WHERE user_a=? AND user_b=?", (a, b))
            self._conn.execute(
                "INSERT OR IGNORE INTO contact_links"
                "(user_a, user_b, created_at) VALUES (?, ?, ?)",
                (a, b, _now()))
            self._conn.commit()
            return "added"

    def remove_contact(self, user_id: int, other_id: int) -> str:
        """Remove a contact in both directions.

        Returns 'removed', 'not_contact', 'self' or 'not_found'.
        The pair is recorded in removed_contacts so referral-based
        contacts are cut too, while referred_by (and therefore the
        referral count and reward) is left untouched. Explicit
        contact_links for the pair are deleted.
        """
        if not other_id or other_id == user_id:
            return "self"
        with self._lock:
            rows = {r[0] for r in self._conn.execute(
                "SELECT user_id FROM users WHERE user_id IN (?, ?)",
                (user_id, other_id))}
            if other_id not in rows or user_id not in rows:
                return "not_found"
            if not self._is_contact_locked(user_id, other_id):
                return "not_contact"
            a, b = sorted((user_id, other_id))
            self._conn.execute(
                "DELETE FROM contact_links "
                "WHERE user_a=? AND user_b=?", (a, b))
            self._conn.execute(
                "INSERT OR REPLACE INTO removed_contacts"
                "(user_a, user_b, removed_by, created_at) "
                "VALUES (?, ?, ?, ?)", (a, b, user_id, _now()))
            self._conn.execute(
                "UPDATE contact_requests SET status='declined', "
                "updated_at=? WHERE status='pending' AND "
                "((requester_id=? AND target_id=?) OR "
                "(requester_id=? AND target_id=?))",
                (_now(), user_id, other_id, other_id, user_id))
            self._conn.commit()
            return "removed"

    # -- contact requests (manual add needs the other side's OK) -------
    def create_contact_request(self, requester_id: int,
                               target_id: int) -> str:
        """Store a pending contact request.

        Returns 'created', 'pending' (already waiting; do not notify
        again), 'exists' (already contacts), 'self', 'not_found' or
        'blocked'. A previously declined request can be sent again.
        """
        if not target_id or target_id == requester_id:
            return "self"
        with self._lock:
            rows = {r[0]: r[1] for r in self._conn.execute(
                "SELECT user_id, blocked_at FROM users "
                "WHERE user_id IN (?, ?)", (requester_id, target_id))}
            if target_id not in rows or requester_id not in rows:
                return "not_found"
            if rows[target_id] is not None:
                return "blocked"
            if self._is_contact_locked(requester_id, target_id):
                return "exists"
            row = self._conn.execute(
                "SELECT status FROM contact_requests "
                "WHERE requester_id=? AND target_id=?",
                (requester_id, target_id)).fetchone()
            if row is not None and row[0] == "pending":
                return "pending"
            now = _now()
            self._conn.execute(
                "INSERT INTO contact_requests"
                "(requester_id, target_id, status, created_at, updated_at) "
                "VALUES (?, ?, 'pending', ?, ?) "
                "ON CONFLICT(requester_id, target_id) DO UPDATE SET "
                "status='pending', created_at=excluded.created_at, "
                "updated_at=excluded.updated_at",
                (requester_id, target_id, now, now))
            self._conn.commit()
            return "created"

    def answer_contact_request(self, requester_id: int, target_id: int,
                               accept: bool) -> str:
        """Answer a pending request; only the target may answer.

        Returns 'accepted' (now contacts), 'declined', 'exists'
        (already contacts) or 'not_pending'.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM contact_requests "
                "WHERE requester_id=? AND target_id=?",
                (requester_id, target_id)).fetchone()
            if row is None or row[0] != "pending":
                return "not_pending"
            now = _now()
            if not accept:
                self._conn.execute(
                    "UPDATE contact_requests SET status='declined', "
                    "updated_at=? WHERE requester_id=? AND target_id=?",
                    (now, requester_id, target_id))
                self._conn.commit()
                return "declined"
            self._conn.execute(
                "UPDATE contact_requests SET status='accepted', "
                "updated_at=? WHERE requester_id=? AND target_id=?",
                (now, requester_id, target_id))
            a, b = sorted((requester_id, target_id))
            self._conn.execute(
                "DELETE FROM removed_contacts "
                "WHERE user_a=? AND user_b=?", (a, b))
            self._conn.execute(
                "INSERT OR IGNORE INTO contact_links"
                "(user_a, user_b, created_at) VALUES (?, ?, ?)",
                (a, b, now))
            # A reverse pending request is moot once they are contacts.
            self._conn.execute(
                "UPDATE contact_requests SET status='accepted', "
                "updated_at=? WHERE requester_id=? AND target_id=? "
                "AND status='pending'", (now, target_id, requester_id))
            self._conn.commit()
            return "accepted"

    def find_user_by_username(self, username: str) -> dict | None:
        """Look up a bot user by @username (case-insensitive)."""
        name = (username or "").strip().lstrip("@")
        if not name:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE lower(username) = lower(?)",
                (name,)).fetchone()
        return dict(row) if row else None

    # -- likes & dislikes --------------------------------------------------
    # A vote belongs to the video itself (media_id + quality), not to
    # one user's history row, so counts are the same in every list and
    # survive the owner deleting the item. Each user has at most one
    # vote per video: vote=1 like, vote=-1 dislike, vote=0 none.
    # `active` is kept in sync (1 only for a like) for older readers.
    # Rows are never deleted, which (with like_notifications) keeps
    # re-likes from re-notifying the owner.
    def toggle_vote(self, user_id: int, media_id: str,
                    quality: int | str,
                    desired: int) -> tuple[int, int, int]:
        """Toggle a like (desired=1) or dislike (desired=-1).

        Tapping the current vote removes it; tapping the other one
        switches. Returns (current_vote, like_count, dislike_count).
        """
        if desired not in (1, -1):
            raise ValueError("desired vote must be 1 or -1")
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT vote FROM likes WHERE user_id=? AND media_id=? "
                "AND quality=?", (user_id, media_id, str(quality))
            ).fetchone()
            current = int(row[0]) if row else 0
            vote = 0 if current == desired else desired
            if row is None:
                self._conn.execute(
                    "INSERT INTO likes(user_id, media_id, quality, "
                    "active, vote, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (user_id, media_id, str(quality),
                     1 if vote == 1 else 0, vote, now, now))
            else:
                self._conn.execute(
                    "UPDATE likes SET active=?, vote=?, updated_at=? "
                    "WHERE user_id=? AND media_id=? AND quality=?",
                    (1 if vote == 1 else 0, vote, now, user_id,
                     media_id, str(quality)))
            self._conn.commit()
            likes, dislikes = self._vote_counts_locked(media_id, quality)
        return vote, likes, dislikes

    def _vote_counts_locked(self, media_id: str,
                            quality: int | str) -> tuple[int, int]:
        row = self._conn.execute(
            "SELECT SUM(vote=1), SUM(vote=-1) FROM likes "
            "WHERE media_id=? AND quality=?",
            (media_id, str(quality))).fetchone()
        return int(row[0] or 0), int(row[1] or 0)

    def toggle_like(self, user_id: int, media_id: str,
                    quality: int | str) -> tuple[bool, int]:
        """Flip a user's like; returns (now_liked, total_likes)."""
        vote, likes, _ = self.toggle_vote(user_id, media_id, quality, 1)
        return vote == 1, likes

    def vote_counts(self, pairs) -> dict:
        """{(media_id, quality): (likes, dislikes)} for the pairs."""
        pairs = {(str(m), str(q)) for m, q in pairs}
        if not pairs:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT media_id, quality, SUM(vote=1), SUM(vote=-1) "
                "FROM likes GROUP BY media_id, quality").fetchall()
        return {(r[0], r[1]): (int(r[2] or 0), int(r[3] or 0))
                for r in rows if (r[0], r[1]) in pairs}

    def like_counts(self, pairs) -> dict:
        """{(media_id, quality): like count} for the given pairs."""
        return {pair: counts[0]
                for pair, counts in self.vote_counts(pairs).items()}

    def user_votes(self, user_id: int, pairs) -> dict:
        """{(media_id, quality): vote} for pairs this user voted on."""
        pairs = {(str(m), str(q)) for m, q in pairs}
        if not pairs:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT media_id, quality, vote FROM likes "
                "WHERE user_id=? AND vote!=0", (user_id,)).fetchall()
        return {(r[0], r[1]): int(r[2]) for r in rows
                if (r[0], r[1]) in pairs}

    def liked_pairs(self, user_id: int, pairs) -> set:
        """Subset of pairs this user currently likes."""
        return {pair for pair, vote
                in self.user_votes(user_id, pairs).items() if vote == 1}

    def total_likes_received(self, owner_id: int) -> int:
        """Likes on the distinct videos in the owner's list.

        Dislikes are not subtracted; they are shown separately.
        """
        with self._lock:
            return int(self._conn.execute(
                """
                SELECT COUNT(*) FROM likes l
                WHERE l.vote=1 AND EXISTS (
                    SELECT 1 FROM downloads d
                    WHERE d.user_id=? AND d.deleted_at IS NULL
                      AND d.media_id=l.media_id AND d.quality=l.quality)
                """, (owner_id,)).fetchone()[0])

    def claim_like_notification(self, user_id: int, media_id: str,
                                quality: int | str,
                                owner_id: int) -> bool:
        """True only the first time this liker/video/owner is notified."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO like_notifications"
                "(user_id, media_id, quality, owner_id, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, media_id, str(quality), owner_id, _now()))
            self._conn.commit()
            return cur.rowcount > 0

    # -- video views -------------------------------------------------------
    # Views belong to the video itself (media_id + quality), like
    # votes. One viewer counts at most once per video per hour, so
    # repeated taps / page refreshes do not inflate the counter; the
    # owner is excluded by the caller.
    def record_view(self, user_id: int, media_id: str,
                    quality: int | str,
                    window_seconds: int = 3600) -> int:
        """Count a view unless this user viewed it within the window.

        Returns the total view count after this call.
        """
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT last_viewed_at FROM video_view_events "
                "WHERE user_id=? AND media_id=? AND quality=?",
                (user_id, media_id, str(quality))).fetchone()
            counted = True
            if row is not None:
                try:
                    last = datetime.fromisoformat(row[0])
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    counted = (now_dt - last).total_seconds() \
                        >= window_seconds
                except ValueError:
                    counted = True
            if counted:
                self._conn.execute(
                    "INSERT INTO video_views(media_id, quality, views) "
                    "VALUES (?, ?, 1) ON CONFLICT(media_id, quality) "
                    "DO UPDATE SET views = views + 1",
                    (media_id, str(quality)))
                self._conn.execute(
                    "INSERT INTO video_view_events(user_id, media_id, "
                    "quality, last_viewed_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(user_id, media_id, quality) "
                    "DO UPDATE SET last_viewed_at = excluded.last_viewed_at",
                    (user_id, media_id, str(quality), now))
                self._conn.commit()
            total = self._conn.execute(
                "SELECT views FROM video_views "
                "WHERE media_id=? AND quality=?",
                (media_id, str(quality))).fetchone()
        return int(total[0]) if total else 0

    def view_counts(self, pairs) -> dict:
        """{(media_id, quality): view count} for the given pairs."""
        pairs = {(str(m), str(q)) for m, q in pairs}
        if not pairs:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT media_id, quality, views FROM video_views"
            ).fetchall()
        return {(r[0], r[1]): int(r[2]) for r in rows
                if (r[0], r[1]) in pairs}

    def has_download(self, user_id: int, media_id: str,
                     quality: int | str) -> bool:
        """Whether the video is already in the user's visible list."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM downloads WHERE user_id=? AND media_id=? "
                "AND quality=? AND deleted_at IS NULL LIMIT 1",
                (user_id, media_id, str(quality))).fetchone()
        return row is not None

    # -- sharing -------------------------------------------------------------
    def record_share(self, sender_id: int, recipient_id: int,
                     download_id: int | None = None,
                     recipient_download_id: int | None = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO shares(sender_id, recipient_id, download_id, "
                "recipient_download_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (sender_id, recipient_id, download_id,
                 recipient_download_id, _now()))
            self._conn.commit()
            return int(cur.lastrowid)

    def count_shares_today(self, sender_id: int,
                           now: datetime | None = None) -> int:
        start, end = berlin_day_bounds(now)
        with self._lock:
            return int(self._conn.execute(
                "SELECT COUNT(*) FROM shares WHERE sender_id=? "
                "AND created_at>=? AND created_at<?",
                (sender_id, start, end)).fetchone()[0])

    # -- global cache (Telegram identifiers only, no local files) ---------
    def cache_get(self, media_id: str, quality: int | str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM cache WHERE media_id=? AND quality=?",
                (media_id, str(quality)),
            ).fetchone()
        return dict(row) if row else None

    def cache_store(self, media_id: str, quality: int | str, *,
                    file_id: str | None = None, caption: str | None = None,
                    channel_msg_id: int | None = None,
                    channel_id: int | None = None,
                    title: str | None = None, performer: str | None = None,
                    source_url: str | None = None,
                    kind: str | None = None,
                    uploader: str | None = None,
                    duration: int | None = None,
                    source: str | None = None,
                    upload_date: str | None = None,
                    size_bytes: int | None = None) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO cache(media_id, quality, kind, title, performer,
                                  uploader, duration, source, upload_date,
                                  caption, source_url, file_id, channel_id,
                                  channel_msg_id, size_bytes,
                                  created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_id, quality) DO UPDATE SET
                    kind = excluded.kind,
                    title = COALESCE(excluded.title, cache.title),
                    performer = COALESCE(excluded.performer, cache.performer),
                    uploader = COALESCE(excluded.uploader, cache.uploader),
                    duration = COALESCE(excluded.duration, cache.duration),
                    source = COALESCE(excluded.source, cache.source),
                    upload_date = COALESCE(excluded.upload_date,
                                           cache.upload_date),
                    caption = COALESCE(excluded.caption, cache.caption),
                    source_url = COALESCE(excluded.source_url, cache.source_url),
                    file_id = COALESCE(excluded.file_id, cache.file_id),
                    channel_id = COALESCE(excluded.channel_id, cache.channel_id),
                    channel_msg_id = COALESCE(excluded.channel_msg_id,
                                              cache.channel_msg_id),
                    size_bytes = COALESCE(excluded.size_bytes,
                                          cache.size_bytes),
                    updated_at = excluded.updated_at
                """,
                (media_id, str(quality), kind or _kind_of(str(quality)),
                 title, performer, uploader, duration, source, upload_date,
                 caption, source_url, file_id, channel_id,
                 channel_msg_id,
                 int(size_bytes) if size_bytes else None, now, now),
            )
            self._conn.commit()

    # -- per-user download history ----------------------------------------
    def record_download(self, user_id: int, media_id: str,
                        quality: int | str, *, kind: str | None = None,
                        title: str | None = None,
                        source_url: str | None = None,
                        file_id: str | None = None,
                        channel_id: int | None = None,
                        channel_msg_id: int | None = None,
                        created_at: str | None = None,
                        performer: str | None = None,
                        uploader: str | None = None,
                        duration: int | None = None,
                        source: str | None = None,
                        upload_date: str | None = None,
                        size_bytes: int | None = None, origin: str = "download",
                        shared_from: int | None = None) -> int:
        self.upsert_user(user_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO downloads(user_id, media_id, kind, quality, title,
                                      performer, uploader, duration, source,
                                      upload_date, source_url, file_id,
                                      channel_id, channel_msg_id, size_bytes,
                                      created_at, origin, shared_from)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, media_id, kind or _kind_of(str(quality)),
                 str(quality), title, performer, uploader, duration, source,
                 upload_date, source_url, file_id, channel_id,
                 channel_msg_id,
                 int(size_bytes) if size_bytes else None,
                 created_at or _now(), origin or "download", shared_from),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_downloads(self, user_id: int, limit: int = 10,
                       offset: int = 0) -> tuple[list[dict], int]:
        with self._lock:
            total = self._conn.execute(
                "SELECT COUNT(*) FROM downloads "
                "WHERE user_id=? AND deleted_at IS NULL", (user_id,)
            ).fetchone()[0]
            rows = self._conn.execute(
                """
                SELECT * FROM downloads
                WHERE user_id=? AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
                """,
                (user_id, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows], int(total)

    def get_download(self, download_id: int, user_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM downloads WHERE id=? AND user_id=? "
                "AND deleted_at IS NULL",
                (download_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def get_download_any(self, download_id: int) -> dict | None:
        """Any user's download row (admin panel only)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM downloads WHERE id=? AND deleted_at IS NULL",
                (download_id,)
            ).fetchone()
        return dict(row) if row else None

    # -- deleting history items (soft delete) -------------------------------
    # Deletion only hides the item from that user's history. The row is
    # kept with deleted_at set so today's deliveries still count toward
    # the daily limit (deleting must not free quota), and the global
    # cache / channel file are never touched.
    def delete_download(self, download_id: int, user_id: int) -> bool:
        """Hide one history item; only its owner can delete it."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE downloads SET deleted_at=? "
                "WHERE id=? AND user_id=? AND deleted_at IS NULL",
                (_now(), download_id, user_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_download_any(self, download_id: int) -> bool:
        """Hide any user's history item (admin panel only)."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE downloads SET deleted_at=? "
                "WHERE id=? AND deleted_at IS NULL",
                (_now(), download_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_all_downloads(self, user_id: int) -> int:
        """Hide a user's whole history; returns how many items were hidden."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE downloads SET deleted_at=? "
                "WHERE user_id=? AND deleted_at IS NULL",
                (_now(), user_id),
            )
            self._conn.commit()
            return int(cur.rowcount)

    # -- daily limit --------------------------------------------------------
    def count_downloads_between(self, user_id: int, start_iso: str,
                                end_iso: str) -> int:
        with self._lock:
            return int(self._conn.execute(
                "SELECT COUNT(*) FROM downloads WHERE user_id=? "
                "AND COALESCE(origin,'download') NOT IN ('share', 'profile') "
                "AND created_at>=? AND created_at<?",
                (user_id, start_iso, end_iso),
            ).fetchone()[0])

    def count_downloads_today(self, user_id: int,
                              now: datetime | None = None) -> int:
        """Deliveries today (Europe/Berlin), cache hits included.

        Soft-deleted history items still count: deleting an item from
        the history must not free today's quota.
        """
        start, end = berlin_day_bounds(now)
        return self.count_downloads_between(user_id, start, end)

    def usage_today(self, user_id: int,
                    now: datetime | None = None) -> dict:
        """Files and bytes delivered today (Berlin); cache hits count,
        soft-deleted items still count, unknown old sizes count as 0."""
        start, end = berlin_day_bounds(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(COALESCE(size_bytes,0)),0) "
                "FROM downloads WHERE user_id=? "
                "AND COALESCE(origin,'download') NOT IN ('share', 'profile') "
                "AND created_at>=? AND created_at<?",
                (user_id, start, end)).fetchone()
        return {"files": int(row[0]), "bytes": int(row[1])}

    @staticmethod
    def _source_bucket(source: str | None) -> str:
        value = (source or "").lower()
        if value in ("youtube", "tiktok", "instagram"):
            return value
        return "others"  # facebook and everything else, per profile layout

    def profile_stats(self, user_id: int,
                      now: datetime | None = None) -> dict:
        """Aggregates for the user profile page.

        Counts every delivery (including items later deleted from the
        history, matching the daily-limit accounting) and buckets sizes
        by source; YouTube is also split into video/audio.
        """
        start, end = berlin_day_bounds(now)
        buckets = ("youtube", "tiktok", "instagram", "others")

        def blank() -> dict:
            return {"files": 0, "bytes": 0,
                    "by_source": {b: 0 for b in buckets},
                    "youtube_video": 0, "youtube_audio": 0}

        today, total = blank(), blank()
        with self._lock:
            rows = self._conn.execute(
                "SELECT created_at, source, kind, "
                "COALESCE(size_bytes,0) AS size_bytes FROM downloads "
                "WHERE user_id=? "
                "AND COALESCE(origin,'download') NOT IN ('share', 'profile')",
                (user_id,)).fetchall()
        for row in rows:
            size = int(row["size_bytes"] or 0)
            bucket = self._source_bucket(row["source"])
            for agg in (total, today) if start <= row["created_at"] < end \
                    else (total,):
                agg["files"] += 1
                agg["bytes"] += size
                agg["by_source"][bucket] += size
                if bucket == "youtube":
                    key = ("youtube_audio" if row["kind"] == "audio"
                           else "youtube_video")
                    agg[key] += size
        return {"today": today, "total": total,
                "referrals": self.referral_count(user_id)}

    # -- runtime settings (admin-adjustable) --------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self._conn.commit()

    def backup_to(self, path: Path) -> Path:
        """Consistent snapshot of the database at ``path``.

        Uses the SQLite backup API under the same lock as every write,
        so the copy is valid even while the bot is running (never a raw
        file copy of a WAL database mid-write).
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(path)
            try:
                self._conn.backup(dest)
            finally:
                dest.close()
        return path

    def _int_setting(self, key: str, default: int) -> int:
        raw = self.get_setting(key)
        try:
            value = int(raw) if raw is not None else default
        except ValueError:
            return default
        return max(0, value)

    def daily_limit(self, default: int = 4) -> int:
        """Legacy alias: the daily file limit."""
        return self.daily_file_limit(default)

    def daily_file_limit(self, default: int = 4) -> int:
        return self._int_setting("daily_file_limit", default)

    def daily_size_limit_mb(self, default: int = 500) -> int:
        return self._int_setting("daily_size_limit_mb", default)

    # -- admin panel ----------------------------------------------------------
    _USER_SORTS = {
        "total": "total_downloads DESC, u.last_seen_at DESC",
        "today": "today_downloads DESC, total_downloads DESC",
        "newest": "u.created_at DESC",
        "active": "u.last_seen_at DESC",
    }

    def list_users(self, sort: str = "total", limit: int = 10,
                   offset: int = 0,
                   now: datetime | None = None) -> tuple[list[dict], int]:
        """Users with total/today download counts, sorted for the panel."""
        start, end = berlin_day_bounds(now)
        order = self._USER_SORTS.get(sort, self._USER_SORTS["total"])
        with self._lock:
            total = int(self._conn.execute(
                "SELECT COUNT(*) FROM users").fetchone()[0])
            rows = self._conn.execute(
                f"""
                SELECT u.*,
                    (SELECT COUNT(*) FROM downloads d
                     WHERE d.user_id = u.user_id
                       AND d.deleted_at IS NULL) AS total_downloads,
                    (SELECT COUNT(*) FROM downloads d
                     WHERE d.user_id = u.user_id
                       AND d.created_at >= ? AND d.created_at < ?)
                        AS today_downloads,
                    (SELECT COALESCE(SUM(COALESCE(d.size_bytes,0)),0)
                     FROM downloads d WHERE d.user_id = u.user_id)
                        AS total_bytes,
                    (SELECT COALESCE(SUM(COALESCE(d.size_bytes,0)),0)
                     FROM downloads d WHERE d.user_id = u.user_id
                       AND d.created_at >= ? AND d.created_at < ?)
                        AS today_bytes,
                    (SELECT COUNT(*) FROM users r
                     WHERE r.referred_by = u.user_id) AS referral_count,
                    (SELECT MAX(d.created_at) FROM downloads d
                     WHERE d.user_id = u.user_id
                       AND d.deleted_at IS NULL) AS last_download_at
                FROM users u
                ORDER BY {order}
                LIMIT ? OFFSET ?
                """,
                (start, end, start, end, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows], total

    def get_user_stats(self, user_id: int,
                       now: datetime | None = None) -> dict | None:
        start, end = berlin_day_bounds(now)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT u.*,
                    (SELECT COUNT(*) FROM downloads d
                     WHERE d.user_id = u.user_id
                       AND d.deleted_at IS NULL) AS total_downloads,
                    (SELECT COUNT(*) FROM downloads d
                     WHERE d.user_id = u.user_id
                       AND d.created_at >= ? AND d.created_at < ?)
                        AS today_downloads,
                    (SELECT COALESCE(SUM(COALESCE(d.size_bytes,0)),0)
                     FROM downloads d WHERE d.user_id = u.user_id)
                        AS total_bytes,
                    (SELECT COALESCE(SUM(COALESCE(d.size_bytes,0)),0)
                     FROM downloads d WHERE d.user_id = u.user_id
                       AND d.created_at >= ? AND d.created_at < ?)
                        AS today_bytes,
                    (SELECT COUNT(*) FROM users r
                     WHERE r.referred_by = u.user_id) AS referral_count
                FROM users u WHERE u.user_id = ?
                """,
                (start, end, start, end, user_id),
            ).fetchone()
        return dict(row) if row else None

    def stats(self, now: datetime | None = None) -> dict:
        start, end = berlin_day_bounds(now)
        with self._lock:
            users = int(self._conn.execute(
                "SELECT COUNT(*) FROM users").fetchone()[0])
            blocked_users = int(self._conn.execute(
                "SELECT COUNT(*) FROM users "
                "WHERE blocked_at IS NOT NULL").fetchone()[0])
            total = int(self._conn.execute(
                "SELECT COUNT(*) FROM downloads").fetchone()[0])
            today = int(self._conn.execute(
                "SELECT COUNT(*) FROM downloads "
                "WHERE created_at>=? AND created_at<?",
                (start, end)).fetchone()[0])
            today_bytes = int(self._conn.execute(
                "SELECT COALESCE(SUM(COALESCE(size_bytes,0)),0) "
                "FROM downloads WHERE created_at>=? AND created_at<?",
                (start, end)).fetchone()[0])
            total_bytes = int(self._conn.execute(
                "SELECT COALESCE(SUM(COALESCE(size_bytes,0)),0) "
                "FROM downloads").fetchone()[0])
            cached = int(self._conn.execute(
                "SELECT COUNT(*) FROM cache").fetchone()[0])
            top_quality = self._conn.execute(
                "SELECT quality, COUNT(*) AS n FROM downloads "
                "GROUP BY quality ORDER BY n DESC LIMIT 1").fetchone()
            top_kind = self._conn.execute(
                "SELECT kind, COUNT(*) AS n FROM downloads "
                "GROUP BY kind ORDER BY n DESC LIMIT 1").fetchone()
        return {
            "users": users,
            "blocked_users": blocked_users,
            "downloads_total": total,
            "downloads_today": today,
            "bytes_today": today_bytes,
            "bytes_total": total_bytes,
            "cache_entries": cached,
            "top_quality": (top_quality["quality"], top_quality["n"])
                           if top_quality else None,
            "top_kind": (top_kind["kind"], top_kind["n"]) if top_kind else None,
        }

    # -- YouTube channel subscriptions (admins only) ------------------------
    # Each admin subscribes to channels independently; new uploads are
    # delivered only to that admin. last_video_id is the newest video
    # already accounted for (set to the channel's latest video at
    # subscribe time, so old videos are never flooded). fail_* tracks
    # consecutive delivery failures for one video so it can be skipped
    # after a few attempts instead of retrying forever.
    def add_subscription(self, admin_id: int, channel_id: str, *,
                         channel_title: str | None = None,
                         channel_url: str | None = None,
                         kind: str = "video", quality: int = 720,
                         last_video_id: str | None = None,
                         last_video_title: str | None = None,
                         last_video_published: str | None = None,
                         ) -> int | None:
        """Create a subscription; None when this admin already has it."""
        now = _now()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO subscriptions(
                    admin_id, channel_id, channel_title, channel_url,
                    kind, quality, last_video_id, last_video_title,
                    last_video_published, last_checked_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (admin_id, channel_id, channel_title, channel_url,
                 kind, int(quality), last_video_id, last_video_title,
                 last_video_published, now, now),
            )
            self._conn.commit()
            return int(cur.lastrowid) if cur.rowcount else None

    def list_subscriptions(self, admin_id: int) -> list[dict]:
        """One admin's subscriptions (never anyone else's)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM subscriptions WHERE admin_id=? "
                "ORDER BY created_at, id", (admin_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_all_subscriptions(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM subscriptions ORDER BY admin_id, created_at, id"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_subscription(self, subscription_id: int,
                         admin_id: int | None = None) -> dict | None:
        with self._lock:
            if admin_id is None:
                row = self._conn.execute(
                    "SELECT * FROM subscriptions WHERE id=?",
                    (subscription_id,)).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM subscriptions WHERE id=? AND admin_id=?",
                    (subscription_id, admin_id)).fetchone()
        return dict(row) if row else None

    def delete_subscription(self, subscription_id: int,
                            admin_id: int) -> bool:
        """Delete a subscription; only its owner admin can."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM subscriptions WHERE id=? AND admin_id=?",
                (subscription_id, admin_id))
            self._conn.commit()
            return cur.rowcount > 0

    def subscription_touch_checked(self, subscription_id: int,
                                   when: str | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE subscriptions SET last_checked_at=? WHERE id=?",
                (when or _now(), subscription_id))
            self._conn.commit()

    def subscription_advance(self, subscription_id: int, video_id: str,
                             title: str | None = None,
                             published: str | None = None) -> None:
        """Mark a video as accounted for (delivered or skipped)."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE subscriptions SET last_video_id=?,
                    last_video_title=COALESCE(?, last_video_title),
                    last_video_published=COALESCE(?, last_video_published),
                    fail_video_id=NULL, fail_count=0
                WHERE id=?
                """,
                (video_id, title, published, subscription_id))
            self._conn.commit()

    def subscription_record_failure(self, subscription_id: int,
                                    video_id: str) -> int:
        """Count one more failed delivery attempt for this video."""
        with self._lock:
            row = self._conn.execute(
                "SELECT fail_video_id, fail_count FROM subscriptions "
                "WHERE id=?", (subscription_id,)).fetchone()
            if row is None:
                return 0
            count = int(row[1] or 0) + 1 if row[0] == video_id else 1
            self._conn.execute(
                "UPDATE subscriptions SET fail_video_id=?, fail_count=? "
                "WHERE id=?", (video_id, count, subscription_id))
            self._conn.commit()
            return count

    # -- one-time / repeatable legacy migration ---------------------------
    def migrate_legacy(self, cache_dir: Path | None = None) -> dict:
        """Import cache_meta.json, downloads_log.jsonl and languages.json.

        Idempotent: safe to run on every startup. Local cache files whose
        record has a Telegram identifier are deleted; files without one
        are kept and reported.
        """
        report = {"cache_records": 0, "downloads_imported": 0,
                  "users_imported": 0, "files_deleted": [], "files_kept": []}

        meta_path = self.data_dir / "cache_meta.json"
        meta: dict = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        for key, entry in meta.items():
            if ":" not in key or not isinstance(entry, dict):
                continue
            media_id, quality = key.rsplit(":", 1)
            self.cache_store(
                media_id, quality,
                file_id=entry.get("file_id"), caption=entry.get("caption"),
                channel_msg_id=entry.get("channel_msg_id"),
                channel_id=entry.get("channel_id"),
                title=entry.get("title"), performer=entry.get("performer"),
            )
            report["cache_records"] += 1
            path_raw = entry.get("path")
            if path_raw and cache_dir is not None:
                path = Path(path_raw)
                has_telegram_id = bool(entry.get("file_id")) or bool(
                    entry.get("channel_id") and entry.get("channel_msg_id"))
                # Only ever delete inside the cache directory.
                try:
                    inside = path.resolve().is_relative_to(cache_dir.resolve())
                except Exception:
                    inside = False
                if has_telegram_id and inside and path.exists():
                    path.unlink()
                    report["files_deleted"].append(path.name)
                elif path.exists():
                    report["files_kept"].append(path.name)

        log_path = self.data_dir / "downloads_log.jsonl"
        if log_path.exists():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    user_id = int(rec["telegram_id"])
                    media_id = str(rec["video_id"])
                    quality = str(rec["quality"])
                    ts = str(rec["ts"])
                except Exception:
                    continue
                with self._lock:
                    exists = self._conn.execute(
                        "SELECT 1 FROM downloads WHERE user_id=? AND "
                        "media_id=? AND quality=? AND created_at=?",
                        (user_id, media_id, quality, ts),
                    ).fetchone()
                if exists:
                    continue
                cached = self.cache_get(media_id, quality) or {}
                self.record_download(
                    user_id, media_id, quality,
                    title=cached.get("title"),
                    performer=cached.get("performer"),
                    uploader=cached.get("uploader"),
                    duration=cached.get("duration"),
                    source=cached.get("source"),
                    upload_date=cached.get("upload_date"),
                    file_id=cached.get("file_id"),
                    channel_id=cached.get("channel_id"),
                    channel_msg_id=cached.get("channel_msg_id"),
                    size_bytes=cached.get("size_bytes"),
                    created_at=ts,
                )
                report["downloads_imported"] += 1

        lang_path = self.data_dir / "languages.json"
        if lang_path.exists():
            try:
                choices = json.loads(lang_path.read_text(encoding="utf-8"))
            except Exception:
                choices = {}
            if isinstance(choices, dict):
                for uid, lang in choices.items():
                    if str(uid).isdigit():
                        self.upsert_user(int(uid), language=str(lang))
                        report["users_imported"] += 1
        return report
