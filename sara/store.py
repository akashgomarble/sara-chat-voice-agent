"""SQLite store. One file, WAL mode, synchronous deletes.

Why SQLite: zero setup for the reviewer, and a forget must be a real, immediate DELETE that a test
can check. The schema is plain SQL and moves to Postgres unchanged.

The single read path for anything a prompt will contain is `prompt_view()`. Nothing else may build
prompt text. That one choke point is what makes cross-channel memory, correction and forget
testable: assert on prompt_view() and you have asserted on what the model can see.

IDENTITY
  user_id     who is talking (a profile; memories belong to the user, across threads)
  thread_id   one conversation: "th_<10 hex>". Chat messages AND calls inside a thread share its history.
  message_id  "<thread_id>:<seq>", seq = 1, 2, 3... per thread, never reused, stable across restarts.
              (events.id stays the internal primary key; message_id is the public handle.)

CONTEXT ASSEMBLY (what the model sees on a turn) = this thread's messages up to the triggering message
(`upto`), plus the user's long-term memories unless the thread was started with memory off, plus the
per-turn directive. A new thread therefore starts with NO history; `memory=False` also starts with no
memories and writes none.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import persona

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, ts REAL NOT NULL,
  channel TEXT NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'msg',
  text TEXT NOT NULL DEFAULT '', call_id TEXT, turn_id TEXT, lang TEXT,
  interrupted INTEGER NOT NULL DEFAULT 0, redacted INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_events_user ON events(user_id, id);
CREATE TABLE IF NOT EXISTS threads(
  thread_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', memory INTEGER NOT NULL DEFAULT 1,
  archived INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, last_active REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_threads_user ON threads(user_id, last_active);
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', superseded_by INTEGER, source_event_id INTEGER,
  channel TEXT, event_date TEXT, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_mem_user ON memories(user_id, status);
CREATE TABLE IF NOT EXISTS user_state(
  user_id TEXT PRIMARY KEY, lang_pref TEXT NOT NULL DEFAULT '', lang_cand TEXT NOT NULL DEFAULT '',
  lang_streak INTEGER NOT NULL DEFAULT 0, script TEXT NOT NULL DEFAULT 'latin',
  last_contact REAL, extracted_upto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS calls(
  call_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL, end_reason TEXT);
CREATE TABLE IF NOT EXISTS turn_traces(
  id INTEGER PRIMARY KEY AUTOINCREMENT, turn_id TEXT, user_id TEXT, channel TEXT, ts REAL, data TEXT);
CREATE TABLE IF NOT EXISTS forget_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, ts REAL, deleted_memory_ids TEXT, redacted_event_ids TEXT);
CREATE TABLE IF NOT EXISTS profiles(
  user_id TEXT PRIMARY KEY, persona_gender TEXT NOT NULL DEFAULT 'female', tts_voice TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pending_confirm(user_id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at REAL NOT NULL);
"""


@dataclass
class Event:
    id: int
    user_id: str
    ts: float
    channel: str
    role: str
    kind: str
    text: str
    call_id: str | None
    turn_id: str | None
    lang: str | None
    interrupted: bool
    redacted: bool
    thread_id: str | None = None
    seq: int | None = None
    archived: bool = False
    client_id: str | None = None
    parts: list | None = None            # the message as typed pieces (text, tool-call...), like the `parts` of common chat-message schemas
    meta: dict = field(default_factory=dict)   # what produced / surrounds it: model, usage, latency, language, faults, call...
    updated_at: float | None = None

    @property
    def message_id(self) -> str | None:
        return f"{self.thread_id}:{self.seq}" if self.thread_id and self.seq else None


@dataclass
class Thread:
    thread_id: str
    user_id: str
    title: str
    memory: bool
    archived: bool
    created_at: float
    last_active: float
    title_source: str = ""              # '' | fallback (first words) | generated (model) | user (renamed)


@dataclass
class Memory:
    id: int
    user_id: str
    key: str
    value: str
    status: str
    superseded_by: int | None
    source_event_id: int | None
    channel: str | None
    event_date: str | None
    created_at: float


@dataclass
class PromptView:
    memories: list[Memory]
    events: list[Event]
    thread_id: str | None = None


MIN_TERM = 3
THREAD_PREFIX = "th_"
THREAD_ID_RE = re.compile(r"^th_[A-Za-z0-9]{6,32}$")          # a client may mint its own id in this shape


class ThreadNotFound(LookupError):
    """No such thread (404)."""


class ThreadAccessDenied(PermissionError):
    """The thread exists but belongs to someone else (403/409). Never answered by quietly creating it: the id is taken."""


class MessageNotFound(LookupError):
    """No such message in that thread (404)."""


def new_thread_id() -> str:
    return THREAD_PREFIX + uuid.uuid4().hex[:10]


def split_message_id(message_id: str) -> tuple[str, int]:
    """"th_ab12cd34ef:7" -> ("th_ab12cd34ef", 7). Raises ValueError for anything else."""
    tid, sep, seq = str(message_id).rpartition(":")
    if not sep or not tid.startswith(THREAD_PREFIX) or not seq.isdigit() or int(seq) < 1:
        raise ValueError(f"not a message id: {message_id!r}")
    return tid, int(seq)


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        """Bring a database made before threads existed up to date: every user's old messages become one thread."""
        cols = lambda t: {r["name"] for r in self.db.execute(f"PRAGMA table_info({t})")}
        if "thread_id" not in cols("events"):
            self.db.execute("ALTER TABLE events ADD COLUMN thread_id TEXT")
            self.db.execute("ALTER TABLE events ADD COLUMN seq INTEGER")
        if "active_thread" not in cols("user_state"):
            self.db.execute("ALTER TABLE user_state ADD COLUMN active_thread TEXT")
        if "thread_id" not in cols("calls"):
            self.db.execute("ALTER TABLE calls ADD COLUMN thread_id TEXT")
        if "archived" not in cols("events"):
            self.db.execute("ALTER TABLE events ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")     # edited-away: kept for audit, never in a prompt
            self.db.execute("ALTER TABLE events ADD COLUMN client_id TEXT")                          # the caller's own message id (idempotent retries)
        if "parts" not in cols("events"):
            self.db.execute("ALTER TABLE events ADD COLUMN parts TEXT")          # JSON list of typed parts
            self.db.execute("ALTER TABLE events ADD COLUMN meta TEXT")           # JSON object
            self.db.execute("ALTER TABLE events ADD COLUMN updated_at REAL")
        if "title_source" not in cols("threads"):
            self.db.execute("ALTER TABLE threads ADD COLUMN title_source TEXT NOT NULL DEFAULT ''")
            self.db.execute("UPDATE threads SET title_source='fallback' WHERE title<>''")
        for uid, g in persona.SEED_PROFILES.items():                           # none by default: Sara speaks as a woman
            self.db.execute("INSERT OR IGNORE INTO profiles(user_id,persona_gender,created_at) VALUES(?,?,?)", (uid, g, time.time()))
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_events_client ON events(thread_id, client_id) WHERE client_id IS NOT NULL")
        self.db.execute("CREATE INDEX IF NOT EXISTS ix_events_thread ON events(thread_id, id)")
        for (uid,) in self.db.execute("SELECT DISTINCT user_id FROM events WHERE thread_id IS NULL").fetchall():
            tid = new_thread_id()
            now = time.time()
            self.db.execute("INSERT INTO threads(thread_id,user_id,title,created_at,last_active) VALUES(?,?,?,?,?)", (tid, uid, "", now, now))
            for n, (eid,) in enumerate(self.db.execute("SELECT id FROM events WHERE user_id=? AND thread_id IS NULL ORDER BY id", (uid,)).fetchall(), 1):
                self.db.execute("UPDATE events SET thread_id=?, seq=? WHERE id=?", (tid, n, eid))
            self.db.execute("UPDATE calls SET thread_id=? WHERE user_id=? AND thread_id IS NULL", (tid, uid))
            self.db.execute("INSERT INTO user_state(user_id,active_thread) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET active_thread=excluded.active_thread", (uid, tid))

    # ---- helpers ---------------------------------------------------------------
    def _q(self, sql: str, args: tuple = ()):
        with self.lock:
            return self.db.execute(sql, args)

    @staticmethod
    def _ev(r) -> Event:
        return Event(r["id"], r["user_id"], r["ts"], r["channel"], r["role"], r["kind"], r["text"], r["call_id"],
                     r["turn_id"], r["lang"], bool(r["interrupted"]), bool(r["redacted"]), r["thread_id"], r["seq"],
                     bool(r["archived"]), r["client_id"], json.loads(r["parts"]) if r["parts"] else None,
                     json.loads(r["meta"]) if r["meta"] else {}, r["updated_at"])

    @staticmethod
    def _mem(r) -> Memory:
        return Memory(r["id"], r["user_id"], r["key"], r["value"], r["status"], r["superseded_by"],
                      r["source_event_id"], r["channel"], r["event_date"], r["created_at"])

    # ---- threads ------------------------------------------------------------------------
    @staticmethod
    def _th(r) -> Thread:
        return Thread(r["thread_id"], r["user_id"], r["title"], bool(r["memory"]), bool(r["archived"]), r["created_at"], r["last_active"], r["title_source"])

    def get_thread(self, thread_id: str) -> Thread | None:
        r = self._q("SELECT * FROM threads WHERE thread_id=?", (thread_id,)).fetchone()
        return self._th(r) if r else None

    def create_thread(self, user_id: str, title: str = "", *, memory: bool = True, make_active: bool = True) -> Thread:
        """Start a fresh conversation. Its history is empty. With `memory=False` it also reads no memories and writes none.
        Making it active resets the per-conversation state (language mirroring, a pending EMI read-back)."""
        tid, now = new_thread_id(), time.time()
        self._q("INSERT INTO threads(thread_id,user_id,title,memory,created_at,last_active) VALUES(?,?,?,?,?,?)",
                (tid, user_id, title.strip()[:80], int(memory), now, now))
        if make_active:
            self.set_active_thread(user_id, tid)
            self.set_lang(user_id, "", "", 0, "latin")
            self.clear_pending_confirm(user_id)
        return self.get_thread(tid)

    def require_thread(self, user_id: str, thread_id: str) -> Thread:
        """The thread, if it is this user's. Unknown -> ThreadNotFound; somebody else's -> ThreadAccessDenied."""
        t = self.get_thread(thread_id)
        if not t:
            raise ThreadNotFound(thread_id)
        if t.user_id != user_id:
            raise ThreadAccessDenied(thread_id)
        return t

    def ensure_thread(self, user_id: str, thread_id: str | None, *, memory: bool = True) -> Thread:
        """What a message does with a thread id the caller supplied (same rule as a chat id elsewhere): no id -> the active thread;
        an id that is yours -> it; an id nobody has used -> created for you; an id that is someone else's -> refused,
        NEVER recreated (an insert would collide, and the collision would look like a server error)."""
        if not thread_id:
            return self.require_thread(user_id, self.active_thread(user_id))
        t = self.get_thread(thread_id)
        if t:
            if t.user_id != user_id:
                raise ThreadAccessDenied(thread_id)
            return t
        if not THREAD_ID_RE.match(thread_id):
            raise ValueError(f"malformed thread id {thread_id!r} (expected th_ + 6-32 letters/digits)")
        now = time.time()
        self._q("INSERT INTO threads(thread_id,user_id,title,memory,created_at,last_active) VALUES(?,?,?,?,?,?)", (thread_id, user_id, "", int(memory), now, now))
        return self.get_thread(thread_id)

    def set_active_thread(self, user_id: str, thread_id: str) -> Thread:
        t = self.get_thread(thread_id)
        if not t or t.user_id != user_id:
            raise ValueError(f"unknown thread {thread_id!r} for user {user_id!r}")
        self.get_state(user_id)
        self._q("UPDATE user_state SET active_thread=? WHERE user_id=?", (thread_id, user_id))
        return t

    def active_thread(self, user_id: str) -> str:
        """The thread a message goes to when the caller does not name one. Created on first use."""
        r = self._q("SELECT t.thread_id FROM user_state u JOIN threads t ON t.thread_id=u.active_thread "
                    "WHERE u.user_id=? AND t.archived=0", (user_id,)).fetchone()
        if r:
            return r["thread_id"]
        r = self._q("SELECT thread_id FROM threads WHERE user_id=? AND archived=0 ORDER BY last_active DESC LIMIT 1", (user_id,)).fetchone()
        if r:
            self.set_active_thread(user_id, r["thread_id"])
            return r["thread_id"]
        return self.create_thread(user_id, make_active=False).thread_id if not self._set_new_active(user_id) else self.active_thread(user_id)

    def _set_new_active(self, user_id: str) -> bool:
        t = self.create_thread(user_id, make_active=False)
        self.set_active_thread(user_id, t.thread_id)
        return True

    def empty_active_thread(self, user_id: str, memory: bool = True) -> str | None:
        """The active thread if it has no messages yet and the same memory setting: "New chat" reuses it instead of adding another blank one."""
        tid = self.active_thread(user_id)
        th = self.get_thread(tid)
        n = self._q("SELECT COUNT(*) c FROM events WHERE thread_id=? AND archived=0 AND kind IN ('msg','utterance')", (tid,)).fetchone()["c"]
        return tid if th and th.memory == memory and n == 0 else None

    def list_threads(self, user_id: str, *, include_archived: bool = False, include_empty: bool = True, search: str | None = None) -> list[dict]:
        rows = self._q("SELECT * FROM threads WHERE user_id=?" + ("" if include_archived else " AND archived=0") + " ORDER BY last_active DESC", (user_id,)).fetchall()
        if search:
            like = f"%{search.lower()}%"
            hit = {r["thread_id"] for r in self._q("SELECT DISTINCT thread_id FROM events WHERE user_id=? AND archived=0 AND redacted=0 AND lower(text) LIKE ?", (user_id, like)).fetchall()}
            rows = [r for r in rows if r["thread_id"] in hit or like.strip("%") in r["title"].lower()]
        active = self.active_thread(user_id) if rows or not include_archived else None
        out = []
        for r in rows:
            t = self._th(r)
            n = self._q("SELECT COUNT(*) c FROM events WHERE thread_id=? AND redacted=0 AND archived=0 AND text<>'' AND kind IN ('msg','utterance')", (t.thread_id,)).fetchone()["c"]
            last = self._q("SELECT text FROM events WHERE thread_id=? AND redacted=0 AND archived=0 AND text<>'' AND kind IN ('msg','utterance') ORDER BY id DESC LIMIT 1", (t.thread_id,)).fetchone()
            if not include_empty and n == 0 and t.thread_id != active:
                continue
            out.append({"thread_id": t.thread_id, "title": t.title, "title_source": t.title_source, "memory": t.memory, "archived": t.archived, "created_at": t.created_at,
                        "last_active": t.last_active, "messages": n, "preview": (last["text"][:80] if last else ""), "active": t.thread_id == active})
        return out

    def rename_thread(self, user_id: str, thread_id: str, title: str) -> None:
        self._q("UPDATE threads SET title=?, title_source='user' WHERE thread_id=? AND user_id=?", (title.strip()[:80], thread_id, user_id))

    def set_generated_title(self, user_id: str, thread_id: str, title: str) -> bool:
        """The model-written title. Never overwrites one the user typed."""
        title = " ".join(title.split()).strip(" .\"'`")[:60]
        if not title:
            return False
        cur = self._q("UPDATE threads SET title=?, title_source='generated' WHERE thread_id=? AND user_id=? AND title_source<>'user'", (title, thread_id, user_id))
        return cur.rowcount > 0

    # ---- profiles: who Sara is for this user ----------------------------------------------------
    def get_profile(self, user_id: str) -> persona.Profile:
        r = self._q("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
        return persona.Profile(user_id, persona.norm(r["persona_gender"]), r["tts_voice"]) if r else persona.Profile(user_id)

    def set_profile(self, user_id: str, *, persona_gender: str | None = None, tts_voice: str | None = None) -> persona.Profile:
        cur = self.get_profile(user_id)
        g = persona.norm(persona_gender) if persona_gender is not None else cur.persona_gender
        v = tts_voice if tts_voice is not None else cur.tts_voice
        self._q("INSERT INTO profiles(user_id,persona_gender,tts_voice,created_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET persona_gender=excluded.persona_gender, tts_voice=excluded.tts_voice",
                (user_id, g, v, time.time()))
        return self.get_profile(user_id)

    def set_event_meta(self, event_id: int, *, meta: dict | None = None, parts: list | None = None) -> None:
        """Attach metadata / typed parts to a message (merged into what is there)."""
        with self.lock:
            r = self.db.execute("SELECT meta FROM events WHERE id=?", (event_id,)).fetchone()
            if not r:
                return
            cur = json.loads(r["meta"]) if r["meta"] else {}
            if meta:
                cur.update(meta)
            self.db.execute("UPDATE events SET meta=?, parts=COALESCE(?,parts), updated_at=? WHERE id=?",
                            (json.dumps(cur, ensure_ascii=False, default=str), json.dumps(parts, ensure_ascii=False, default=str) if parts else None, time.time(), event_id))

    def archive_thread(self, user_id: str, thread_id: str) -> None:
        self._q("UPDATE threads SET archived=1 WHERE thread_id=? AND user_id=?", (thread_id, user_id))

    # ---- events -----------------------------------------------------------------
    def add_event(self, user_id: str, channel: str, role: str, text: str, *, kind: str = "msg",
                  call_id: str | None = None, turn_id: str | None = None, lang: str | None = None,
                  interrupted: bool = False, ts: float | None = None, thread_id: str | None = None,
                  client_id: str | None = None, parts: list | None = None, meta: dict | None = None) -> int:
        """Append one message to a thread (the active one when `thread_id` is omitted). With `client_id` the call is IDEMPOTENT per thread:
        posting the same client id again returns the message that already exists and writes nothing (a retry must not duplicate)."""
        tid = thread_id or self.active_thread(user_id)
        with self.lock:
            th = self.require_thread(user_id, tid)
            if client_id:
                r = self.db.execute("SELECT id FROM events WHERE thread_id=? AND client_id=?", (tid, client_id)).fetchone()
                if r:
                    return r["id"]
            seq = self.db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE thread_id=?", (tid,)).fetchone()[0]
            now = ts if ts is not None else time.time()
            cur = self.db.execute("INSERT INTO events(user_id,ts,channel,role,kind,text,call_id,turn_id,lang,interrupted,thread_id,seq,client_id,parts,meta,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (user_id, now, channel, role, kind, text, call_id, turn_id, lang, int(interrupted), tid, seq, client_id,
                                   json.dumps(parts, ensure_ascii=False, default=str) if parts else None,
                                   json.dumps(meta, ensure_ascii=False, default=str) if meta else None, now))
            self.db.execute("UPDATE threads SET last_active=? WHERE thread_id=?", (time.time(), tid))
            if role == "user" and not th.title and kind in ("msg", "utterance") and text.strip():     # a stand-in until the model names the chat
                self.db.execute("UPDATE threads SET title=?, title_source='fallback' WHERE thread_id=?", (text.strip().replace("\n", " ")[:48], tid))
        if role == "user":
            self._q("INSERT INTO user_state(user_id,last_contact) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET last_contact=excluded.last_contact",
                    (user_id, time.time()))
        return cur.lastrowid

    def resolve_message(self, message_id: str, *, thread_id: str | None = None) -> Event | None:
        """The public handle back to the event: "th_ab12cd34ef:7". With `thread_id`, a message id from a DIFFERENT thread is refused
        (a message must belong to the thread in the path)."""
        tid, seq = split_message_id(message_id)
        if thread_id and tid != thread_id:
            raise MessageNotFound(f"{message_id} is not in thread {thread_id}")
        r = self._q("SELECT * FROM events WHERE thread_id=? AND seq=?", (tid, seq)).fetchone()
        return self._ev(r) if r else None

    def find_client_event(self, thread_id: str, client_id: str) -> Event | None:
        r = self._q("SELECT * FROM events WHERE thread_id=? AND client_id=?", (thread_id, client_id)).fetchone()
        return self._ev(r) if r else None

    def archive_from(self, user_id: str, thread_id: str, message_id: str) -> list[int]:
        """Editing a message rewrites history: this message and EVERYTHING AFTER IT in the thread are archived (kept for audit, excluded
        from every prompt and from memory extraction). Returns the archived event ids."""
        self.require_thread(user_id, thread_id)
        ev = self.resolve_message(message_id, thread_id=thread_id)
        if not ev:
            raise MessageNotFound(message_id)
        with self.lock:
            ids = [r["id"] for r in self.db.execute("SELECT id FROM events WHERE thread_id=? AND seq>=? AND archived=0", (thread_id, ev.seq)).fetchall()]
            self.db.execute("UPDATE events SET archived=1 WHERE thread_id=? AND seq>=?", (thread_id, ev.seq))
            self.retract_memories_from(user_id, ids)
        return ids

    def retract_memories_from(self, user_id: str, event_ids: list[int]) -> list[int]:
        """What Sara learned from messages that were edited away is taken back: those memories are retracted (kept for audit, never in a
        prompt), and a memory they had superseded becomes active again (the user's edit undoes the correction it carried)."""
        if not event_ids:
            return []
        q = ",".join("?" * len(event_ids))
        with self.lock:
            gone = [r["id"] for r in self.db.execute(
                f"SELECT id FROM memories WHERE user_id=? AND status='active' AND source_event_id IN ({q})", (user_id, *event_ids)).fetchall()]
            for mid in gone:
                self.db.execute("UPDATE memories SET status='retracted' WHERE id=?", (mid,))
                old = self.db.execute("SELECT id, key FROM memories WHERE superseded_by=? AND status='superseded' ORDER BY id DESC LIMIT 1", (mid,)).fetchone()
                if old and not self.db.execute("SELECT 1 FROM memories WHERE user_id=? AND key=? AND status='active'", (user_id, old["key"])).fetchone():
                    self.db.execute("UPDATE memories SET status='active', superseded_by=NULL WHERE id=?", (old["id"],))
        return gone

    def restore_event_text(self, event_id: int, text: str) -> None:
        """Used only by forget: keep the non-forgotten remainder of a request message."""
        self._q("UPDATE events SET text=?, redacted=0 WHERE id=?", (text, event_id))

    def get_event(self, event_id: int) -> Event | None:
        r = self._q("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._ev(r) if r else None

    def set_turn(self, event_ids: list[int], turn_id: str) -> None:
        for i in event_ids:
            self._q("UPDATE events SET turn_id=? WHERE id=?", (turn_id, i))

    def events(self, user_id: str, *, include_redacted: bool = True, thread_id: str | None = None) -> list[Event]:
        """All of a user's events across threads, or one thread's with `thread_id`."""
        sql, args = "SELECT * FROM events WHERE user_id=?", [user_id]
        if thread_id:
            sql, args = sql + " AND thread_id=?", args + [thread_id]
        sql += ("" if include_redacted else " AND redacted=0") + " ORDER BY id"
        return [self._ev(r) for r in self._q(sql, tuple(args)).fetchall()]

    def user_events_after(self, user_id: str, after_id: int) -> list[Event]:
        """What memory extraction may read. A thread started with memory off is never read, so it can never write a memory."""
        rows = self._q("SELECT * FROM events WHERE user_id=? AND role='user' AND redacted=0 AND archived=0 AND id>? "
                       "AND (thread_id IS NULL OR thread_id NOT IN (SELECT thread_id FROM threads WHERE memory=0)) ORDER BY id", (user_id, after_id))
        return [self._ev(r) for r in rows.fetchall()]

    # ---- memories ---------------------------------------------------------------
    def active_memories(self, user_id: str) -> list[Memory]:
        rows = self._q("SELECT * FROM memories WHERE user_id=? AND status='active' ORDER BY id", (user_id,)).fetchall()
        return [self._mem(r) for r in rows]

    def all_memories(self, user_id: str) -> list[Memory]:
        return [self._mem(r) for r in self._q("SELECT * FROM memories WHERE user_id=? ORDER BY id", (user_id,)).fetchall()]

    def add_memory(self, user_id: str, key: str, value: str, *, source_event_id: int | None = None,
                   channel: str | None = None, event_date: str | None = None) -> int:
        """Insert; if an active memory with the same key exists, supersede it (a correction). A memory whose source message was edited away
        meanwhile (an extraction that was already running) is not written. Returns 0 then."""
        with self.lock:
            if source_event_id and self.db.execute("SELECT 1 FROM events WHERE id=? AND archived=1", (source_event_id,)).fetchone():
                return 0
            cur = self.db.execute(
                "INSERT INTO memories(user_id,key,value,source_event_id,channel,event_date,created_at) VALUES(?,?,?,?,?,?,?)",
                (user_id, key, value, source_event_id, channel, event_date, time.time()))
            new_id = cur.lastrowid
            self.db.execute("UPDATE memories SET status='superseded', superseded_by=? WHERE user_id=? AND key=? AND status='active' AND id<>?",
                            (new_id, user_id, key, new_id))
            return new_id

    # ---- user state -------------------------------------------------------------
    def get_state(self, user_id: str) -> dict:
        r = self._q("SELECT * FROM user_state WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            self._q("INSERT INTO user_state(user_id) VALUES(?)", (user_id,))
            r = self._q("SELECT * FROM user_state WHERE user_id=?", (user_id,)).fetchone()
        return dict(r)

    def set_lang(self, user_id: str, pref: str, cand: str, streak: int, script: str) -> None:
        self.get_state(user_id)
        self._q("UPDATE user_state SET lang_pref=?, lang_cand=?, lang_streak=?, script=? WHERE user_id=?", (pref, cand, streak, script, user_id))

    def set_extracted_upto(self, user_id: str, event_id: int) -> None:
        self._q("UPDATE user_state SET extracted_upto=? WHERE user_id=?", (event_id, user_id))

    # ---- the one read path for prompts ---------------------------------------------
    def prompt_view(self, user_id: str, n_events: int = 40, *, thread_id: str | None = None,
                    upto_event_id: int | None = None) -> PromptView:
        """THE assembly of context for one turn: this thread's history up to (and including) `upto_event_id`, plus the user's
        memories unless this thread has memory off. Nothing from any other thread can appear."""
        tid = thread_id or self.active_thread(user_id)
        sql = "SELECT * FROM events WHERE user_id=? AND thread_id=? AND redacted=0 AND archived=0 AND text<>''"
        args: list = [user_id, tid]
        if upto_event_id is not None:
            sql, args = sql + " AND id<=?", args + [upto_event_id]
        rows = self._q(f"SELECT * FROM ({sql} ORDER BY id DESC LIMIT ?) ORDER BY id", tuple(args + [n_events])).fetchall()
        th = self.get_thread(tid)
        memories = self.active_memories(user_id) if (th is None or th.memory) else []
        return PromptView(memories, [self._ev(r) for r in rows], tid)

    # ---- forget -----------------------------------------------------------------
    def forget(self, user_id: str, terms: list[str], *, memory_ids: list[int] | None = None,
               event_ids: list[int] | None = None) -> dict:
        """Hard-delete memories and wipe event text that mention any term (any script), plus explicit ids.
        Returns what was removed (ids only; no content is logged)."""
        terms = [t.casefold() for t in terms if len(t.strip()) >= MIN_TERM]
        with self.lock:
            self.db.execute("BEGIN")
            try:
                del_m, red_e = set(memory_ids or []), set(event_ids or [])
                for m in self.all_memories(user_id):
                    blob = f"{m.key} {m.value}".casefold()
                    if any(t in blob for t in terms):
                        del_m.add(m.id)
                for e in self.events(user_id):
                    if not e.redacted and any(t in e.text.casefold() for t in terms):
                        red_e.add(e.id)
                for i in del_m:
                    self.db.execute("DELETE FROM memories WHERE id=? AND user_id=?", (i, user_id))
                # a superseded chain must not resurrect: drop rows whose successor was deleted
                self.db.execute("UPDATE memories SET superseded_by=NULL WHERE user_id=? AND superseded_by IN (%s)" %
                                (",".join("?" * len(del_m)) or "NULL"), (user_id, *del_m))
                for i in red_e:
                    self.db.execute("UPDATE events SET text='', redacted=1 WHERE id=? AND user_id=?", (i, user_id))
                self.db.execute("INSERT INTO forget_log(user_id,ts,deleted_memory_ids,redacted_event_ids) VALUES(?,?,?,?)",
                                (user_id, time.time(), json.dumps(sorted(del_m)), json.dumps(sorted(red_e))))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
        return {"memories": sorted(del_m), "events": sorted(red_e)}

    def scan_for_terms(self, user_id: str, terms: list[str], n_events: int = 40, thread_id: str | None = None) -> list[int]:
        """Event ids in the current prompt window that still contain a term (post-forget safety net)."""
        terms = [t.casefold() for t in terms if len(t.strip()) >= MIN_TERM]
        v = self.prompt_view(user_id, n_events, thread_id=thread_id)
        return [e.id for e in v.events if any(t in e.text.casefold() for t in terms)]

    # ---- calls / traces / confirmations -------------------------------------------
    def start_call(self, call_id: str, user_id: str, thread_id: str | None = None) -> None:
        self._q("INSERT INTO calls(call_id,user_id,started_at,thread_id) VALUES(?,?,?,?)", (call_id, user_id, time.time(), thread_id or self.active_thread(user_id)))

    def end_call(self, call_id: str, reason: str) -> None:
        self._q("UPDATE calls SET ended_at=?, end_reason=? WHERE call_id=? AND ended_at IS NULL", (time.time(), reason, call_id))

    def sweep_open_calls(self) -> int:
        cur = self._q("UPDATE calls SET ended_at=?, end_reason='crash_sweep' WHERE ended_at IS NULL", (time.time(),))
        return cur.rowcount

    def add_trace(self, turn_id: str, user_id: str, channel: str, data: dict) -> None:
        self._q("INSERT INTO turn_traces(turn_id,user_id,channel,ts,data) VALUES(?,?,?,?,?)", (turn_id, user_id, channel, time.time(), json.dumps(data, default=str)))

    def traces(self, channel: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM turn_traces", ()
        if channel:
            sql, args = sql + " WHERE channel=?", (channel,)
        return [{**dict(r), "data": json.loads(r["data"])} for r in self._q(sql + " ORDER BY id", args).fetchall()]

    def set_pending_confirm(self, user_id: str, payload: dict) -> None:
        self._q("INSERT INTO pending_confirm(user_id,payload,created_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at",
                (user_id, json.dumps(payload, sort_keys=True), time.time()))

    def get_pending_confirm(self, user_id: str) -> dict | None:
        r = self._q("SELECT payload FROM pending_confirm WHERE user_id=?", (user_id,)).fetchone()
        return json.loads(r["payload"]) if r else None

    def clear_pending_confirm(self, user_id: str) -> None:
        self._q("DELETE FROM pending_confirm WHERE user_id=?", (user_id,))
