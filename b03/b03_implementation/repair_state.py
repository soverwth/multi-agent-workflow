"""Durable repair journal. Each checkpoint and its events commit together."""
import json
import sqlite3
from contextlib import closing


class RepairState:
    def __init__(self, root):
        root.mkdir(exist_ok=True, parents=True)
        self.db = root / "repairs.sqlite"
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, rev INTEGER, body TEXT)")

    def save(self, job):
        rev = job["rev"]
        doc = json.dumps(dict(job, rev=rev+1), ensure_ascii=False)
        with closing(sqlite3.connect(self.db)) as c, c:
            if rev == 0:
                c.execute("INSERT INTO jobs VALUES (?,1,?)", (job["id"], doc))
            elif not c.execute("UPDATE jobs SET rev=rev+1,body=? WHERE id=? AND rev=?",
                               (doc, job["id"], rev)).rowcount:
                raise RuntimeError("stale recovery")
        job["rev"] += 1

    def read(self, key):
        with closing(sqlite3.connect(self.db)) as c:
            row = c.execute("SELECT body FROM jobs WHERE id=?", (key,)).fetchone()
            if not row:
                raise KeyError(key)
            return json.loads(row[0])

    def recent(self):
        with closing(sqlite3.connect(self.db)) as c:
            return [json.loads(r[0]) for r in c.execute("SELECT body FROM jobs ORDER BY rowid DESC LIMIT 15")]

    def bound(self,key):
        with closing(sqlite3.connect(self.db)) as c:
            row=c.execute("SELECT body FROM jobs WHERE json_extract(body,'$.binding')=?",(key,)).fetchone()
            return json.loads(row[0]) if row else None
