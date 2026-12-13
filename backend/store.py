import sqlite3,json,uuid
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime,timezone

class Store:
    def __init__(self,path):
        self.path=path
        self.cloud=None
        parent=Path(path).expanduser().parent
        parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_events_kind_ts ON events(kind,ts)")
            columns={row[1] for row in db.execute("PRAGMA table_info(events)")}
            if "event_key" not in columns: db.execute("ALTER TABLE events ADD COLUMN event_key TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_event_key ON events(event_key) WHERE event_key IS NOT NULL")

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

    def set_cloud(self,cloud):
        self.cloud=cloud

    def import_cloud_events(self,events):
        imported=0
        with self.connect() as db:
            for event in events:
                key=event.get("event_key")
                if not key: continue
                cur=db.execute("INSERT OR IGNORE INTO events(ts,kind,payload,event_key) VALUES(?,?,?,?)",
                    (event["ts"],event["kind"],json.dumps(event["payload"],default=str),key))
                imported+=cur.rowcount
        return imported

    def log(self,kind,payload):
        ts=datetime.now(timezone.utc).isoformat(); key=str(uuid.uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO events(ts,kind,payload,event_key) VALUES(?,?,?,?)",
                (ts,kind,json.dumps(payload,default=str),key))
        if self.cloud and self.cloud.enabled:
            try: self.cloud.append_event(kind,payload,ts,key)
            except Exception as exc: self.cloud.last_error=str(exc)
        return ts

    def recent(self,limit=100):
        with self.connect() as db:
            rows=db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
        return [dict(r) for r in rows]

    def daily_review_summary(self,limit=100,trades=None):
        """Summarize one explicitly selected paper-account history when supplied.

        The append-only event table can span multiple paper-account resets. Callers
        that have the live broker snapshot must pass its trades so AI/research
        metrics never combine outcomes from different account lifecycles.
        """
        bounded_limit=max(1,min(int(limit),500))
        if trades is None:
            with self.connect() as db:
                rows=db.execute("SELECT ts,payload FROM events WHERE kind='trade' ORDER BY id DESC LIMIT ?",(bounded_limit,)).fetchall()
            source=[]
            for row in reversed(rows):
                try:
                    item=json.loads(row["payload"])
                    source.append({**item,"closed_at":item.get("closed_at") or row["ts"]})
                except (TypeError,ValueError):
                    continue
        else:
            source=[item for item in list(trades)[-bounded_limit:] if isinstance(item,dict)]
        trades=[]
        for item in source:
            try:
                pnl=float(item.get("pnl"))
                if not __import__("math").isfinite(pnl):
                    continue
                trades.append({"closed_at":item.get("closed_at"),"symbol":item.get("symbol"),
                    "strategy":item.get("strategy"),"side":item.get("side"),
                    "pnl":pnl,"reason":item.get("reason")})
            except (TypeError,ValueError,OverflowError):
                continue
        count=len(trades);wins=sum(t["pnl"]>0 for t in trades);losses=sum(t["pnl"]<0 for t in trades)
        gross_profit=sum(t["pnl"] for t in trades if t["pnl"]>0)
        gross_loss=abs(sum(t["pnl"] for t in trades if t["pnl"]<0))
        by_strategy={}
        for t in trades:
            key=t["strategy"] or "unknown";g=by_strategy.setdefault(key,{"trades":0,"wins":0,"net_pnl":0.0})
            g["trades"]+=1;g["wins"]+=int(t["pnl"]>0);g["net_pnl"]+=t["pnl"]
        for g in by_strategy.values():
            g["win_rate"]=round(g["wins"]/g["trades"],4) if g["trades"] else 0
            g["net_pnl"]=round(g["net_pnl"],2)
        return {"closed_trades":count,"wins":wins,"losses":losses,"win_rate":round(wins/count,4) if count else 0,
            "net_pnl":round(sum(t["pnl"] for t in trades),2),
            "profit_factor":round(gross_profit/gross_loss,3) if gross_loss else (None if not gross_profit else "undefined_no_losses"),
            "by_strategy":by_strategy,"recent_trades":trades[-50:],
            "warning":"Small samples are not statistically reliable. Results are simulated paper trades only."}

    def last_event(self,kind):
        with self.connect() as db:
            row=db.execute("SELECT ts,payload FROM events WHERE kind=? ORDER BY id DESC LIMIT 1",(kind,)).fetchone()
        return dict(row) if row else None

    def portfolio_history(self,limit=500):
        with self.connect() as db:
            rows=db.execute("SELECT ts,payload FROM events WHERE kind='portfolio_snapshot' ORDER BY id DESC LIMIT ?",
                            (max(1,min(int(limit),2000)),)).fetchall()
        samples=[]
        for row in reversed(rows):
            try:
                item=json.loads(row["payload"])
                samples.append({"ts":row["ts"],"equity":float(item["equity"]),
                                "cash":float(item.get("cash",0)),
                                "drawdown":float(item.get("drawdown",0)),
                                "open_positions":int(item.get("open_positions",0))})
            except (KeyError,TypeError,ValueError):
                continue
        return samples

    def last_daily_review(self):
        with self.connect() as db:
            row=db.execute("SELECT ts,payload FROM events WHERE kind='ai_daily_review' ORDER BY id DESC LIMIT 1").fetchone()
        if not row:return None
        try:return {"ts":row["ts"],**json.loads(row["payload"])}
        except (TypeError,ValueError):return {"ts":row["ts"]}

    def pattern_memory(self,trades=None):
        """Build strategy patterns from one account, not the lifetime event archive."""
        if trades is None:
            with self.connect() as db:
                rows=db.execute("SELECT payload FROM events WHERE kind='trade' ORDER BY id ASC").fetchall()
            source=[]
            for row in rows:
                try: source.append(json.loads(row["payload"]))
                except (TypeError,ValueError): continue
        else:
            source=[item for item in trades if isinstance(item,dict)]
        groups={}
        for trade in source:
            try:
                pnl=float(trade.get("pnl"))
                if not __import__("math").isfinite(pnl): continue
            except (TypeError,ValueError,OverflowError):
                continue
            key=(trade.get("strategy","unknown"),trade.get("symbol","unknown"))
            g=groups.setdefault(key,{"strategy":key[0],"symbol":key[1],"trades":0,"wins":0,"net_pnl":0.0})
            g["trades"]+=1;g["wins"]+=int(pnl>0);g["net_pnl"]+=pnl
        result=[]
        for g in groups.values():
            g["win_rate"]=round(g["wins"]/g["trades"],4) if g["trades"] else 0
            g["net_pnl"]=round(g["net_pnl"],2);result.append(g)
        return sorted(result,key=lambda x:(x["strategy"],x["symbol"]))


    def ai_quota_usage_today(self,provider,day):
        """Aggregate persisted external-AI request/token usage for one UTC day."""
        with self.connect() as db:
            rows=db.execute(
                "SELECT ts,payload FROM events WHERE kind='ai_quota_usage' AND ts>=? ORDER BY ts ASC",
                (day+"T00:00:00+00:00",)
            ).fetchall()
        requests=0
        tokens=0
        latest_limits={}
        latest_at=None
        latest_status=None
        for row in rows:
            try:
                payload=json.loads(row["payload"])
                if payload.get("provider")!=provider:
                    continue
                requests+=1
                value=(payload.get("usage") or {}).get("total_tokens")
                if isinstance(value,(int,float)) and value>0:
                    tokens+=int(value)
                latest_status=payload.get("status")
                if payload.get("rate_limits") or latest_status=="rate_limited":
                    latest_limits=payload.get("rate_limits") or {}
                    latest_at=row["ts"]
            except (TypeError,ValueError):
                continue
        return {"requests":requests,"tokens":tokens,"provider_reported_limits":latest_limits,"provider_reported_at":latest_at,"provider_last_status":latest_status}
