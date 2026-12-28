"""SQLite: mỗi dự án một dòng, các phần chỉnh sửa lưu JSON theo từng cột để không ghi đè lẫn nhau."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from . import config

JSON_COLS = {"info", "segments", "regions", "cuts", "style", "voice", "music", "canvas", "context", "warnings", "job"}
COLS = {"name", "source", "status", "stage", "stage_at", "progress", "message", "error", "output_at", "rate", *JSON_COLS}
LIGHT = "id,name,source,created,status,stage,stage_at,progress,message,error,output_at,edited_at,info,voice,warnings,job,total,done"
EDITS = {"segments", "regions", "cuts", "rate", "style", "voice", "music", "canvas"}  # đổi những phần này thì bản đã xuất thành bản cũ
# own: chữ đặt đúng chỗ chữ gốc trên hình thì giữ luôn màu của chữ gốc
DEFAULT_STYLE = {"size": 6.6, "color": "#ffffff", "outline_color": "#000000", "outline": 3.0,
                 "bold": True, "box": False, "y": 92.0, "own": True}


@contextmanager
def _conn():
    c = sqlite3.connect(config.DATA / "app.db", timeout=15)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def init() -> None:
    config.ensure_dirs()
    with _conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS projects(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL, created REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'new', stage TEXT NOT NULL DEFAULT '', progress REAL NOT NULL DEFAULT 0,
            message TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', output_at REAL,
            info TEXT NOT NULL DEFAULT '{}', segments TEXT NOT NULL DEFAULT '[]', regions TEXT NOT NULL DEFAULT '[]',
            cuts TEXT NOT NULL DEFAULT '[]', style TEXT NOT NULL DEFAULT '{}', context TEXT NOT NULL DEFAULT '{}',
            warnings TEXT NOT NULL DEFAULT '[]')""")
        have = {r["name"] for r in c.execute("PRAGMA table_info(projects)")}
        # job: việc đang làm hoặc làm dở {kind, opt, tries}, để bấm chạy lại và để làm tiếp sau khi mở lại app
        # rate: tốc độ của video khi xuất, so với video gốc
        # total, done: số câu và số câu đã dịch, để danh sách video không phải đọc hết phụ đề
        for col, kind in (("job", "TEXT NOT NULL DEFAULT '{}'"), ("stage_at", "REAL"), ("edited_at", "REAL"),
                          ("total", "INTEGER NOT NULL DEFAULT 0"), ("done", "INTEGER NOT NULL DEFAULT 0"),
                          ("voice", "TEXT NOT NULL DEFAULT '{}'"), ("music", "TEXT NOT NULL DEFAULT '{}'"), ("canvas", "TEXT NOT NULL DEFAULT '{}'"),
                          ("rate", "REAL NOT NULL DEFAULT 1")):
            if col not in have:
                c.execute(f"ALTER TABLE projects ADD COLUMN {col} {kind}")
        c.execute("CREATE TABLE IF NOT EXISTS music(id TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL)")
        if "total" not in have:
            for r in c.execute("SELECT id, segments FROM projects").fetchall():
                c.execute("UPDATE projects SET total=?, done=? WHERE id=?", (*_count(json.loads(r["segments"])), r["id"]))


def _count(segs: list[dict]) -> tuple[int, int]:
    return len(segs), sum(bool(s["vi"].strip()) for s in segs)


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS & d.keys():
        d[k] = json.loads(d[k])
    if "style" in d:
        d["style"] = {**DEFAULT_STYLE, **d["style"]}
    d["voice"] = config.voice(d["voice"])
    if "music" in d:
        d["music"], d["canvas"] = config.music(d["music"]), config.canvas(d["canvas"])
    return d


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def create(pid: str, name: str, source: str, info: dict) -> dict:
    with _conn() as c:
        cfg = config.load()
        c.execute("INSERT INTO projects(id,name,source,created,info,style,voice,music,canvas) VALUES(?,?,?,?,?,?,?,?,?)",
                  (pid, name, source, time.time(), json.dumps(info), *(json.dumps(cfg[k]) for k in ("style", "voice", "music", "canvas"))))
    return get(pid)


def get(pid: str, light: bool = False) -> dict | None:
    """light: bỏ phụ đề và khung che, chỉ lấy phần cần để hiện trạng thái."""
    with _conn() as c:
        r = c.execute(f"SELECT {LIGHT if light else '*'} FROM projects WHERE id=?", (pid,)).fetchone()
    return _row(r) if r else None


def list_all() -> list[dict]:
    with _conn() as c:
        rows = c.execute(f"SELECT {LIGHT} FROM projects ORDER BY created DESC").fetchall()
    return [_row(r) for r in rows]


def update(pid: str, **kw) -> None:
    bad = set(kw) - COLS
    if bad:
        raise ValueError(f"cột lạ: {bad}")
    if "segments" in kw:
        kw["total"], kw["done"] = _count(kw["segments"])
    if EDITS & kw.keys():
        kw["edited_at"] = time.time()
    vals = [json.dumps(v, ensure_ascii=False) if k in JSON_COLS else v for k, v in kw.items()]
    with _conn() as c:
        c.execute(f"UPDATE projects SET {','.join(k + '=?' for k in kw)} WHERE id=?", (*vals, pid))


def claim(pid: str, job: dict) -> bool:
    """Chuyển sang 'queued' nếu dự án đang rảnh; trả False nếu đã có việc chạy."""
    with _conn() as c:
        cur = c.execute("""UPDATE projects SET status='queued', stage='', progress=0, message='Đang chờ tới lượt', error='', job=?
                           WHERE id=? AND status NOT IN ('queued','running')""", (json.dumps(job), pid))
        return cur.rowcount == 1


def cancel_queued(pid: str) -> None:
    with _conn() as c:
        c.execute("UPDATE projects SET status='cancelled', stage='', message='Đã dừng' WHERE id=? AND status='queued'", (pid,))


def unfinished() -> list[dict]:
    """Dự án đang làm dở lúc app tắt."""
    with _conn() as c:
        rows = c.execute("SELECT * FROM projects WHERE status IN ('queued','running') ORDER BY created").fetchall()
    return [_row(r) for r in rows]


def delete(pid: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM projects WHERE id=?", (pid,))


# ---------- nhạc người dùng tự thêm ----------

def _tune(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "name": r["name"], "note": "nhạc bạn thêm", "mine": True}


def tunes() -> list[dict]:
    with _conn() as c:
        return [_tune(r) for r in c.execute("SELECT * FROM music ORDER BY created DESC").fetchall()]


def add_tune(tid: str, name: str) -> dict:
    with _conn() as c:
        c.execute("INSERT INTO music VALUES(?,?,?)", (tid, name, time.time()))
        return _tune(c.execute("SELECT * FROM music WHERE id=?", (tid,)).fetchone())


def delete_tune(tid: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM music WHERE id=?", (tid,))


def tune_users(tid: str) -> list[str]:
    """Tên những video đang bật bản nhạc này."""
    with _conn() as c:
        return [r["name"] for r in c.execute("SELECT name, music FROM projects WHERE music LIKE ?", (f"%{tid}%",)).fetchall()
                if (m := json.loads(r["music"])).get("on") and m.get("track") == tid]
