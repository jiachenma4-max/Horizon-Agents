"""SQLite 持久層：會話、消息（L1 來源）、記憶（L2/L3）、狀態快照。

檢索用 FTS5 trigram 索引（中英文都能用，不需要分詞器），
再在 Python 裏按 n-gram 覆蓋率 + 新近度 + 層級權重重新排序。
"""
import json
import math
import re
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '預設專案',
    created REAL NOT NULL,
    updated REAL NOT NULL,
    state TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT,
    reasoning TEXT,
    tool_calls TEXT,
    tool_call_id TEXT,
    name TEXT,
    tokens INTEGER,
    archived INTEGER NOT NULL DEFAULT 0,
    meta TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tier TEXT NOT NULL,
    session_id TEXT,
    project TEXT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    tokens INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL,
    accessed REAL NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_mem_scope ON memories(tier, project, session_id);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    title, content, tags, content='memories', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, title, content, tags) VALUES (new.id, new.title, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags) VALUES ('delete', old.id, old.title, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE OF title, content, tags ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags) VALUES ('delete', old.id, old.title, old.content, old.tags);
    INSERT INTO memories_fts(rowid, title, content, tags) VALUES (new.id, new.title, new.content, new.tags);
END;
CREATE TABLE IF NOT EXISTS memory_vec (
    memory_id INTEGER PRIMARY KEY,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS folders (
    path TEXT PRIMARY KEY,
    last_used REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    name TEXT NOT NULL,
    data TEXT NOT NULL,
    slot_file TEXT,
    created REAL NOT NULL
);
"""

_CJK = re.compile(r"[㐀-鿿豈-﫿぀-ヿ가-힯]+")
_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")


def query_grams(text):
    """把查詢拆成 (fts_terms, score_grams)。中文按 2/3-gram 切，英文按詞。"""
    fts, grams = set(), set()
    for run in _CJK.findall(text):
        if len(run) >= 3:
            for i in range(len(run) - 2):
                fts.add(run[i:i + 3])
        for i in range(max(1, len(run) - 1)):
            grams.add(run[i:i + 2] if len(run) >= 2 else run)
    for w in _WORD.findall(text):
        w = w.lower()
        if len(w) >= 3:
            fts.add(w)
        if len(w) >= 2:
            grams.add(w)
    return sorted(fts), sorted(grams)


def _fts_quote(t):
    return '"' + t.replace('"', '""') + '"'


class Store:
    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self._wlock = threading.RLock()
        self.listeners = []
        with self._wlock:
            self.db.executescript(SCHEMA)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(sessions)")}
            if "folder" not in cols:  # 舊庫遷移
                self.db.execute("ALTER TABLE sessions ADD COLUMN folder TEXT")
            self.db.commit()

    @property
    def db(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = c
        return c

    def _exec(self, sql, args=()):
        with self._wlock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # ---------------- sessions ----------------
    def create_session(self, title="新對話", project="預設專案", folder=None):
        """有工作資料夾時，專案就是這個資料夾：同一資料夾下的會話共享 L2。"""
        sid = uuid.uuid4().hex[:12]
        now = time.time()
        if folder:
            project = folder
            self.touch_folder(folder)
        self._exec("INSERT INTO sessions(id,title,project,folder,created,updated,state) VALUES(?,?,?,?,?,?,?)",
                   (sid, title, project, folder, now, now, json.dumps({"plan": [], "notes": ""}, ensure_ascii=False)))
        return self.get_session(sid)

    def touch_folder(self, path):
        self._exec("INSERT INTO folders(path,last_used) VALUES(?,?) ON CONFLICT(path) DO UPDATE SET last_used=excluded.last_used",
                   (path, time.time()))

    def recent_folders(self, limit=8):
        rows = self.db.execute("SELECT path FROM folders ORDER BY last_used DESC LIMIT ?", (limit,)).fetchall()
        return [r[0] for r in rows]

    def forget_folder(self, path):
        self._exec("DELETE FROM folders WHERE path=?", (path,))

    def get_session(self, sid):
        r = self.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["state"] = json.loads(d["state"] or "{}")
        return d

    def list_sessions(self):
        rows = self.db.execute("SELECT id,title,project,folder,created,updated FROM sessions ORDER BY updated DESC").fetchall()
        return [dict(r) for r in rows]

    def update_session(self, sid, **fields):
        if "state" in fields:
            fields["state"] = json.dumps(fields["state"], ensure_ascii=False)
        fields["updated"] = time.time()
        keys = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE sessions SET {keys} WHERE id=?", (*fields.values(), sid))

    def delete_session(self, sid):
        with self._wlock:
            self.db.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            self.db.execute("DELETE FROM memories WHERE tier='L2' AND session_id=? AND pinned=0 AND kind IN ('archive','summary','tool_output')", (sid,))
            self.db.execute("DELETE FROM states WHERE session_id=?", (sid,))
            self.db.execute("DELETE FROM sessions WHERE id=?", (sid,))
            self.db.commit()

    # ---------------- messages ----------------
    def add_message(self, sid, turn, role, content=None, reasoning=None, tool_calls=None,
                    tool_call_id=None, name=None, tokens=None, meta=None):
        cur = self._exec(
            "INSERT INTO messages(session_id,turn,role,content,reasoning,tool_calls,tool_call_id,name,tokens,meta,created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (sid, turn, role, json.dumps(content, ensure_ascii=False) if content is not None else None,
             reasoning, json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
             tool_call_id, name, tokens, json.dumps(meta or {}, ensure_ascii=False), time.time()))
        self._exec("UPDATE sessions SET updated=? WHERE id=?", (time.time(), sid))
        return cur.lastrowid

    @staticmethod
    def _msg_row(r):
        d = dict(r)
        d["content"] = json.loads(d["content"]) if d["content"] is not None else None
        d["tool_calls"] = json.loads(d["tool_calls"]) if d["tool_calls"] else None
        d["meta"] = json.loads(d["meta"] or "{}")
        return d

    def messages(self, sid, include_archived=False):
        sql = "SELECT * FROM messages WHERE session_id=?" + ("" if include_archived else " AND archived=0") + " ORDER BY id"
        return [self._msg_row(r) for r in self.db.execute(sql, (sid,)).fetchall()]

    def update_message(self, mid, **fields):
        for k in ("content", "tool_calls", "meta"):
            if k in fields and fields[k] is not None:
                fields[k] = json.dumps(fields[k], ensure_ascii=False)
        keys = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE messages SET {keys} WHERE id=?", (*fields.values(), mid))

    def archive_turns(self, sid, turns):
        if not turns:
            return
        q = ",".join("?" * len(turns))
        self._exec(f"UPDATE messages SET archived=1 WHERE session_id=? AND turn IN ({q})", (sid, *turns))

    def max_turn(self, sid):
        r = self.db.execute("SELECT MAX(turn) FROM messages WHERE session_id=?", (sid,)).fetchone()
        return r[0] or 0

    # ---------------- memories ----------------
    def add_memory(self, tier, kind, content, title="", tags="", session_id=None, project=None,
                   tokens=0, pinned=False):
        now = time.time()
        cur = self._exec(
            "INSERT INTO memories(tier,session_id,project,kind,title,content,tags,tokens,pinned,created,accessed)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (tier, session_id, project, kind, title, content, tags, tokens, 1 if pinned else 0, now, now))
        for fn in self.listeners:
            fn(cur.lastrowid, title, content)
        return cur.lastrowid

    def get_memory(self, mid, touch=True):
        r = self.db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        if r and touch:
            self._exec("UPDATE memories SET accessed=?, hits=hits+1 WHERE id=?", (time.time(), mid))
        return dict(r) if r else None

    def update_memory(self, mid, **fields):
        keys = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE memories SET {keys} WHERE id=?", (*fields.values(), mid))

    def delete_memory(self, mid):
        self._exec("DELETE FROM memory_vec WHERE memory_id=?", (mid,))
        self._exec("DELETE FROM memories WHERE id=?", (mid,))

    def _scope_sql(self, session, tiers):
        """L2 只看同一專案；L3 全局。"""
        parts, args = [], []
        if "L2" in tiers:
            parts.append("(tier='L2' AND project=?)")
            args.append(session["project"])
        if "L3" in tiers:
            parts.append("(tier='L3')")
        return "(" + " OR ".join(parts or ["0"]) + ")", args

    def list_memories(self, session=None, tiers=("L2", "L3"), kind=None, pinned=None, limit=200):
        where, args = self._scope_sql(session, tiers) if session else ("tier IN (%s)" % ",".join("?" * len(tiers)), list(tiers))
        sql = f"SELECT * FROM memories WHERE active=1 AND {where}"
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if pinned is not None:
            sql += " AND pinned=?"
            args.append(1 if pinned else 0)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def summaries(self, sid):
        rows = self.db.execute(
            "SELECT * FROM memories WHERE session_id=? AND kind='summary' AND active=1 ORDER BY id", (sid,)).fetchall()
        return [dict(r) for r in rows]

    def tier_stats(self, session):
        out = {}
        for tier in ("L2", "L3"):
            where, args = self._scope_sql(session, (tier,))
            r = self.db.execute(f"SELECT COUNT(*), COALESCE(SUM(tokens),0) FROM memories WHERE active=1 AND {where}", args).fetchone()
            out[tier] = {"count": r[0], "tokens": r[1]}
        r = self.db.execute("SELECT COUNT(*), COALESCE(SUM(tokens),0) FROM messages WHERE session_id=? AND archived=1",
                            (session["id"],)).fetchone()
        out["L2"]["archived_messages"] = r[0]
        return out

    def search(self, query, session, tiers=("L2", "L3"), limit=5, kinds=None, exclude_kinds=(), vec_scores=None):
        fts_terms, grams = query_grams(query)
        where, args = self._scope_sql(session, tiers)
        cand = {}
        if fts_terms:
            match = " OR ".join(_fts_quote(t) for t in fts_terms[:64])
            sql = (f"SELECT m.*, bm25(memories_fts) AS rank FROM memories_fts JOIN memories m ON m.id=memories_fts.rowid "
                   f"WHERE memories_fts MATCH ? AND m.active=1 AND {where} ORDER BY rank LIMIT 80")
            try:
                for r in self.db.execute(sql, [match, *args]).fetchall():
                    cand[r["id"]] = dict(r)
            except sqlite3.OperationalError:
                pass
        short = [g for g in grams if len(g) <= 2][:12]
        if short or not fts_terms:
            likes = short or [query.strip()[:20]]
            cond = " OR ".join("(m.title LIKE ? OR m.content LIKE ?)" for _ in likes)
            largs = [x for g in likes for x in (f"%{g}%", f"%{g}%")]
            sql = f"SELECT m.*, 0 AS rank FROM memories m WHERE m.active=1 AND {where} AND ({cond}) ORDER BY m.id DESC LIMIT 80"
            for r in self.db.execute(sql, [*args, *largs]).fetchall():
                cand.setdefault(r["id"], dict(r))
        if vec_scores:
            for mid in vec_scores:
                if mid not in cand:
                    m = self.get_memory(mid, touch=False)
                    if m and m["active"] and m["tier"] in tiers:
                        cand[mid] = {**m, "rank": 0}
        now = time.time()
        results = []
        gl = [g.lower() for g in grams] or [query.lower()]
        for m in cand.values():
            if kinds and m["kind"] not in kinds:
                continue
            if m["kind"] in exclude_kinds:
                continue
            text = (m["title"] + "\n" + m["tags"] + "\n" + m["content"]).lower()
            hit = sum(1 for g in gl if g in text)
            cover = hit / len(gl)
            age_days = (now - m["accessed"]) / 86400
            score = cover + 0.15 * math.exp(-age_days / 14) + (0.1 if m["pinned"] else 0)
            score += 0.05 if m["tier"] == "L2" else 0
            if vec_scores and m["id"] in vec_scores:
                score = 0.5 * score + 0.8 * vec_scores[m["id"]]
            if hit == 0 and not (vec_scores and m["id"] in vec_scores):
                continue
            m["score"] = round(score, 4)
            results.append(m)
        results.sort(key=lambda x: -x["score"])
        return results[:limit]

    # ---------------- vectors ----------------
    def set_vector(self, mid, vec):
        import array
        a = array.array("f", vec)
        self._exec("INSERT OR REPLACE INTO memory_vec(memory_id,dim,vec) VALUES(?,?,?)", (mid, len(a), a.tobytes()))

    def all_vectors(self, session, tiers=("L2", "L3")):
        import array
        where, args = self._scope_sql(session, tiers)
        rows = self.db.execute(
            f"SELECT v.memory_id, v.vec FROM memory_vec v JOIN memories m ON m.id=v.memory_id WHERE m.active=1 AND {where}",
            args).fetchall()
        out = []
        for r in rows:
            a = array.array("f")
            a.frombytes(r["vec"])
            out.append((r["memory_id"], a))
        return out

    def memories_without_vectors(self, limit=64):
        rows = self.db.execute(
            "SELECT m.id, m.title, m.content FROM memories m LEFT JOIN memory_vec v ON v.memory_id=m.id "
            "WHERE v.memory_id IS NULL AND m.active=1 ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ---------------- states ----------------
    def save_state(self, sid, name, data, slot_file=None):
        cur = self._exec("INSERT INTO states(session_id,name,data,slot_file,created) VALUES(?,?,?,?,?)",
                         (sid, name, json.dumps(data, ensure_ascii=False), slot_file, time.time()))
        return cur.lastrowid

    def get_state(self, sid, name=None):
        if name:
            r = self.db.execute("SELECT * FROM states WHERE session_id=? AND name=? ORDER BY id DESC LIMIT 1", (sid, name)).fetchone()
        else:
            r = self.db.execute("SELECT * FROM states WHERE session_id=? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["data"] = json.loads(d["data"])
        return d

    def list_states(self, sid):
        rows = self.db.execute("SELECT id,name,created,slot_file FROM states WHERE session_id=? ORDER BY id DESC", (sid,)).fetchall()
        return [dict(r) for r in rows]
