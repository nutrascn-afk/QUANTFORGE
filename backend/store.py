import sqlite3,json
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime,timezone

class Store:
    def __init__(self,path):
        self.path=path
        parent=Path(path).expanduser().parent
        parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_events_kind_ts ON events(kind,ts)")

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        db.row_factory=sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def log(self,kind,payload):
        with self.connect() as db:
            db.execute("INSERT INTO events(ts,kind,payload) VALUES(?,?,?)",
                (datetime.now(timezone.utc).isoformat(),kind,json.dumps(payload,default=str)))

    def recent(self,limit=100):
        with self.connect() as db:
            rows=db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
        return [dict(r) for r in rows]

    def pattern_memory(self):
        with self.connect() as db:
            rows=db.execute("SELECT payload FROM events WHERE kind='trade' ORDER BY id ASC").fetchall()
        groups={}
        for row in rows:
            try:trade=json.loads(row["payload"])
            except (TypeError,ValueError):continue
            key=(trade.get("strategy","unknown"),trade.get("symbol","unknown"))
            g=groups.setdefault(key,{"strategy":key[0],"symbol":key[1],"trades":0,"wins":0,"net_pnl":0.0})
            pnl=float(trade.get("pnl",0));g["trades"]+=1;g["wins"]+=int(pnl>0);g["net_pnl"]+=pnl
        result=[]
        for g in groups.values():
            g["win_rate"]=round(g["wins"]/g["trades"],4) if g["trades"] else 0
            g["net_pnl"]=round(g["net_pnl"],2);result.append(g)
        return sorted(result,key=lambda x:(x["strategy"],x["symbol"]))
