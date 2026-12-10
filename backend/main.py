import asyncio
from pathlib import Path
from contextlib import asynccontextmanager,suppress
from threading import RLock
import hmac
from datetime import datetime,timezone
from fastapi import FastAPI,HTTPException,Query,Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from .config import settings
from .gemini_client import key_pool_status
from .market import MarketData
from .paper import PaperBroker
from .store import Store
from .cloud_store import SupabasePersistence
from .agents import AgentPipeline,gemini_decision_support,gemini_committee_review
from .strategy import Signal
from .backtest import run_backtest
from .news import headlines
from .ai import advise,daily_review
from .optimizer import propose_experiments,evaluate_experiments
from .quant_research import multi_timeframe_analysis,trade_review,portfolio_allocation
from .research_lab import (monte_carlo_trade_paths,walk_forward_validation,
    train_direction_baseline,stress_test_positions,portfolio_risk_metrics)
from .telegram import notify

settings.validate()
cloud_store=SupabasePersistence(settings.supabase_url,settings.supabase_secret_key)
store=Store(settings.database_path);store.set_cloud(cloud_store);market_data=MarketData();pipeline=AgentPipeline()
broker=PaperBroker(settings.initial_balance,settings.fee_rate,settings.spread_bps,settings.slippage_bps,
 settings.risk_per_trade,settings.max_exposure,settings.max_daily_loss,settings.max_drawdown)
broker_lock=RLock()

def persist_broker_state():
    if not cloud_store.enabled: return False
    try:
        with broker_lock: snapshot=broker.export_state()
        cloud_store.save_state(snapshot)
        return True
    except Exception as exc:
        cloud_store.last_error=str(exc)
        return False

async def run_daily_ai_review():
    summary=store.daily_review_summary()
    report=await daily_review(summary,settings.gemini_model,settings.gemini_api_keys)
    store.log("ai_daily_review",report)
    return report

async def run_ai_experiment_cycle():
    summary=store.daily_review_summary(limit=200)
    if summary.get("closed_trades",0)<10:
        result={"status":"insufficient_trade_history","experiments":[],"closed_trades":summary.get("closed_trades",0),
                "note":"Se necesitan al menos 10 operaciones cerradas para proponer experimentos."}
    else:
        proposals=await propose_experiments(summary,settings.gemini_model,settings.gemini_api_keys)
        result=evaluate_experiments(market_data,list(settings.scan_symbols),settings.scan_market,settings.scan_timeframe,
            settings.initial_balance,settings.fee_rate,settings.spread_bps,settings.slippage_bps,
            settings.risk_per_trade,proposals)
        result["status"]="completed"
        result["closed_trades"]=summary["closed_trades"]
    store.log("ai_experiment_cycle",result)
    return result

def last_ai_experiment_cycle():
    for event in store.recent(200):
        if event.get("kind")=="ai_experiment_cycle":
            try:
                import json
                return {"ts":event["ts"],**json.loads(event["payload"])}
            except (KeyError,ValueError,TypeError):
                return {"ts":event.get("ts"),"status":"unreadable"}
    return None

async def daily_ai_review_loop():
    while True:
        try:
            now=datetime.now(timezone.utc)
            last=store.last_daily_review()
            last_date=(last or {}).get("ts","")[:10]
            if (settings.ai_daily_review_enabled and settings.gemini_api_keys
                    and now.hour==23 and now.minute>=55 and last_date!=now.date().isoformat()
                    and store.daily_review_summary().get("closed_trades",0)>0):
                await run_daily_ai_review()
                await run_ai_experiment_cycle()
        except Exception as exc:
            store.log("ai_daily_review_error",{"error":str(exc)})
        await asyncio.sleep(60)

AUTO_SCAN_UNIVERSE = {
    "crypto": ("BTC/USD","ETH/USD","SOL/USD","BNB/USD","XRP/USD","ADA/USD","DOGE/USD","AVAX/USD","LINK/USD","LTC/USD"),
    "forex": ("EURUSD=X","GBPUSD=X","USDJPY=X","AUDUSD=X","USDCAD=X","USDCHF=X","NZDUSD=X","EURGBP=X","EURJPY=X","GBPJPY=X"),
    "stock": ("AAPL","MSFT","NVDA","AMZN","GOOGL","META","TSLA","JPM","NFLX","AMD"),
    "etf": ("SPY","QQQ","IWM","DIA","VTI","VOO","EFA","GLD","TLT","XLF"),
    "commodity": ("GC=F","SI=F","CL=F","NG=F","HG=F","ZC=F","ZW=F","KC=F"),
    "index": ("^GSPC","^DJI","^IXIC","^RUT","^FTSE","^GDAXI","^FCHI","^N225"),
}

def automatic_scan_universe():
    """Return every configured market watchlist, retaining custom symbols as additions."""
    universe={market:list(symbols) for market,symbols in AUTO_SCAN_UNIVERSE.items()}
    if settings.scan_market in universe:
        universe[settings.scan_market]=list(dict.fromkeys(
            [*universe[settings.scan_market],*settings.scan_symbols]
        ))
    return universe

def scan_all_markets():
    """Run one complete paper scan across all six market categories."""
    timeframe=settings.scan_timeframe
    market_summaries=[]
    for market,symbols in automatic_scan_universe().items():
        try:
            result=scan(symbols,market,timeframe)
            rows=result.get("results",[])
            market_summaries.append({
                "market":market,
                "requested":len(symbols),
                "scanned":len(rows),
                "errors":sum(1 for row in rows if row.get("status")=="error"),
            })
        except Exception as exc:
            market_summaries.append({
                "market":market,"requested":len(symbols),"scanned":0,"errors":len(symbols),
                "error":str(exc),
            })
            store.log("auto_scan_market_error",{"market":market,"error":str(exc)})
    summary={
        "timeframe":timeframe,
        "markets":market_summaries,
        "total_requested":sum(item["requested"] for item in market_summaries),
        "total_scanned":sum(item["scanned"] for item in market_summaries),
        "total_errors":sum(item["errors"] for item in market_summaries),
    }
    store.log("auto_scan_cycle",summary)
    return summary

async def auto_scan_loop():
    while True:
        try:
            await asyncio.to_thread(scan_all_markets)
        except Exception as exc:
            store.log("auto_scan_error",{"error":str(exc)})
        await asyncio.sleep(settings.scan_interval_seconds)

@asynccontextmanager
async def lifespan(app):
    if cloud_store.enabled:
        restore_errors=[]
        try:
            store.import_cloud_events(cloud_store.load_events())
        except Exception as exc:
            restore_errors.append("event history: "+str(exc))
        try:
            snapshot=cloud_store.load_state()
            if snapshot:
                with broker_lock: broker.restore_state(snapshot)
            else:
                persist_broker_state()
        except Exception as exc:
            restore_errors.append("broker snapshot: "+str(exc))
        if restore_errors:
            cloud_store.last_error="; ".join(restore_errors)
    tasks=[]
    if settings.bot_autorun:tasks.append(asyncio.create_task(auto_scan_loop()))
    if settings.ai_daily_review_enabled and settings.gemini_api_keys:
        tasks.append(asyncio.create_task(daily_ai_review_loop()))
    try:
        yield
    finally:
        for task in tasks:task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
app=FastAPI(title="QUANTFORGE",version="1.2.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=list(settings.cors_origins),allow_credentials=False,allow_methods=["GET","POST","OPTIONS"],allow_headers=["Content-Type","Authorization"])
@app.middleware("http")
async def protect_api(request:Request,call_next):
 if request.url.path.startswith("/api/") and request.url.path not in {"/api/health","/api/market"} and request.method!="OPTIONS":
  expected=settings.api_access_token
  supplied=request.headers.get("authorization","")
  if expected and not hmac.compare_digest(supplied,"Bearer "+expected):
   from fastapi.responses import JSONResponse
   return JSONResponse({"detail":"Valid API access token required."},status_code=401)
 return await call_next(request)
static_dir=Path(__file__).parent.parent/"frontend"
if static_dir.exists():app.mount("/static",StaticFiles(directory=static_dir),name="static")

class BacktestRequest(BaseModel):
 symbol:str="BTC/USD";market:str="crypto";timeframe:str="1h";limit:int=Field(500,ge=60,le=2000)
class AdviceRequest(BaseModel):
 signal:dict
 context:str=""

class DecisionSupportRequest(BaseModel):
 signals:list[dict]
 context:str=""

class MultiTimeframeRequest(BaseModel):
 symbol:str="BTC/USD"
 market:str="crypto"
 timeframes:list[str]=Field(default_factory=lambda:["15m","1h","1d"],min_length=1,max_length=4)

class AllocationRequest(BaseModel):
 market:str="crypto"
 symbols:list[str]=Field(min_length=2,max_length=20)
 timeframe:str="1h"

class ResearchModelRequest(BaseModel):
 symbol:str="BTC/USD"
 market:str="crypto"
 timeframe:str="1h"
 limit:int=Field(500,ge=120,le=2000)

@app.get("/",response_class=HTMLResponse)
def home():
 p=static_dir/"index.html"
 return p.read_text(encoding="utf-8") if p.exists() else "<h1>QUANTFORGE API</h1>"

@app.get("/api/health")
def health():return {"status":"ok","mode":"paper-only","live_trading":False,"autorun":settings.bot_autorun,"auth_required":bool(settings.api_access_token),"version":"1.2.0"}

@app.get("/api/persistence")
def persistence_status():
 return {**cloud_store.status(),"configured":cloud_store.enabled,"storage":"supabase" if cloud_store.enabled else "local-only","mode":"paper-only"}

@app.get("/api/config")
def public_config():
 return {"risk_per_trade":settings.risk_per_trade,"max_exposure":settings.max_exposure,"max_daily_loss":settings.max_daily_loss,"max_drawdown":settings.max_drawdown,"paper_mode":settings.paper_mode,"live_trading_enabled":settings.live_trading_enabled}

@app.get("/api/state")
def state():
 with broker_lock:return {**broker.state(),"autorun":settings.bot_autorun,"scan_interval_seconds":settings.scan_interval_seconds}

@app.get("/api/portfolio/valuation")
def portfolio_valuation():
    with broker_lock:
        positions=list(broker.positions.values())
        fallback_marks=dict(broker.marks)
        cash=broker.cash
        initial_balance=broker.initial_balance
        transaction_cost=broker.cost
        fee_rate=broker.fee
    marks={}
    enriched=[]
    for position in positions:
        price=fallback_marks.get(position.symbol,position.entry)
        fresh=False
        try:
            frame=market_data.candles(position.symbol,getattr(position,"market","crypto"),"1m",60)
            if not frame.empty:
                price=float(frame.close.iloc[-1])
                fresh=True
        except Exception:
            pass
        marks[position.symbol]=price
        direction=1 if position.side=="long" else -1
        gross=(price-position.entry)*position.quantity*direction
        exit_price=price*(1-transaction_cost if position.side=="long" else 1+transaction_cost)
        exit_fee=abs(exit_price*position.quantity)*fee_rate
        net=gross-position.entry_fee-exit_fee
        enriched.append({"symbol":position.symbol,"market":getattr(position,"market","crypto"),"side":position.side,"quantity":position.quantity,
            "entry":position.entry,"mark_price":price,"unrealized_pnl":net,"price_fresh":fresh})
    equity=cash+sum(p.margin+(marks.get(p.symbol,p.entry)-p.entry)*p.quantity*(1 if p.side=="long" else -1) for p in positions)
    total_pnl=equity-initial_balance
    return {"cash":round(cash,2),"equity":round(equity,2),"initial_balance":initial_balance,
        "total_pnl":round(total_pnl,2),"total_return_pct":round(total_pnl/max(initial_balance,1)*100,4),
        "unrealized_pnl":round(sum(p["unrealized_pnl"] for p in enriched),2),
        "open_positions":enriched,"updated_at":datetime.now(timezone.utc).isoformat()}

@app.get("/api/autorun")
def autorun_status():
 universe=automatic_scan_universe()
 return {"enabled":settings.bot_autorun,"interval_seconds":settings.scan_interval_seconds,
         "symbols":settings.scan_symbols,"market":settings.scan_market,"timeframe":settings.scan_timeframe,
         "scan_scope":"all_markets","markets":{market:symbols for market,symbols in universe.items()},
         "total_symbols":sum(len(symbols) for symbols in universe.values())}


@app.post("/api/analysis/multi-timeframe")
def multi_timeframe(req:MultiTimeframeRequest):
 allowed={"15m","1h","1d"}
 if len(set(req.timeframes))!=len(req.timeframes) or any(t not in allowed for t in req.timeframes):
  raise HTTPException(400,"Use unique timeframes from 15m, 1h, 1d.")
 frames={};errors={}
 for timeframe in req.timeframes:
  try:frames[timeframe]=market_data.candles(req.symbol,req.market,timeframe,300)
  except Exception as exc:errors[timeframe]=str(exc)
 result=multi_timeframe_analysis(frames)
 result.update({"symbol":req.symbol,"market":req.market,"errors":errors,"advisory_only":True})
 return result

@app.get("/api/performance/analytics")
def performance_analytics():
 with broker_lock:trades=list(broker.trades)
 return trade_review(trades,settings.initial_balance)

@app.post("/api/portfolio/allocation")
def portfolio_allocation_preview(req:AllocationRequest):
 frames={};errors={}
 for symbol in req.symbols:
  try:frames[symbol]=market_data.candles(symbol,req.market,req.timeframe,300)
  except Exception as exc:errors[symbol]=str(exc)
 result=portfolio_allocation(frames)
 result.update({"market":req.market,"timeframe":req.timeframe,"requested_symbols":req.symbols,
                "data_errors":errors,"advisory_only":True})
 return result


@app.post("/api/research/direction-model")
def direction_model(req:ResearchModelRequest):
 try:
  frame=market_data.candles(req.symbol,req.market,req.timeframe,req.limit)
  result=train_direction_baseline(frame)
  result.update({"symbol":req.symbol,"market":req.market,"timeframe":req.timeframe})
  store.log("research_direction_model",{"symbol":req.symbol,"market":req.market,"result":result})
  return result
 except Exception as exc:raise HTTPException(502,f"Research model could not run: {exc}")

@app.post("/api/research/walk-forward")
def walk_forward(req:ResearchModelRequest):
 try:
  frame=market_data.candles(req.symbol,req.market,req.timeframe,req.limit)
  result=walk_forward_validation(frame,settings.initial_balance,settings.fee_rate,
      settings.spread_bps,settings.slippage_bps,settings.risk_per_trade)
  result.update({"symbol":req.symbol,"market":req.market,"timeframe":req.timeframe})
  store.log("research_walk_forward",{"symbol":req.symbol,"market":req.market,"result":result})
  return result
 except Exception as exc:raise HTTPException(502,f"Walk-forward validation could not run: {exc}")

@app.get("/api/research/monte-carlo")
def research_monte_carlo():
 with broker_lock:trades=list(broker.trades)
 return monte_carlo_trade_paths(trades,broker.initial_balance)

@app.get("/api/research/stress-test")
def research_stress_test():
 with broker_lock:
  positions=[{"side":p.side,"entry":p.entry,"quantity":p.quantity} for p in broker.positions.values()]
 return stress_test_positions(positions)

@app.post("/api/research/portfolio-risk")
def research_portfolio_risk(req:AllocationRequest):
 frames={};errors={}
 for symbol in req.symbols:
  try:frames[symbol]=market_data.candles(symbol,req.market,req.timeframe,300)
  except Exception as exc:errors[symbol]=str(exc)
 result=portfolio_risk_metrics(frames)
 result.update({"market":req.market,"timeframe":req.timeframe,"data_errors":errors,"advisory_only":True})
 return result

@app.get("/api/events")
def events(limit:int=50):return store.recent(max(1,min(limit,200)))

@app.get("/api/news")
def news(limit:int=20):return headlines(limit=max(1,min(limit,50)))

@app.get("/api/memory")
def memory():return {"patterns":store.pattern_memory(),"note":"Historical paper-trade outcomes only; small samples are not statistically reliable."}

@app.post("/api/advice")
async def advice(req:AdviceRequest):return await advise(req.signal,req.context)

@app.get("/api/agents")
def agent_status():
 agents=[
  {"id":"market_validation","name":"Market Validation","status":"active","mode":"automatic"},
  {"id":"strategy_ensemble","name":"Strategy Ensemble","status":"active","mode":"automatic"},
  {"id":"strategy_router","name":"Strategy Router","status":"active","mode":"automatic"},
  {"id":"risk_review","name":"Risk Review","status":"active","mode":"automatic"},
  {"id":"market_regime","name":"Market Regime","status":"active","mode":"automatic"},
  {"id":"anomaly_detection","name":"Anomaly Detection","status":"active","mode":"automatic"},
  {"id":"correlation_analysis","name":"Correlation Analysis","status":"active","mode":"automatic"},
  {"id":"news_analysis","name":"News Analysis","status":"active","mode":"automatic"},
  {"id":"sentiment_analysis","name":"Sentiment Analysis","status":"active","mode":"automatic"},
  {"id":"position_supervisor","name":"Position Supervisor","status":"active","mode":"dual_confirmation_paper_exit"},
  {"id":"volatility_forecast","name":"Volatility Forecast","status":"active","mode":"automatic_estimate"},
  {"id":"liquidity_proxy","name":"Liquidity Proxy","status":"active","mode":"automatic_proxy_only"},
  {"id":"pattern_recognition","name":"Pattern Recognition","status":"active","mode":"automatic"},
  {"id":"execution_quality","name":"Execution Quality","status":"active","mode":"automatic_estimate"},
  {"id":"black_swan_risk","name":"Black Swan Risk","status":"active","mode":"automatic_heuristic"},
  {"id":"portfolio_allocation","name":"Portfolio Allocation","status":"active","mode":"automatic_advisory"},
  {"id":"trade_review","name":"Trade Review","status":"active","mode":"automatic"},
  {"id":"multi_timeframe","name":"Multi-Timeframe Analysis","status":"active","mode":"on_demand"},
  {"id":"gemini_decision_support","name":"Gemini Decision Support","status":"active" if settings.gemini_api_keys else "not_configured","mode":"on_demand"},
  {"id":"ai_committee","name":"Gemini Multi-Perspective Committee","status":"active" if settings.gemini_api_keys else "not_configured","mode":"on_demand_four_requests"},
  {"id":"order_flow","name":"Order Flow","status":"unavailable","mode":"requires_trade_tape_or_order_book"},
  {"id":"macro_economics","name":"Macro Economics","status":"unavailable","mode":"requires_economic_calendar_and_fundamental_feed"}
 ]
 return {"total":len(agents),"active":sum(a["status"]=="active" for a in agents),"agents":agents,
         "safety":"paper-only; proxy and advisory agents never override broker risk controls"}

@app.post("/api/ai/decision-support")
async def ai_decision_support(req:DecisionSupportRequest):
 if not settings.gemini_api_keys:raise HTTPException(503,"Configure GEMINI_API_KEY or GEMINI_API_KEY_2 to enable Gemini Decision Support.")
 if not req.signals:raise HTTPException(400,"At least one candidate signal is required.")
 try:
  result=await gemini_decision_support(req.signals,req.context,settings.gemini_model,settings.gemini_api_keys)
  store.log("ai_decision_support",result)
  return result
 except Exception as exc:
  store.log("ai_decision_support_error",{"error":str(exc)})
  raise HTTPException(502,"Gemini Decision Support failed. Check service logs and API quota.")


@app.post("/api/ai/committee")
async def ai_committee(req:DecisionSupportRequest):
 if not settings.gemini_api_keys:raise HTTPException(503,"Configure GEMINI_API_KEY and optional keys 2–4 to enable the AI committee.")
 if not req.signals:raise HTTPException(400,"At least one candidate signal is required.")
 try:
  result=await gemini_committee_review(req.signals,req.context,settings.gemini_model,settings.gemini_api_keys)
  store.log("ai_committee_review",result)
  return result
 except Exception as exc:
  store.log("ai_committee_error",{"error":str(exc)})
  raise HTTPException(502,"Gemini committee review failed. Check service logs and API quota.")

@app.get("/api/ai/keys")
def ai_key_status():
    return key_pool_status(settings.gemini_api_keys)

@app.get("/api/ai/review")
def ai_review_status():
    return {"enabled":settings.ai_daily_review_enabled,"configured":bool(settings.gemini_api_keys),
            "key_pool":key_pool_status(settings.gemini_api_keys), "model":settings.gemini_model,"schedule":"Daily at 23:55 UTC",
            "last_review":store.last_daily_review(),"trade_summary":store.daily_review_summary(limit=100)}

@app.get("/api/ai/experiments")
def ai_experiment_status():
    return {"enabled":settings.ai_daily_review_enabled,"last_cycle":last_ai_experiment_cycle(),
            "policy":"Paper-only experiments; no automatic strategy activation."}

@app.post("/api/ai/experiments")
async def ai_experiments_now():
    if not settings.gemini_api_keys:
        raise HTTPException(503,"Configure GEMINI_API_KEY or GEMINI_API_KEY_2 to enable Gemini experiments.")
    if store.daily_review_summary(limit=200).get("closed_trades",0)<10:
        raise HTTPException(409,"At least 10 closed paper trades are required before experiments.")
    previous=last_ai_experiment_cycle()
    if previous and previous.get("status")=="completed" and previous.get("ts","")[:10]==datetime.now(timezone.utc).date().isoformat():
        return previous
    try:
        return await run_ai_experiment_cycle()
    except Exception as exc:
        store.log("ai_experiment_error",{"error":str(exc)})
        raise HTTPException(502,"AI experiment cycle failed. Check service logs and Gemini API quota.")

@app.post("/api/ai/review")
async def ai_review_now():
    if not settings.gemini_api_keys:
        raise HTTPException(503,"Configure GEMINI_API_KEY or GEMINI_API_KEY_2 in the hosting environment to enable Gemini analysis.")
    last=store.last_daily_review()
    if last and last.get("ts","")[:10]==datetime.now(timezone.utc).date().isoformat():
        return last
    if store.daily_review_summary().get("closed_trades",0)==0:
        raise HTTPException(409,"No completed paper trades are available for analysis yet.")
    try:return await run_daily_ai_review()
    except Exception as exc:
        store.log("ai_daily_review_error",{"error":str(exc)})
        raise HTTPException(502,"Daily AI review failed. Check service logs and Gemini API quota.")

@app.get("/api/market")
def market(symbol:str="BTC/USD",market:str="crypto",timeframe:str="1h",limit:int=300):
 try:
  frame=market_data.candles(symbol,market,timeframe,limit)
  return {"symbol":symbol,"market":market,"timeframe":timeframe,"candles":[
   {"time":str(i),"open":float(r.open),"high":float(r.high),"low":float(r.low),"close":float(r.close),"volume":float(r.volume)}
   for i,r in frame.iterrows()]}
 except Exception as exc:raise HTTPException(502,f"Market data unavailable: {exc}")

@app.post("/api/backtest")
def backtest(req:BacktestRequest):
 try:
  frame=market_data.candles(req.symbol,req.market,req.timeframe,req.limit)
  result=run_backtest(frame,settings.initial_balance,settings.fee_rate,settings.spread_bps,settings.slippage_bps,settings.risk_per_trade)
  store.log("backtest",{"symbol":req.symbol,"market":req.market,"timeframe":req.timeframe,"result":result})
  return result
 except Exception as exc:raise HTTPException(502,f"Backtest could not run: {exc}")

def _scan_impl(symbols:list[str]=["BTC/USD","ETH/USD","SOL/USD"],market:str="crypto",timeframe:str="1h"):
 if not 1<=len(symbols)<=20:raise HTTPException(400,"Scan requires 1–20 symbols.")
 results=[];frames={};errors={}
 headline_data=headlines(limit=20);news_items=headline_data.get("items",[])
 for symbol in symbols:
  try:frames[symbol]=market_data.candles(symbol,market,timeframe,300)
  except Exception as exc:errors[symbol]=str(exc)
 for symbol in symbols:
  try:
   if symbol in errors:raise RuntimeError(errors[symbol])
   frame=frames[symbol]
   analysis=pipeline.run(frame,symbol,market_frames=frames,news_items=news_items,position=broker.positions.get(symbol),open_positions=broker.positions,closed_trades=broker.trades[-200:],execution_costs={"fee_rate":settings.fee_rate,"spread_bps":settings.spread_bps,"slippage_bps":settings.slippage_bps},initial_balance=broker.initial_balance,market=market)
   # Hard stop/target first; the supervisor may close a paper position only on dual confirmation.
   if len(frame)>1:closed=broker.mark(symbol,float(frame.close.iloc[-2]))
   else:closed=None
   supervision=analysis.get("specialists",{}).get("position_supervisor",{})
   if not closed and symbol in broker.positions and supervision.get("automatic_exit_eligible"):
    closed=broker.close(symbol,float(frame.close.iloc[-2]),"supervisor_early_exit")
   selected=analysis["selected_signal"]
   item={**analysis,"status":"error" if analysis.get("error") else "ok","closed_position":closed}
   if selected and not closed:
    store.log("signal",item)
    gate=item.get("specialist_gate",{"allowed":True,"reasons":[]})
    if not gate.get("allowed",True):
     item["paper_execution"]={"opened":False,"reason":"; ".join(gate.get("reasons",[]))}
    elif not broker.paused and not broker.lock_reason:
     item["paper_execution"]=broker.open(Signal(**selected))
    else:
     item["paper_execution"]={"opened":False,"reason":broker.lock_reason or "Trading paused."}
    store.log("paper_order",{"symbol":symbol,"result":item["paper_execution"]})
    if item["paper_execution"].get("opened"):
      try:notify(f"QUANTFORGE PAPER: {selected['side'].upper()} {symbol} | {selected['strategy']} | entry {selected['price']:.6f} | stop {selected['stop']:.6f} | target {selected['target']:.6f}")
      except Exception as exc:store.log("telegram_error",{"symbol":symbol,"error":str(exc)})
   if closed and closed.get("closed"):
    store.log("trade",closed)
    try:notify(f"QUANTFORGE PAPER CLOSE: {symbol} | {closed['reason']} | P/L {closed['pnl']:.2f}")
    except Exception as exc:store.log("telegram_error",{"symbol":symbol,"error":str(exc)})
   results.append(item)
  except Exception as exc:results.append({"symbol":symbol,"status":"error","error":str(exc)})
 store.log("scan",{"market":market,"timeframe":timeframe,"results":results})
 return {"results":results,"state":broker.state(),"agent_count":17}

@app.post("/api/scan")
def scan(symbols:list[str]=Query(default=["BTC/USD","ETH/USD","SOL/USD"]),market:str="crypto",timeframe:str="1h"):
 with broker_lock:
  result=_scan_impl(symbols,market,timeframe)
 persist_broker_state()
 return result

@app.post("/api/pause")
def pause():
 with broker_lock:
  broker.paused=True;store.log("control",{"paused":True})
 persist_broker_state()
 return {"paused":True}

@app.post("/api/resume")
def resume():
 with broker_lock:
  if broker.lock_reason:raise HTTPException(409,f"Risk lock cannot be bypassed: {broker.lock_reason}")
  broker.paused=False;store.log("control",{"paused":False})
 persist_broker_state()
 return {"paused":False}

@app.post("/api/close/{symbol:path}")
def close(symbol:str,price:float):
 with broker_lock:
  result=broker.close(symbol,price)
  if result.get("closed"):store.log("trade",result)
 if result.get("closed"):
  persist_broker_state()
  try:notify(f"QUANTFORGE PAPER CLOSE: {symbol} | P/L {result['pnl']:.2f}")
  except Exception as exc:store.log("telegram_error",{"symbol":symbol,"error":str(exc)})
 return result
