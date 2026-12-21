#!/usr/bin/env python3
"""Archive-9: a local-first personal knowledge database. Standard library only."""
import json, re, sqlite3, sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "archive9.db"
STATIC = ROOT / "static"
KINDS = ("note", "snippet", "link", "reference", "document")
ESC = " ESCAPE '\\'"
LIST_COLS = "id,title,kind,category,tags,url,substr(content,1,220) AS preview,created,updated"
SCHEMA = """
CREATE TABLE IF NOT EXISTS records(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'note',
  category TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  content TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_records_updated ON records(updated);
CREATE INDEX IF NOT EXISTS idx_records_category ON records(category);
"""


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect():
    DB_PATH.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def clean(d):
    title = str(d.get("title", "")).strip()
    if not title:
        raise ValueError("Title is required.")
    tags = []
    for t in re.split(r"[,\n]", str(d.get("tags", ""))):
        t = t.strip().lower()
        if t and t not in tags:
            tags.append(t)
    url = str(d.get("url", "")).strip()
    if url and not re.match(r"https?://", url, re.I):
        raise ValueError("Link must start with http:// or https://")
    return dict(title=title[:300], kind=d.get("kind") if d.get("kind") in KINDS else "note",
                category=str(d.get("category", "")).strip()[:80], tags=",".join(tags),
                url=url[:2000], content=str(d.get("content", "")))


def like(s):
    return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(db, qs, cols=LIST_COLS):
    where, args = [], []
    terms = qs.get("q", "").split()
    for t in terms:  # every term must match somewhere
        where.append("(" + " OR ".join(c + " LIKE ?" + ESC for c in ("title", "content", "tags", "url", "category")) + ")")
        args += [like(t)] * 5
    if qs.get("category"):
        where.append("category = ?"); args.append(qs["category"])
    if qs.get("kind"):
        where.append("kind = ?"); args.append(qs["kind"])
    if qs.get("tag"):
        where.append("(',' || tags || ',') LIKE ?" + ESC); args.append(like("," + qs["tag"] + ","))
    order = "updated DESC, id DESC"
    if terms:  # title hits on the first term rank first
        order = "(title LIKE ?" + ESC + ") DESC, " + order; args.append(like(terms[0]))
    sql = f"SELECT {cols} FROM records" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY " + order
    return db.execute(sql, args).fetchall()


def stats(db):
    week = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    one = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    tags = Counter(t for (r,) in db.execute("SELECT tags FROM records WHERE tags!=''") for t in r.split(","))
    return {
        "total": one("SELECT COUNT(*) FROM records"),
        "week": one("SELECT COUNT(*) FROM records WHERE created>=?", week),
        "categories": [dict(r) for r in db.execute(
            "SELECT category AS name, COUNT(*) AS count FROM records WHERE category!='' GROUP BY category ORDER BY count DESC, name")],
        "tags": [{"name": k, "count": v} for k, v in tags.most_common(30)],
        "recent": [dict(r) for r in db.execute("SELECT id,title,kind,created,updated FROM records ORDER BY updated DESC, id DESC LIMIT 8")],
    }


def to_md(r):
    meta = [f"- Type: {r['kind']}"]
    if r["category"]: meta.append(f"- Category: {r['category']}")
    if r["tags"]: meta.append("- Tags: " + ", ".join(r["tags"].split(",")))
    if r["url"]: meta.append(f"- Link: {r['url']}")
    meta.append(f"- Added: {r['created'][:10]}")
    meta.append(f"- Updated: {r['updated'][:10]}")
    return f"# {r['title']}\n\n" + "\n".join(meta) + "\n\n" + r["content"].strip() + "\n"


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "record"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, code=200):
        self.reply(code, json.dumps(data))

    def payload(self):
        if "json" not in (self.headers.get("Content-Type") or ""):
            raise ValueError("Content-Type must be application/json.")
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

    def handle_any(self, method):
        # Local only: reject other Host headers (blocks DNS rebinding).
        if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return self.json({"error": "Forbidden"}, 403)
        u = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not u.path.startswith("/api/"):
            return self.static(u.path) if method == "GET" else self.json({"error": "Not found"}, 404)
        db = connect()
        try:
            self.api(db, method, u.path, qs)
        except (ValueError, json.JSONDecodeError) as e:
            self.json({"error": str(e)}, 400)
        finally:
            db.close()

    def api(self, db, method, path, qs):
        m = re.fullmatch(r"/api/(records|export)(?:/(\d+))?", path)
        if path == "/api/stats" and method == "GET":
            return self.json(stats(db))
        if not m:
            return self.json({"error": "Not found"}, 404)
        what, rid = m.groups()
        if what == "export" and method == "GET":
            rows = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchall() if rid else search(db, qs, "*")
            if rid and not rows:
                return self.json({"error": "Not found"}, 404)
            name = slug(rows[0]["title"]) if rid else "archive-9-export"
            return self.reply(200, "\n\n---\n\n".join(to_md(r) for r in rows), "text/markdown; charset=utf-8",
                              {"Content-Disposition": f'attachment; filename="{name}.md"'})
        if what != "records":
            return self.json({"error": "Not found"}, 404)
        if not rid:
            if method == "GET":
                return self.json([dict(r) for r in search(db, qs)])
            if method == "POST":
                d, t = clean(self.payload()), now()
                cur = db.execute("INSERT INTO records(title,kind,category,tags,url,content,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                                 (d["title"], d["kind"], d["category"], d["tags"], d["url"], d["content"], t, t))
                db.commit()
                return self.json(dict(db.execute("SELECT * FROM records WHERE id=?", (cur.lastrowid,)).fetchone()), 201)
        else:
            row = db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
            if not row:
                return self.json({"error": "Record not found."}, 404)
            if method == "GET":
                return self.json(dict(row))
            if method == "PUT":
                d = clean(self.payload())
                db.execute("UPDATE records SET title=?,kind=?,category=?,tags=?,url=?,content=?,updated=? WHERE id=?",
                           (d["title"], d["kind"], d["category"], d["tags"], d["url"], d["content"], now(), rid))
                db.commit()
                return self.json(dict(db.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()))
            if method == "DELETE":
                db.execute("DELETE FROM records WHERE id=?", (rid,))
                db.commit()
                return self.json({"deleted": int(rid)})
        self.json({"error": "Method not allowed"}, 405)

    def static(self, path):
        f = (STATIC / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if not f.is_file() or STATIC not in f.parents:
            return self.json({"error": "Not found"}, 404)
        types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
        self.reply(200, f.read_bytes(), types.get(f.suffix, "application/octet-stream") + "; charset=utf-8")

    do_GET = lambda self: self.handle_any("GET")
    do_POST = lambda self: self.handle_any("POST")
    do_PUT = lambda self: self.handle_any("PUT")
    do_DELETE = lambda self: self.handle_any("DELETE")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8999
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Archive-9 is running at http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
