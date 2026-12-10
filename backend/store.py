import sqlite3,json
from datetime import datetime,timezone

class Store:
    def __init__(self,path):
        self.path=path
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_events_kind_ts ON events(kind,ts)")
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10); db.row_factory=sqlite3.Row; return db
    def log(self,kind,payload):
        with self.connect() as db:
            db.execute("INSERT INTO events(ts,kind,payload) VALUES(?,?,?)",
                (datetime.now(timezone.utc).isoformat(),kind,json.dumps(payload,default=str)))
    def recent(self,limit=100):
        with self.connect() as db:
            rows=db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
        return [dict(r) for r in rows]
