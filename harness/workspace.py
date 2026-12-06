"""Qwen 的工作區：仿 Claude Code 的記憶檔案管理。

data/workspace/
  memory/
    global/                 跨專案記憶（使用者偏好、通用經驗）
      MEMORY.md             索引：每條記憶一行「- [標題](檔名.md) — 一句話說明」
      user-prefers-traditional-chinese.md
    projects/<資料夾名-雜湊>/  每個工作資料夾一份（同資料夾的會話共享）
      MEMORY.md
      ...
  notes/                    草稿、計劃、調研筆記（模型自由使用）
  scratch/                  臨時檔

- MEMORY.md 索引每輪都放進 L1 鎖定區，模型看到索引，需要細節時用 fs_read 讀對應檔案；
- 記憶檔案自動同步進 SQLite 全文索引（global → L3，專案 → L2），memory_search 可以搜到；
- 使用者也可以直接用記事本改這些檔案，下一輪生效。"""
import hashlib
import re
import time
from pathlib import Path

from .config import DATA

WS = DATA / "workspace"
INDEX = "MEMORY.md"
INDEX_MAX_LINES = 200


def project_slug(folder):
    p = Path(folder)
    base = re.sub(r"[^\w一-鿿-]+", "_", p.name or "root")[:40]
    return f"{base}-{hashlib.sha1(str(p).lower().encode('utf-8')).hexdigest()[:6]}"


def slugify(title):
    s = re.sub(r"[^\w一-鿿]+", "-", title.strip().lower()).strip("-")
    return (s[:60] or f"memory-{int(time.time())}")


class Workspace:
    def __init__(self, store, llm):
        self.store, self.llm = store, llm
        self._mtimes = {}
        for d in ("memory/global", "memory/projects", "notes", "scratch"):
            (WS / d).mkdir(parents=True, exist_ok=True)
        g = WS / "memory" / "global" / INDEX
        if not g.exists():
            g.write_text("# 全局記憶索引\n\n", encoding="utf-8")

    def dirs(self, session):
        g = WS / "memory" / "global"
        p = None
        if session.get("folder"):
            p = WS / "memory" / "projects" / project_slug(session["folder"])
            p.mkdir(parents=True, exist_ok=True)
            if not (p / INDEX).exists():
                (p / INDEX).write_text(f"# 專案記憶索引：{session['folder']}\n\n", encoding="utf-8")
        return g, p

    def index_block(self, session, max_chars=5000):
        """給 L1 鎖定區用的記憶索引文字。"""
        g, p = self.dirs(session)
        parts = []
        for label, d in (("全局", g), ("本專案", p)):
            if not d:
                continue
            lines = (d / INDEX).read_text(encoding="utf-8", errors="replace").splitlines()
            body = [ln for ln in lines if ln.strip() and not ln.startswith("# ")][:INDEX_MAX_LINES]
            parts.append(f"### {label}記憶（{d}）\n" + ("\n".join(body) if body else "（空）"))
        text = "\n".join(parts)
        return text[:max_chars] + ("\n……（索引過長已截斷）" if len(text) > max_chars else "")

    def write_memory(self, session, title, content, scope="project", kind="note", tags=""):
        g, p = self.dirs(session)
        d = p if scope == "project" and p else g
        name = slugify(title) + ".md"
        f = d / name
        i = 2
        while f.exists() and not f.read_text(encoding="utf-8", errors="ignore").startswith(f"---\nname: {slugify(title)}"):
            f = d / f"{slugify(title)}-{i}.md"
            i += 1
        desc = re.sub(r"\s+", " ", content).strip()[:80]
        fm = f"---\nname: {f.stem}\ndescription: {desc}\ntype: {kind}\ntags: {tags}\nupdated: {time.strftime('%Y-%m-%d')}\n---\n\n"
        f.write_text(fm + content.strip() + "\n", encoding="utf-8")
        idx = d / INDEX
        lines = idx.read_text(encoding="utf-8").splitlines()
        entry = f"- [{title}]({f.name}) — {desc[:60]}"
        lines = [ln for ln in lines if f"]({f.name})" not in ln] + [entry]
        idx.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        self.sync(session)
        row = self.store.db.execute("SELECT id FROM memories WHERE kind='file' AND title=?", (self._rel(f),)).fetchone()
        return f, (row[0] if row else None)

    @staticmethod
    def _rel(f):
        return str(f.relative_to(WS)).replace("\\", "/")

    def sync(self, session):
        """把記憶檔案同步進全文索引（只處理有變化的檔案）。"""
        g, p = self.dirs(session)
        for tier, d in (("L3", g), ("L2", p)):
            if not d:
                continue
            seen = set()
            for f in d.glob("*.md"):
                if f.name == INDEX:
                    continue
                rel = self._rel(f)
                seen.add(rel)
                mt = f.stat().st_mtime
                if self._mtimes.get(rel) == mt:
                    continue
                text = f.read_text(encoding="utf-8", errors="replace")
                body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S).strip()
                desc = (re.search(r"^description:\s*(.*)$", text, re.M) or [None, ""])[1]
                row = self.store.db.execute("SELECT id FROM memories WHERE kind='file' AND title=?", (rel,)).fetchone()
                tok = self.llm.count(body)
                if row:
                    self.store.update_memory(row[0], content=body, tags=f"file {desc}", tokens=tok, accessed=time.time())
                else:
                    self.store.add_memory(tier, "file", body, title=rel, tags=f"file {desc}", session_id=session["id"],
                                          project=session["project"] if tier == "L2" else None, tokens=tok)
                self._mtimes[rel] = mt
            prefix = self._rel(d) + "/"
            for row in self.store.db.execute("SELECT id, title FROM memories WHERE kind='file' AND title LIKE ?", (prefix + "%",)).fetchall():
                if row[1] not in seen and "/" not in row[1][len(prefix):]:
                    self.store.delete_memory(row[0])
                    self._mtimes.pop(row[1], None)
