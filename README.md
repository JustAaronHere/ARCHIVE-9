# Archive-9

A local-first personal knowledge database for collecting, organizing, searching, and exporting research, documents, notes, references, and useful information.

Your data lives in one SQLite file on your own device. No accounts, no cloud, no dependencies beyond Python 3.8+.

## Run it

```bash
python3 server.py          # http://127.0.0.1:8999
python3 server.py 9000     # custom port
```

Your database is created at `data/archive9.db`. Back it up by copying that file.

## What's in v0.1

- Records with a type (note, snippet, link, reference, document), category, tags, optional link, and content
- Search across title, content, tags, link and category. Every word must match, and title matches rank first
- Filter by category, tag, or type; press `/` to jump to search
- Dashboard with totals, recent activity, and category breakdown
- Markdown export for a single record, the current filtered view, or everything
- Local only: binds to 127.0.0.1 and rejects other Host headers

## Layout

```
server.py        HTTP server, JSON API, SQLite (standard library only)
static/          index.html, app.css, app.js (no build step)
data/            your database (git-ignored)
```

## API

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET | `/api/records?q=&category=&tag=&kind=` | Search and list |
| POST | `/api/records` | Create |
| GET / PUT / DELETE | `/api/records/<id>` | Read, update, delete |
| GET | `/api/stats` | Dashboard data |
| GET | `/api/export[?filters]` | Markdown export of a collection |
| GET | `/api/export/<id>` | Markdown export of one record |

## Ideas for later

SQLite FTS5 ranking, Markdown rendering in the preview, Markdown import, file attachments, backup button.

## License

MIT
