import asyncio
import math
import os
from pathlib import Path
from contextlib import asynccontextmanager,suppress
from copy import deepcopy
from threading import Lock,RLock
import hmac
import hashlib
import json
import pandas as pd
from datetime import datetime,timezone
from fastapi import FastAPI,HTTPException,Query,Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from .config import settings
from .ai_quota import AIQuotaManager
from .gemini_client import key_pool_status, configure_quota_manager
from .market import MarketData
from .paper import PaperBroker
from .store import Store
from .cloud_store import SupabasePersistence
from .agents import AgentPipeline,gemini_decision_support,gemini_committee_review
from .ai_committee import aggregate_ai_committee
from .ai_providers import run_independent_reviews,provider_status,configure_quota_manager as configure_provider_quota_manager,openrouter_key_status
from .ai_intelligence import (build_decision_intelligence,evaluate_committee_history,
    record_and_resolve_forecasts,evaluate_forecast_history)
from .strategy import Signal
from .engine import rebase_signal, resolve_exit
from .backtest import run_backtest, run_intrabar_backtest
from .news import headlines
from .ai import advise,daily_review
from .optimizer import propose_experiments,evaluate_experiments
from .learning import analyse_closed_trades,detect_market_regime_drift,shadow_champion_decision
from .telegram import notify, configure_webhook, verify_webhook_secret
from .agent_telemetry import agent_health_status, build_agent_record
from .quant_research import (historical_scenario_analysis, monte_carlo_trade_paths,
    walk_forward_validation, portfolio_allocation, portfolio_stress_test)
from .indicators import atr
from .risk_engine import portfolio_risk_report
from .position_intelligence import assess_position, resolve_bar_exit
from .persistence_safety import (lock_broker_on_restore_failure, cloud_persistence_allows_entries,
    position_supervision_allows_entries)
from .ai_schedule import daily_review_due
from .scheduling import next_cycle_sleep
from .portfolio_budget import dynamic_risk_budget
from .portfolio_management import build_portfolio_capital_report
from .strategy_lab import strategy_lab_report
from .execution_sim import simulate_execution
from .advanced_research import replay_execution
from .macro import fetch_macro_context
from .fundamentals import get_fundamentals
from .historical_research import (start_historical_job, historical_job_status, historical_universe)
from .supervision_events import PositionHistoryGapEventGate
settings.validate()
cloud_store=SupabasePersistence(settings.supabase_url,settings.supabase_secret_key)
store=Store(settings.database_path);store.set_cloud(cloud_store)
ai_quota_manager=AIQuotaManager(store)
configure_quota_manager(ai_quota_manager)
configure_provider_quota_manager(ai_quota_manager)
market_data=MarketData();pipeline=AgentPipeline()
broker=PaperBroker(settings.initial_balance,settings.fee_rate,settings.spread_bps,settings.slippage_bps,
 settings.risk_per_trade,settings.max_exposure,settings.max_daily_loss,settings.max_drawdown)
broker_lock=RLock()
scan_lock=Lock()
research_lock=RLock()
latest_research={}
latest_research_frames={}
# Keep the latest full research snapshot for the configured six-market universe
# plus a small buffer for manual scans. Prevent unbounded growth from arbitrary symbols.
MAX_RESEARCH_CACHE_SYMBOLS = 64
agent_last_runs={}
APP_STARTED_AT=datetime.now(timezone.utc)
last_auto_scan_cycle=None
last_auto_scan_alert_fingerprint=None
last_position_supervision_cycle=None
position_history_gap_events=PositionHistoryGapEventGate(max_entries=256)
macro_context_cache={"status":"pending","indicators":[],"errors":[],"warning":"Waiting for first FRED refresh."}

MAX_DATA_AGE_SECONDS = {
    "1m": 120, "5m": 600, "15m": 1800, "30m": 3600,
    "1h": 7200, "4h": 28800, "1d": 172800,
}


def runtime_memory_status():
    """Read current Linux RSS without adding a heavyweight runtime dependency."""
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            resident_pages = int(handle.read().split()[1])
        rss_mb = resident_pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except (OSError, ValueError, IndexError, AttributeError):
        rss_mb = None
    pressure = ("unknown" if rss_mb is None else
                "critical" if rss_mb >= 470 else
                "warning" if rss_mb >= 430 else "normal")
    return {"rss_mb": round(rss_mb, 1) if rss_mb is not None else None,
            "limit_mb": 512, "pressure": pressure,
            "warning_threshold_mb": 430, "critical_threshold_mb": 470}


def scan_runtime_status(now=None):
    """Expose scan freshness independently of HTTP process liveness."""
    current = now or datetime.now(timezone.utc)
    stale_after = max(settings.scan_interval_seconds * 2,
                      settings.scan_interval_seconds + 300)
    cycle = last_auto_scan_cycle
    if not cycle or not cycle.get("ts"):
        # A service that never completes its first scan must not remain
        # "waiting" forever while the HTTP health endpoint keeps returning 200.
        uptime = max(0.0, (current - APP_STARTED_AT).total_seconds())
        return {"health": "stale" if uptime > stale_after else "waiting",
                "age_seconds": None, "uptime_seconds": round(uptime, 1),
                "stale_after_seconds": stale_after}
    try:
        timestamp = datetime.fromisoformat(str(cycle["ts"]).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        age = max(0.0, (current - timestamp).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return {"health": "unknown", "age_seconds": None,
                "stale_after_seconds": stale_after}
    return {"health": "stale" if age > stale_after else "healthy",
            "age_seconds": round(age, 1), "stale_after_seconds": stale_after}


def position_supervision_status(now=None):
    """Expose minute-position supervisor freshness and fail-closed gaps."""
    current = now or datetime.now(timezone.utc)
    cycle = last_position_supervision_cycle
    if not cycle or not cycle.get("ts"):
        uptime = max(0.0, (current - APP_STARTED_AT).total_seconds())
        return {"health": "waiting" if uptime <= 180 else "stale",
                "age_seconds": None, "uptime_seconds": round(uptime, 1),
                "stale_after_seconds": 180, "positions_seen": 0,
                "checked": 0, "errors": 0, "history_gaps": 0}
    try:
        timestamp = datetime.fromisoformat(str(cycle["ts"]).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        age = max(0.0, (current - timestamp).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return {"health": "unknown", "age_seconds": None,
                "stale_after_seconds": 180, "positions_seen": cycle.get("positions_seen", 0),
                "checked": cycle.get("checked", 0), "errors": cycle.get("errors", 0),
                "history_gaps": cycle.get("history_gaps", 0)}
    problems = any(int(cycle.get(key, 0) or 0) > 0
                   for key in ("errors", "stale_data", "history_gaps"))
    return {"health": "stale" if age > 180 else "degraded" if problems else "healthy",
            "age_seconds": round(age, 1), "stale_after_seconds": 180,
            "positions_seen": cycle.get("positions_seen", 0),
            "checked": cycle.get("checked", 0), "processed_bars": cycle.get("processed_bars", 0),
            "errors": cycle.get("errors", 0), "stale_data": cycle.get("stale_data", 0),
            "history_gaps": cycle.get("history_gaps", 0), "closed": cycle.get("closed", 0),
            "last_cycle_at": cycle.get("ts")}


def completed_bar_as_of(frame):
    if frame is None or len(frame)==0:
        return datetime.now(timezone.utc)
    if len(frame)<2:
        value=frame.index[-1]
        return value.to_pydatetime() if hasattr(value,"to_pydatetime") else value
    previous,current=frame.index[-2],frame.index[-1]
    value=previous+(current-previous)
    return value.to_pydatetime() if hasattr(value,"to_pydatetime") else value


def market_data_freshness(as_of, timeframe, now=None):
    value = as_of.to_pydatetime() if hasattr(as_of, "to_pydatetime") else as_of
    if not isinstance(value, datetime):
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    age = max(0.0, (current - value).total_seconds())
    maximum = MAX_DATA_AGE_SECONDS.get(timeframe, 7200)
    return {"age_seconds": round(age, 1), "max_age_seconds": maximum, "stale": age > maximum}


def record_agent_run(stage, item, market, timeframe, run_ts=None):
    agent_id = stage.get("agent")
    if not agent_id:
        return
    status = stage.get("status", "unknown")
    if agent_id == "ai_decision_support" and status == "configured_on_demand":
        return
    output = stage.get("result")
    if output is None:
        output = stage.get("detail", "")
    with research_lock:
        agent_last_runs[agent_id] = build_agent_record(
            status=status,
            detail=stage.get("detail", ""),
            run_ts=run_ts,
            input_data={
                "symbol": item.get("symbol"),
                "market": market,
                "timeframe": timeframe,
                "data_as_of": item.get("data_as_of"),
                "provider": item.get("data_provider"),
            },
            output=output,
            error=(str(stage.get("detail", ""))[:320]
                   if status in {"error", "failed"} else None),
        )


def record_external_agent_run(agent_id, status, detail="", output=None, error=None,
                              input_data=None, duration_ms=None, run_ts=None):
    """Record external AI/provider runs using the same bounded telemetry schema."""
    with research_lock:
        agent_last_runs[agent_id] = build_agent_record(
            status=status, detail=detail, input_data=input_data, run_ts=run_ts,
            output=output, error=error, duration_ms=duration_ms,
        )
def restore_agent_telemetry():
    import json
    # Events are newest-first. Restore only the newest record per agent and stop
    # once the roster is covered, avoiding a costly replay of every symbol/run.
    restored = set()
    roster_ids = {agent_id for agent_id, _, _ in AGENT_ROSTER}
    for event in store.recent(200):
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                continue
        if not isinstance(payload, dict):
            continue
        if kind == "scan":
            for item in payload.get("results", []):
                if not isinstance(item, dict):
                    continue
                for stage in item.get("pipeline", []):
                    if not isinstance(stage, dict):
                        continue
                    agent_id = stage.get("agent")
                    if not agent_id or agent_id in restored:
                        continue
                    record_agent_run(stage, item, payload.get("market"),
                                     payload.get("timeframe"), event.get("ts"))
                    if agent_id in agent_last_runs:
                        restored.add(agent_id)
        elif kind in {"ai_committee_review", "ai_auto_committee_review"}:
            if kind == "ai_auto_committee_review":
                gemini = payload.get("gemini") or {}
                gemini_status = gemini.get("status", "not_configured")
                if "ai_decision_support" not in restored and gemini_status != "not_configured":
                    record_external_agent_run(
                        "ai_decision_support", gemini_status,
                        "Automatic Gemini multi-market signal review (restored).",
                        gemini.get("report"), error=gemini.get("error"),
                        run_ts=event.get("ts"),
                    )
                    restored.add("ai_decision_support")
            if kind == "ai_committee_review":
                reviews = payload.get("reviews") or []
                completed = sum(1 for item in reviews
                                if isinstance(item, dict) and item.get("status") == "complete")
                total = len(reviews) or 3
                status = "complete" if completed == total else "partial" if completed else "error"
                if "ai_decision_support" not in restored:
                    record_external_agent_run(
                        "ai_decision_support", status,
                        f"{completed}/{total} Gemini committee perspectives completed (restored).",
                        {"completed": completed, "total": total},
                        error="One or more Gemini perspectives failed." if completed < total else None,
                        run_ts=event.get("ts"),
                    )
                    restored.add("ai_decision_support")
            providers = payload.get("independent_reviews") or payload.get("providers") or {}
            for key, agent_id in (("groq", "ai_groq_reviewer"),
                                  ("openrouter", "ai_openrouter_reviewer")):
                provider = providers.get(key) or {}
                provider_status_value = provider.get("status", "not_configured")
                if agent_id not in restored and provider_status_value != "not_configured":
                    record_external_agent_run(
                        agent_id, provider_status_value,
                        f"{key.title()} reviewer: {provider_status_value}.",
                        provider,
                        error=provider.get("error"),
                        run_ts=event.get("ts"),
                    )
                    restored.add(agent_id)
        elif kind == "ai_decision_support" and "ai_decision_support" not in restored:
            record_external_agent_run(
                "ai_decision_support", "complete", "Gemini decision-support review completed.",
                payload, run_ts=event.get("ts"),
            )
            restored.add("ai_decision_support")
        elif kind in {"ai_committee_review_error", "ai_decision_support_error"} and "ai_decision_support" not in restored:
            record_external_agent_run(
                "ai_decision_support", "error", "Gemini review failed.",
                error=str(payload.get("error") or "Gemini review failed."),
                run_ts=event.get("ts"),
            )
            restored.add("ai_decision_support")
        if restored.issuperset(roster_ids):
            break
def persist_broker_state():
    if not cloud_store.enabled: return False
    try:
        with broker_lock: snapshot=broker.export_state()
        cloud_store.save_state(snapshot)
        return True
    except Exception as exc:
        cloud_store.last_state_error=str(exc)
        cloud_store._refresh_error()
        return False

def current_trade_history():
    """Snapshot only the trades belonging to the currently restored paper broker."""
    with broker_lock:
        return [dict(item) for item in broker.trades[-500:] if isinstance(item,dict)]


def trade_history_signature(trades):
    canonical=[{
        "closed_at":item.get("closed_at"),"symbol":item.get("symbol"),
        "strategy":item.get("strategy"),"side":item.get("side"),
        "quantity":item.get("quantity"),"entry":item.get("entry"),
        "exit":item.get("exit"),"pnl":item.get("pnl"),"reason":item.get("reason"),
    } for item in trades]
    raw=json.dumps(canonical,sort_keys=True,separators=(",",":"),default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def run_daily_ai_review():
    trades=current_trade_history()
    summary=store.daily_review_summary(trades=trades)
    report=await daily_review(summary,settings.gemini_model,settings.gemini_api_keys)
    report["trade_history_scope"]="current_paper_account"
    report["trade_history_signature"]=trade_history_signature(trades)
    report["trade_history_closed_trades"]=summary["closed_trades"]
    report["trade_history_net_pnl"]=summary["net_pnl"]
    store.log("ai_daily_review",report)
    return report

def _experiment_id(experiment):
    raw=json.dumps({"name":experiment.get("name"),"params":experiment.get("params")},sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _aggregate_experiment(markets, experiment):
    rows=[]
    for market,result in markets.items():
        match=next((item for item in (result.get("experiments") or [])
                    if item.get("name")==experiment.get("name")
                    and item.get("params")==experiment.get("params")),None)
        if match:
            rows.append({"market":market,**match})
    complete=len(rows)==6
    metrics=[item.get("walk_forward") or {} for item in rows]
    total_trades=sum(int(item.get("oos_trades",0) or 0) for item in metrics)
    def mean(key):
        values=[float(item[key]) for item in metrics if isinstance(item.get(key),(int,float))]
        return round(sum(values)/len(values),4) if values else None
    eligible=(complete and all(item.get("status")=="eligible_for_human_review" for item in rows)
              and total_trades>=120)
    status="eligible_for_human_review" if eligible else (
        "insufficient_market_coverage" if not complete or total_trades<120 else
        "did_not_pass_all_market_validation")
    return {
        "experiment_id":_experiment_id(experiment),
        "name":experiment.get("name"),"hypothesis":experiment.get("hypothesis"),
        "params":experiment.get("params"),"status":status,
        "walk_forward":{
            "markets_tested":len(rows),"markets_required":6,"oos_trades":total_trades,
            "average_return_pct":mean("average_return_pct"),
            "baseline_average_return_pct":mean("baseline_average_return_pct"),
            "average_max_drawdown":mean("average_max_drawdown"),
            "baseline_average_max_drawdown":mean("baseline_average_max_drawdown"),
            "average_expectancy":mean("average_expectancy"),
        },
        "per_market":[{"market":item["market"],"status":item.get("status"),
                       "walk_forward":item.get("walk_forward")} for item in rows],
        "note":"Human approval required. This is a research-only shadow benchmark and never changes production strategy settings.",
    }


def last_ai_shadow_champion():
    for event in store.recent(2000):
        if event.get("kind") not in {"ai_shadow_champion","ai_shadow_rollback"}:
            continue
        try:
            payload=json.loads(event.get("payload") or "{}") if isinstance(event.get("payload"),str) else event.get("payload") or {}
        except (TypeError,ValueError):
            continue
        if event.get("kind")=="ai_shadow_rollback":
            return payload.get("restored")
        return payload if payload.get("status")=="shadow_approved" else None
    return None


def learning_report():
    # The persistent event log is an audit archive across resets; learning is
    # scoped to the currently restored paper account to avoid mixing lifecycles.
    trades=current_trade_history()
    report=analyse_closed_trades(trades,minimum_group=5,window=10)
    with research_lock:
        frames=dict(latest_research_frames)
        metadata=dict(latest_research)
    regimes=[]
    for symbol,frame in frames.items():
        meta=metadata.get(symbol,{})
        try:
            as_of=completed_bar_as_of(frame)
            freshness=market_data_freshness(as_of,meta.get("timeframe",settings.scan_timeframe))
            if freshness["stale"]:
                regimes.append({"symbol":symbol,"status":"stale_data","age_seconds":freshness["age_seconds"]})
                continue
            regime=detect_market_regime_drift(frame,symbol)
            regime["data_as_of"]=as_of.isoformat() if hasattr(as_of,"isoformat") else str(as_of)
            regimes.append(regime)
        except (TypeError,ValueError,KeyError):
            regimes.append({"symbol":symbol,"status":"invalid_data"})
    report["market_regime_changes"]=regimes
    report["market_regime_summary"]={
        "symbols_observed":len(regimes),
        "symbols_with_shift":sum(1 for item in regimes if item.get("status") in {
            "volatility_expansion","volatility_compression","directional_behavior_shift"}),
        "stale_or_unavailable":sum(1 for item in regimes if item.get("status") in {"stale_data","insufficient_data","invalid_data"}),
    }
    return report


async def run_ai_experiment_cycle():
    summary=store.daily_review_summary(limit=200,trades=current_trade_history())
    learning=learning_report()
    if summary.get("closed_trades",0)<10:
        result={"status":"insufficient_trade_history","experiments":[],"closed_trades":summary.get("closed_trades",0),
                "learning":learning,
                "note":"Se necesitan al menos 10 operaciones cerradas para proponer experimentos."}
    else:
        proposals=await propose_experiments({**summary,"learning":learning},settings.gemini_model,settings.gemini_api_keys)
        shadow=last_ai_shadow_champion()
        shadow_proposal=None
        research_proposals=list(proposals)
        if shadow and shadow.get("params"):
            shadow_proposal={"name":"Previously approved shadow benchmark",
                "hypothesis":"Revalidate the current research-only champion.","params":shadow["params"]}
            research_proposals.append(shadow_proposal)
        market_results={}
        for market,symbols in automatic_scan_universe().items():
            # Research backtests are synchronous and CPU/data intensive. Keep
            # them off the event loop so 60-second position supervision remains
            # responsive while the daily experiment cycle evaluates markets.
            market_results[market]=await asyncio.to_thread(
                evaluate_experiments,market_data,symbols[:5],market,settings.scan_timeframe,
                settings.initial_balance,settings.fee_rate,settings.spread_bps,settings.slippage_bps,
                settings.risk_per_trade,research_proposals)
        candidates=[_aggregate_experiment(market_results,proposal) for proposal in proposals]
        shadow_review=None
        if shadow_proposal:
            shadow_candidate=_aggregate_experiment(market_results,shadow_proposal)
            decision=shadow_champion_decision(shadow,shadow_candidate)
            shadow_review={"candidate":shadow_candidate,"decision":decision}
            if decision.get("action")!="retain_shadow":
                restored=decision.get("restored")
                store.log("ai_shadow_rollback",{"status":"rolled_back" if restored else "cleared",
                    "restored":restored,"reason":decision.get("reason"),
                    "failed_validation":shadow_candidate.get("walk_forward")})
                shadow=restored
            else:
                store.log("ai_shadow_validation",{"experiment_id":shadow.get("experiment_id"),
                    "validation":shadow_candidate.get("walk_forward"),"decision":decision})
        result={"status":"completed","markets":market_results,"experiments":candidates,
                "closed_trades":summary["closed_trades"],"learning":learning,
                "shadow_champion":shadow,"shadow_review":shadow_review,
                "policy":"Six-market expanding walk-forward; all-market human approval required. Shadow configurations never affect production execution."}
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

async def macro_refresh_loop():
    global macro_context_cache
    while True:
        next_delay=15*60
        try:
            result=await asyncio.to_thread(fetch_macro_context,True)
            macro_context_cache=result
            status=result.get("status")
            next_delay=6*3600 if status=="complete" else 3600 if status=="partial" else 15*60
            store.log("macro_refresh",{"status":status,"indicator_count":len(result.get("indicators",[])),"errors":result.get("errors",[])})
        except Exception as exc:
            macro_context_cache={"status":"unavailable","errors":[{"error":type(exc).__name__}]}
            store.log("macro_refresh_error",{"error":str(exc)})
        await asyncio.sleep(next_delay)

async def daily_ai_review_loop():
    while True:
        try:
            now=datetime.now(timezone.utc)
            last=store.last_daily_review()
            last_ts=(last or {}).get("ts")
            trades=current_trade_history()
            summary=store.daily_review_summary(trades=trades)
            signature=trade_history_signature(trades)
            review_needs_current_account=bool(trades) and (last or {}).get("trade_history_signature")!=signature
            if (settings.ai_daily_review_enabled and settings.gemini_api_keys
                    and (daily_review_due(now,last_ts) or review_needs_current_account)
                    and summary.get("closed_trades",0)>0):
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
    candidate_signals=[]
    for market,symbols in automatic_scan_universe().items():
        try:
            result=scan(symbols,market,timeframe)
            rows=result.get("results",[])
            for row in rows:
                signal=row.get("selected_signal")
                gate=row.get("specialist_gate") or {}
                try:
                    risk_multiplier=float(row.get("risk_multiplier") or 0)
                except (TypeError,ValueError):
                    risk_multiplier=0
                if (row.get("status")=="ok" and isinstance(signal,dict) and signal
                        and gate.get("allowed",True) and risk_multiplier>0):
                    candidate_signals.append({
                        **signal,"market":market,"timeframe":timeframe,
                        "risk_multiplier":risk_multiplier,
                        "data_as_of":row.get("data_as_of"),
                        "symbol":row.get("symbol") or signal.get("symbol"),
                    })
            market_summaries.append({
                "market":market,
                "requested":len(symbols),
                "scanned":len(rows),
                "errors":sum(1 for row in rows if row.get("status")=="error"),
                "degraded":sum(1 for row in rows if row.get("status")=="degraded"),
                "stale":sum(1 for row in rows if row.get("status")=="stale_data"),
            })
        except Exception as exc:
            market_summaries.append({
                "market":market,"requested":len(symbols),"scanned":0,"errors":len(symbols),
                "error":str(exc),
            })
            store.log("auto_scan_market_error",{"market":market,"error":str(exc)})
    def signal_rank(item):
        for key in ("confidence","score","router_score"):
            try:
                value=float(item.get(key))
                if math.isfinite(value):
                    return value
            except (TypeError,ValueError):
                continue
        return 0.0
    candidate_signals=sorted(candidate_signals,key=signal_rank,reverse=True)[:3]
    summary={
        "timeframe":timeframe,
        "markets":market_summaries,
        "candidate_signals":candidate_signals,
        "candidate_signal_count":len(candidate_signals),
        "total_requested":sum(item["requested"] for item in market_summaries),
        "total_scanned":sum(item["scanned"] for item in market_summaries),
        "total_errors":sum(item["errors"] for item in market_summaries),
        "total_degraded":sum(item.get("degraded",0) for item in market_summaries),
        "total_stale":sum(item.get("stale",0) for item in market_summaries),
    }
    store.log("auto_scan_cycle",summary)
    global last_auto_scan_cycle
    last_auto_scan_cycle={"ts":datetime.now(timezone.utc).isoformat(),**summary}
    return last_auto_scan_cycle

def _automatic_ai_review_due(now=None):
    interval=max(900,min(86400,int(os.getenv("AI_AUTO_REVIEW_INTERVAL_SECONDS","1800"))))
    # Do not search only the last N arbitrary events: a busy scan can push the
    # last committee review outside that window and accidentally bypass the
    # provider quota interval. Query the latest event of this exact kind.
    event=store.last_event("ai_auto_committee_review")
    if not event:
        return True
    try:
        last=datetime.fromisoformat(str(event.get("ts")).replace("Z","+00:00"))
        if last.tzinfo is None:
            last=last.replace(tzinfo=timezone.utc)
        return ((now or datetime.now(timezone.utc))-last).total_seconds() >= interval
    except (TypeError,ValueError):
        return True


async def run_automatic_ai_review(cycle):
    """Run bounded, advisory-only reviews on fresh, risk-approved scan candidates."""
    if os.getenv("AI_AUTO_REVIEW_ENABLED","true").lower() not in {"1","true","yes","on"}:
        return {"status":"disabled"}
    signals=cycle.get("candidate_signals") or []
    if not signals:
        return {"status":"skipped","reason":"no_risk_approved_candidate_signals"}
    if not _automatic_ai_review_due():
        return {"status":"skipped","reason":"review_interval_not_reached"}
    if not settings.gemini_api_keys and not settings.groq_api_key.strip() and not settings.openrouter_api_key.strip():
        return {"status":"skipped","reason":"no_external_ai_provider_configured"}
    candidate_evidence=[]
    evidence_fields=("market_regime","anomaly_detection","correlation_analysis",
        "news_analysis","sentiment_analysis","volatility_forecast","multi_timeframe",
        "historical_scenarios","predictive_model","execution_quality",
        "black_swan","risk_throttle","portfolio_allocation")
    with research_lock:
        research_snapshot=dict(latest_research)
    for signal in signals:
        symbol=str(signal.get("symbol") or "")
        item=research_snapshot.get(symbol) or {}
        # Bind evidence to the exact completed bar used for the approved candidate.
        if not item or item.get("data_as_of")!=signal.get("data_as_of"):
            continue
        specialists=item.get("specialists") or {}
        candidate_evidence.append({
            "symbol":symbol,"market":item.get("market"),
            "timeframe":item.get("timeframe"),"data_as_of":item.get("data_as_of"),
            "data_provider":item.get("data_provider"),
            "data_age_seconds":item.get("data_age_seconds"),
            "portfolio_budget":item.get("portfolio_budget"),
            "specialist_gate":item.get("gate"),
            "agent_errors":item.get("agent_errors"),
            "specialists":{key:specialists.get(key) for key in evidence_fields
                           if key in specialists},
        })
    context={
        "trigger":"automatic_six_market_scan",
        "scan_timeframe":cycle.get("timeframe"),
        "markets":cycle.get("markets"),
        "candidate_count":len(signals),
        "candidate_evidence":candidate_evidence,
        "evidence_coverage":len(candidate_evidence)/max(1,len(signals)),
        "policy":"Advisory only. Never authorizes an order or changes risk controls. Candidate evidence is tied to the exact completed bar and contains only recorded specialist outputs.",
    }
    result={"trigger":"automatic_six_market_scan","signals_count":len(signals),
            "gemini":{"status":"not_configured"},"providers":{}}
    if settings.gemini_api_keys:
        try:
            gemini=await gemini_committee_review(
                signals,context,settings.gemini_model,settings.gemini_api_keys)
            result["gemini"]={
                "status":"complete" if gemini.get("completed_reviews")==gemini.get("committee_size")
                         else "partial",
                **gemini,
            }
            record_external_agent_run("ai_decision_support",result["gemini"]["status"],
                f"{gemini.get('completed_reviews',0)}/{gemini.get('committee_size',3)} automatic Gemini committee perspectives completed.",
                gemini,input_data={"signal_count":len(signals)})
        except Exception as exc:
            result["gemini"]={"status":"error","error":type(exc).__name__}
            record_external_agent_run("ai_decision_support","error",
                "Automatic Gemini committee review failed.",error=type(exc).__name__,
                input_data={"signal_count":len(signals)})
    independent=await run_independent_reviews(
        signals,context,settings.groq_api_key,settings.groq_model,
        settings.openrouter_api_key,settings.openrouter_model)
    result["providers"]=independent["providers"]
    result["successful_independent_providers"]=independent["successful_independent_providers"]
    for key,agent_id in (("groq","ai_groq_reviewer"),("openrouter","ai_openrouter_reviewer")):
        provider=result["providers"].get(key) or {}
        if provider.get("status")!="not_configured":
            record_external_agent_run(agent_id,provider.get("status","unknown"),
                f"Automatic {key.title()} review: {provider.get('status','unknown')}.",
                provider,error=provider.get("error"),
                input_data={"signal_count":len(signals)},
                duration_ms=provider.get("latency_ms"))
    result["decision_intelligence"]=build_decision_intelligence(signals,context)
    result["committee_consensus"]=aggregate_ai_committee(
        result.get("gemini"),result.get("providers"))
    result["decision_intelligence"]["safety"]["independent_provider_count"]=(
        result["committee_consensus"]["provider_count"])
    result["decision_intelligence"]["safety"]["committee_consensus_is_advisory"]=True
    result["decision_intelligence"]["safety"]["risk_override"]=False
    store.log("ai_auto_committee_review",result)
    return {"status":"completed","gemini_status":result["gemini"]["status"],
            "committee_consensus":result["committee_consensus"]["consensus"],
            "review_coverage":result["committee_consensus"]["status"],
            "providers":{key:value.get("status") for key,value in result["providers"].items()}}


async def auto_scan_loop():
    loop=asyncio.get_running_loop()
    while True:
        previous=last_auto_scan_cycle
        if previous and previous.get("ts"):
            try:
                last_time=datetime.fromisoformat(previous["ts"].replace("Z","+00:00"))
                age=(datetime.now(timezone.utc)-last_time).total_seconds()
                remaining=settings.scan_interval_seconds-age
                if remaining>0:
                    await asyncio.sleep(remaining)
            except (TypeError,ValueError):
                pass
        cycle_started=loop.time()
        try:
            cycle=await asyncio.to_thread(scan_all_markets)
            try:
                await run_automatic_ai_review(cycle)
            except Exception as ai_error:
                store.log("ai_auto_committee_review_error",{"error":type(ai_error).__name__})
            global last_auto_scan_alert_fingerprint
            failed=[item for item in cycle.get("markets",[]) if item.get("errors",0)>0]
            fingerprint="|".join(f"{item.get('market')}:{item.get('errors')}" for item in failed)
            if failed and fingerprint!=last_auto_scan_alert_fingerprint:
                message="QUANTFORGE PAPER SCAN WARNING\n"+ "\n".join(
                    f"{item.get('market')}: {item.get('errors')}/{item.get('requested')} errors"
                    for item in failed
                )
                try:
                    result=await asyncio.to_thread(notify,message)
                    if result.get("sent"):
                        store.log("auto_scan_alert_sent",{"markets":failed})
                except Exception as alert_error:
                    store.log("telegram_error",{"source":"auto_scan_alert","error":str(alert_error)})
            last_auto_scan_alert_fingerprint=fingerprint or None
        except Exception as exc:
            store.log("auto_scan_error",{"error":str(exc)})
            try:
                await asyncio.to_thread(notify,"QUANTFORGE: automatic scan cycle failed. Check operations diagnostics.")
            except Exception as alert_error:
                store.log("telegram_error",{"source":"auto_scan_loop","error":str(alert_error)})
        elapsed=loop.time()-cycle_started
        await asyncio.sleep(max(1.0,settings.scan_interval_seconds-elapsed))


def _fetch_complete_minute_history(symbol, market, since, until=None, max_pages=100):
    """Page all required 1m bars; never silently truncate a long outage."""
    if not hasattr(market_data, "candles_since"):
        return market_data.candles(symbol, market, "1m", 2000)
    cursor = pd.Timestamp(since)
    cursor = cursor.tz_localize("UTC") if cursor.tzinfo is None else cursor.tz_convert("UTC")
    end = pd.Timestamp.now(tz="UTC").floor("min") if until is None else pd.Timestamp(until)
    end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
    frames = []
    provider = None
    for _ in range(max_pages):
        page = market_data.candles_since(
            symbol, market, "1m", since=cursor, until=end, max_bars=50000
        )
        if page is None or page.empty:
            break
        page = page.sort_index()
        page_provider = getattr(page, "attrs", {}).get("provider")
        if page_provider:
            if provider is not None and provider != page_provider:
                raise RuntimeError("Minute-history pagination changed providers; refusing to mix candle sources.")
            provider = page_provider
        frames.append(page)
        last_stamp = pd.Timestamp(page.index[-1])
        last_stamp = last_stamp.tz_localize("UTC") if last_stamp.tzinfo is None else last_stamp.tz_convert("UTC")
        next_cursor = last_stamp + pd.Timedelta(minutes=1)
        if next_cursor <= cursor or next_cursor > end:
            break
        cursor = next_cursor
        if len(page) < 50000:
            # A provider may impose a smaller page limit. Continue until it
            # returns no newer rows; a short page alone is not end-of-history.
            continue
    else:
        if cursor <= end:
            raise RuntimeError("One-minute history exceeded the safe pagination limit; refusing to advance the position.")
    if not frames:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                            index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))
    result = pd.concat(frames).sort_index()
    result = result.loc[~result.index.duplicated(keep="last")]
    if provider:
        result.attrs["provider"] = provider
    return result


def supervise_open_positions_once():
    """Process every unprocessed completed 1m candle in order; trailing ATR is hourly."""
    global last_position_supervision_cycle
    with broker_lock:
        positions=list(broker.positions.values())
        initial_state=deepcopy(broker.export_state())
    checked=stale=errors=closed_count=processed=history_gaps=0
    changed=False
    for snapshot in positions:
        try:
            since = snapshot.last_processed_bar or snapshot.opened_at
            position_market = market_for_symbol(snapshot.symbol)
            frame = _fetch_complete_minute_history(
                snapshot.symbol, position_market, since
            )
            if frame is None or len(frame)<2:
                errors+=1
                continue
            if cloud_store.enabled:
                provider = getattr(frame, "attrs", {}).get("provider")
                if not provider:
                    errors+=1
                    store.log("position_candle_persistence_error",{
                        "symbol":snapshot.symbol,
                        "detail":"Market-data provider identity is missing; position was not advanced."
                    })
                    continue
                try:
                    cloud_store.save_market_candles(
                        snapshot.symbol, position_market, "1m", provider, frame
                    )
                    stored_rows = cloud_store.load_market_candles(
                        snapshot.symbol, position_market, "1m", provider,
                        since=since, until=pd.Timestamp.now(tz="UTC"), max_rows=50000
                    )
                    if stored_rows:
                        stored_frame = pd.DataFrame(stored_rows)
                        stored_frame["ts"] = pd.to_datetime(stored_frame["ts"], utc=True)
                        stored_frame = stored_frame.set_index("ts")[
                            ["open", "high", "low", "close", "volume"]
                        ]
                        frame = pd.concat([stored_frame, frame]).sort_index()
                        frame = frame.loc[~frame.index.duplicated(keep="last")]
                        frame.attrs["provider"] = provider
                except Exception as candle_error:
                    errors+=1
                    store.log("position_candle_persistence_error",{
                        "symbol":snapshot.symbol,"provider":provider,
                        "error_type":type(candle_error).__name__,
                        "detail":"Durable minute-candle persistence failed; position was not advanced."
                    })
                    continue
            as_of=completed_bar_as_of(frame)
            freshness=market_data_freshness(as_of,"1m")
            if freshness["stale"]:
                stale+=1
                continue
            completed=frame.iloc[:-1] if len(frame)>1 else frame
            opened_at=pd.Timestamp(snapshot.opened_at)
            opened_at=opened_at.tz_localize("UTC") if opened_at.tzinfo is None else opened_at.tz_convert("UTC")
            last_processed=(pd.Timestamp(snapshot.last_processed_bar)
                if snapshot.last_processed_bar else opened_at)
            last_processed=(last_processed.tz_localize("UTC") if last_processed.tzinfo is None
                            else last_processed.tz_convert("UTC"))
            # Fail closed if the provider cannot cover the last persisted bar.
            oldest_bar=pd.Timestamp(completed.index[0])
            if oldest_bar.tzinfo is None:
                oldest_bar=oldest_bar.tz_localize("UTC")
            missing_history = last_processed < oldest_bar-pd.Timedelta(minutes=1)
            # Crypto trades continuously. Detect internal missing 1m bars too, not
            # just a truncated provider window; traditional markets have session gaps.
            if not missing_history and market_for_symbol(snapshot.symbol) == "crypto":
                expected_start = last_processed.floor("min") + pd.Timedelta(minutes=1)
                expected_end = pd.Timestamp(completed.index[-1])
                expected = pd.date_range(expected_start, expected_end, freq="min")
                actual = pd.DatetimeIndex(completed.index)
                actual = actual.tz_localize("UTC") if actual.tz is None else actual.tz_convert("UTC")
                missing = expected.difference(actual)
                missing_history = len(missing) > 0
            if missing_history:
                history_gaps+=1
                errors+=1
                if position_history_gap_events.should_log(
                    snapshot.symbol, last_processed.isoformat(), oldest_bar.isoformat()
                ):
                    store.log("position_supervision_history_gap",{
                        "symbol":snapshot.symbol,"last_processed_bar":last_processed.isoformat(),
                        "oldest_available_bar":oldest_bar.isoformat(),
                        "detail":"Required minute history is incomplete; position is not advanced."
                    })
                continue
            # Emit one new gap event only when the gap identity changes. A
            # complete provider-consistent history clears the suppression key.
            position_history_gap_events.clear(snapshot.symbol)
            pending=completed.loc[(completed.index > opened_at) & (completed.index > last_processed)]
            if pending.empty:
                continue

            # Stops/targets are still evaluated on every minute bar. Only the
            # trailing distance uses completed hourly ATR, never noisy 1m ATR.
            hourly_atr=None
            hourly_atr_available_at=None
            try:
                hourly=market_data.candles(snapshot.symbol,market_for_symbol(snapshot.symbol),"1h",300)
                hourly_as_of=completed_bar_as_of(hourly)
                if not market_data_freshness(hourly_as_of,"1h")["stale"]:
                    hourly_atr_available_at=pd.Timestamp(hourly_as_of)
                    hourly_completed=hourly.iloc[:-1] if len(hourly)>1 else hourly
                    candidate_atr=float(atr(hourly_completed).iloc[-1])
                    if math.isfinite(candidate_atr) and candidate_atr>0:
                        hourly_atr=candidate_atr
            except Exception:
                hourly_atr=None

            for bar_time,bar in pending.iterrows():
                open_price,high_price,low_price,price=map(
                    float,(bar.open,bar.high,bar.low,bar.close)
                )
                if not all(math.isfinite(x) and x>0 for x in
                           (open_price,high_price,low_price,price)):
                    errors+=1
                    continue
                with broker_lock:
                    current=broker.positions.get(snapshot.symbol)
                    # A reset/close/reopen may replace the broker position while
                    # history is being fetched. Never apply an old position's
                    # pending bars to a newly opened position with the same symbol.
                    if current is not snapshot:
                        break
                    bar_exit=resolve_exit(current,open_price,high_price,low_price)
                    if bar_exit.get("status")=="invalid_data":
                        errors+=1
                        continue
                    checked+=1
                    processed+=1
                    result=None
                    if bar_exit.get("status")=="exit":
                        result=broker.close(snapshot.symbol,bar_exit["price"],bar_exit["reason"])
                        if result.get("closed"):
                            closed_count+=1
                            changed=True
                    else:
                        previous_best=current.best_price
                        favourable=high_price if current.side=="long" else low_price
                        if current.side=="long":
                            current.best_price=max(float(current.best_price or current.entry),favourable)
                        else:
                            current.best_price=min(float(current.best_price or current.entry),favourable)
                        bar_time_utc=pd.Timestamp(bar_time)
                        if bar_time_utc.tzinfo is None:
                            bar_time_utc=bar_time_utc.tz_localize("UTC")
                        # Do not apply a completed hourly ATR to minute bars
                        # that occurred before that hourly value was knowable.
                        bar_atr=(hourly_atr if hourly_atr_available_at is not None
                                 and bar_time_utc >= hourly_atr_available_at else None)
                        management=assess_position(current,price,bar_atr)
                        candidate=management.get("proposed_stop")
                        if candidate is not None:
                            tightened=broker.tighten_stop(snapshot.symbol,candidate,price)
                            changed=changed or bool(tightened.get("updated"))
                        changed=changed or current.best_price!=previous_best
                        result=broker.mark(snapshot.symbol,price)
                        if result and result.get("closed"):
                            closed_count+=1
                            changed=True
                    current_after=broker.positions.get(snapshot.symbol)
                    if current_after is not None:
                        current_after.last_processed_bar=pd.Timestamp(bar_time).isoformat()
                        changed=True
                if result and result.get("closed"):
                    store.log("trade",result)
                    try:
                        notify(f"QUANTFORGE PAPER CLOSE: {snapshot.symbol} | {result['reason']} | P/L {result['pnl']:.2f}")
                    except Exception as exc:
                        store.log("telegram_error",{"symbol":snapshot.symbol,"source":"position_supervision","error":str(exc)})
                    break
        except Exception as exc:
            errors+=1
            store.log("position_supervision_error",{"symbol":snapshot.symbol,"error":str(exc)})
    with broker_lock:
        changed=changed or broker.export_state()!=initial_state
    if changed:
        persist_broker_state()
    summary={"ts":datetime.now(timezone.utc).isoformat(),"positions_seen":len(positions),
             "checked":checked,"processed_bars":processed,"stale_data":stale,
             "errors":errors,"history_gaps":history_gaps,"closed":closed_count,"interval_seconds":60,
             "exit_timeframe":"1m","trailing_atr_timeframe":"1h","mode":"paper-only"}
    last_position_supervision_cycle=summary
    if positions or errors or stale:
        store.log("position_supervision_cycle",summary)
    return summary

async def position_supervision_loop():
    loop=asyncio.get_running_loop()
    interval_seconds=60
    while True:
        cycle_started=loop.time()
        try:
            await asyncio.to_thread(supervise_open_positions_once)
        except Exception as exc:
            store.log("position_supervision_loop_error",{"error":str(exc)})
        elapsed=loop.time()-cycle_started
        await asyncio.sleep(next_cycle_sleep(interval_seconds,elapsed))

@asynccontextmanager
async def lifespan(app):
    if cloud_store.enabled:
        restore_errors=[]
        try:
            store.import_cloud_events(cloud_store.load_events(limit=1200))
        except Exception as exc:
            cloud_store.last_event_error=str(exc)
            cloud_store._refresh_error()
            restore_errors.append(f"Event history restore failed: {exc}")
        try:
            snapshot=cloud_store.load_state()
            if snapshot:
                with broker_lock: broker.restore_state(snapshot)
            else:
                persist_broker_state()
        except Exception as exc:
            cloud_store.last_state_error=str(exc)
            cloud_store._refresh_error()
            restore_errors.append(f"Paper state restore failed: {exc}")
        if restore_errors:
            cloud_store.last_error="; ".join(restore_errors)
            # Never trade from an empty/incomplete in-memory account after a
            # failed cloud restore; preserve the saved Supabase state untouched.
            lock_broker_on_restore_failure(broker,restore_errors)
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        try:
            webhook_status = await asyncio.to_thread(configure_webhook)
            store.log("telegram_webhook_configured", webhook_status)
        except Exception as exc:
            store.log("telegram_webhook_error", {"error_type": type(exc).__name__})
    restore_agent_telemetry()
    event=store.last_event("auto_scan_cycle")
    if event:
        try:
            import json
            payload=json.loads(event.get("payload") or "{}")
            global last_auto_scan_cycle
            last_auto_scan_cycle={"ts":event.get("ts"),**payload}
        except (TypeError,ValueError):
            last_auto_scan_cycle=None
    tasks=[asyncio.create_task(macro_refresh_loop()),asyncio.create_task(position_supervision_loop())]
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
 if request.url.path.startswith("/api/") and request.url.path not in {"/api/health","/api/market","/api/telegram/webhook"} and request.method!="OPTIONS":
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
 context:str|dict=""

class ExecutionSimulationRequest(BaseModel):
 symbol:str
 market:str="crypto"
 timeframe:str="1h"
 side:str="buy"
 quantity:float=Field(gt=0,le=1e12)
 order_type:str="market"
 limit_price:float|None=Field(default=None,gt=0)

class ExecutionReplayRequest(ExecutionSimulationRequest):
 history_bars:int=Field(default=500,ge=60,le=2000)

@app.get("/",response_class=HTMLResponse)
def home():
 p=static_dir/"index.html"
 return p.read_text(encoding="utf-8") if p.exists() else "<h1>QUANTFORGE API</h1>"

@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request):
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not verify_webhook_secret(supplied):
        raise HTTPException(403, "Invalid Telegram webhook secret.")
    update = await request.json()
    message = update.get("message") or update.get("edited_message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    if not chat_id or chat_id != os.getenv("TELEGRAM_CHAT_ID", ""):
        return {"ok": True, "ignored": True}
    command_text = str(message.get("text", "")).strip()
    if not command_text:
        return {"ok": True, "ignored": True}
    command = command_text.split()[0].split("@")[0].lower()
    if command == "/status":
        as_of = datetime.now(timezone.utc).isoformat()
        with broker_lock:
            current = broker.state()
            status_snapshot = {
                "equity": current.get("equity"),
                "cash": current.get("cash"),
                "drawdown": current.get("drawdown"),
                "open_positions": len(current.get("open_positions", [])),
                "positions": current.get("open_positions", []),
                "as_of": as_of,
                "source": "telegram_status",
            }
        # Keep the Telegram reading auditable and persist the exact state it displayed.
        store.log("telegram_status_snapshot", status_snapshot)
        store.log("portfolio_snapshot", status_snapshot)
        persist_broker_state()
        reply = (f"QUANTFORGE PAPER\nAs of: {as_of}\n"
                 f"Equity: {current.get('equity')}\n"
                 f"Cash: {current.get('cash')}\n"
                 f"Positions: {len(current.get('open_positions', []))}\n"
                 f"Risk lock: {current.get('lock_reason') or 'none'}\n"
                 f"Scanner paused: {current.get('paused', False)}")
    elif command == "/positions":
        with broker_lock:
            positions = broker.state().get("open_positions", [])
        reply = "Open paper positions:\n" + (str(positions)[:3500] if positions else "None")
    elif command == "/pause":
        with broker_lock:
            broker.paused = True
        store.log("control", {"paused": True, "source": "telegram"})
        persist_broker_state()
        reply = "New paper entries paused. Market scans and open-position risk supervision continue."
    elif command == "/resume":
        with broker_lock:
            if broker.lock_reason:
                reply = f"Cannot resume: risk lock remains active ({broker.lock_reason})."
            else:
                broker.paused = False
                reply = "New paper entries resumed."
        store.log("control", {"paused": broker.paused, "source": "telegram"})
        persist_broker_state()
    else:
        reply = "Commands: /status /positions /pause /resume /help"
    try:
        await asyncio.to_thread(notify, reply)
    except Exception as exc:
        store.log("telegram_reply_error", {"error_type": type(exc).__name__})
    return {"ok": True}


@app.get("/api/health")
def health():
    scan_health = scan_runtime_status()
    supervision = position_supervision_status()
    memory = runtime_memory_status()
    cache = market_data.cache_status()
    last_scan = last_auto_scan_cycle or {}
    return {"status":"ok","mode":"paper-only","live_trading":False,
        "autorun":settings.bot_autorun,"auth_required":bool(settings.api_access_token),
        "persistence_enabled":cloud_store.enabled,
        "persistence_healthy":cloud_store.enabled and not cloud_store.last_error,
        "persistence_last_saved_at":cloud_store.last_saved_at,
        "persistence_error_present":bool(cloud_store.last_error),
        "daily_ai_review_enabled":settings.ai_daily_review_enabled and bool(settings.gemini_api_keys),
        "scan_health":scan_health["health"],"scan_age_seconds":scan_health["age_seconds"],
        "scan_last_completed_at":last_scan.get("ts"),
        "scan_markets":[{"market":item.get("market"),"requested":item.get("requested"),
            "scanned":item.get("scanned"),"errors":item.get("errors"),
            "stale":item.get("stale"),"degraded":item.get("degraded")}
            for item in last_scan.get("markets",[])],
        "position_supervision":supervision,
        "memory_pressure":memory["pressure"],"memory_rss_mb":memory["rss_mb"],
        "market_data_cache_entries":cache["cache_entries"],
        "market_data_cache":{
            "cache_entries":cache["cache_entries"],"cache_bytes":cache["cache_bytes"],
            "cache_max_bytes":cache["cache_max_bytes"],
            "requests":cache["requests"],"cache_hits":cache["cache_hits"],
            "provider_successes":cache["provider_successes"],
            "provider_failures":cache["provider_failures"],
            "last_success_at":cache["last_success_at"],
            "last_error_at":cache["last_error_at"],"last_provider":cache["last_provider"],
        },
        "version":"1.2.0"}

@app.get("/api/data/providers")
def data_provider_status():
    """Configured read-only market-data sources; never returns API credentials."""
    return market_data.providers_status()

@app.get("/api/persistence")
def persistence_status():
 return {**cloud_store.status(),"configured":cloud_store.enabled,"storage":"supabase" if cloud_store.enabled else "local-only","mode":"paper-only"}

@app.get("/api/config")
def public_config():
 return {"risk_per_trade":settings.risk_per_trade,"max_exposure":settings.max_exposure,"max_daily_loss":settings.max_daily_loss,"max_drawdown":settings.max_drawdown,"paper_mode":settings.paper_mode,"live_trading_enabled":settings.live_trading_enabled}

@app.get("/api/state")
def state():
 with broker_lock:
  current=broker.state()
 return {"as_of":datetime.now(timezone.utc).isoformat(),**current,
         "autorun":settings.bot_autorun,"scan_interval_seconds":settings.scan_interval_seconds}

def market_for_symbol(symbol):
    for market,symbols in automatic_scan_universe().items():
        if symbol in symbols:return market
    return settings.scan_market

@app.get("/api/research/historical/universe")
def historical_research_universe():
    return {"period": {"start": "2016-12-13", "end": "2026-12-13"},
            "interval": "1d", "markets": historical_universe(),
            "mode": "read-only historical paper replay"}


@app.post("/api/research/historical/start")
def start_historical_research(initial_balance: float = Query(default=10000, gt=0, le=100000000)):
    """Start an isolated historical replay; never modifies the live Paper broker."""
    return start_historical_job(initial_balance)


@app.get("/api/research/historical/{job_id}")
def get_historical_research(job_id: str):
    result = historical_job_status(job_id)
    if result is None:
        raise HTTPException(404, "Historical research job not found on this service instance.")
    return result


@app.get("/api/research")
def research_summary():
    with broker_lock:
        trades=list(broker.trades[-500:])
        positions=list(broker.positions.values())
        marks=dict(broker.marks)
        equity=broker._equity()
        peak=broker.peak_equity
    with research_lock:
        research_frames=dict(latest_research_frames)
        research_items=list(latest_research.values())[-60:]
        research_count=len(latest_research)
    allocation=portfolio_allocation(research_frames)
    stress=portfolio_stress_test(positions,marks,fee_rate=settings.fee_rate,
        transaction_cost_bps=settings.spread_bps+settings.slippage_bps)
    market_map={symbol:market_for_symbol(symbol) for symbol in research_frames}
    risk=portfolio_risk_report(positions,marks,research_frames,settings.initial_balance,equity,
        market_by_symbol=market_map,max_exposure=settings.max_exposure,
        max_drawdown_limit=settings.max_drawdown,peak_equity=peak)
    return {"as_of":datetime.now(timezone.utc).isoformat(),
        "coverage":{"symbols_with_research":research_count,"markets":sorted({v.get("market") for v in research_items})},
        "latest_symbols":research_items,
        "portfolio_allocation":allocation,
        "trade_review":store.daily_review_summary(limit=200,trades=trades),
        "predictive_evaluation":evaluate_forecast_history(store.recent(5000)),
        "monte_carlo":monte_carlo_trade_paths(trades,simulations=1000,initial_balance=settings.initial_balance),
        "portfolio_stress":stress,"portfolio_risk":risk,
        "open_positions":len(positions),
        "note":"Research outputs are descriptive/indicative, not calibrated predictions or investment advice."}

class RobustnessRequest(BaseModel):
    symbol:str="BTC/USD"
    market:str="crypto"
    timeframe:str="1h"
    limit:int=Field(1000,ge=240,le=2000)
    folds:int=Field(4,ge=2,le=8)

@app.get("/api/research/fundamentals")
def research_fundamentals(symbol:str,market:str="stock"):
    if market not in {"stock","etf","crypto","forex","commodity","index"}:
        raise HTTPException(400,"Unsupported market category.")
    result=get_fundamentals(symbol,market)
    store.log("fundamentals_snapshot",result)
    return result

@app.get("/api/research/macro")
def research_macro():
    return dict(macro_context_cache)

@app.get("/api/research/strategies")
def research_strategies():
    with research_lock:
        frames=dict(latest_research_frames)
        markets={symbol:item.get("market","unknown") for symbol,item in latest_research.items()}
    return strategy_lab_report(frames,markets,max_pairs=20,fee_rate=settings.fee_rate,spread_bps=settings.spread_bps,slippage_bps=settings.slippage_bps)

@app.post("/api/research/execution-sim")
def execution_simulation(req:ExecutionSimulationRequest):
    if req.market not in {"crypto","forex","stock","etf","commodity","index"}:
        raise HTTPException(400,"Unsupported market category.")
    try:
        frame=market_data.candles(req.symbol,req.market,req.timeframe,300)
        order_book=None
        if req.market=="crypto":
            try: order_book=market_data.order_book(req.symbol,req.market,20)
            except Exception: order_book=None
        result=simulate_execution(frame,req.side,req.quantity,req.order_type,req.limit_price,
            settings.spread_bps,settings.slippage_bps,settings.fee_rate,order_book)
        result["symbol"]=req.symbol
        result["market"]=req.market
        result["timeframe"]=req.timeframe
        store.log("execution_simulation",result)
        return result
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    except Exception as exc:
        store.log("execution_simulation_error",{"symbol":req.symbol,"market":req.market,"error":str(exc)})
        raise HTTPException(502,f"Execution simulation unavailable: {exc}")

@app.post("/api/research/execution-replay")
def execution_replay(req:ExecutionReplayRequest):
    if req.market not in {"crypto","forex","stock","etf","commodity","index"}:
        raise HTTPException(400,"Unsupported market category.")
    try:
        frame=market_data.candles(req.symbol,req.market,req.timeframe,req.history_bars)
        result=replay_execution(frame,req.side,req.quantity,req.order_type,req.limit_price,
            settings.spread_bps,settings.slippage_bps,settings.fee_rate)
        result.update({"symbol":req.symbol,"market":req.market,"timeframe":req.timeframe})
        store.log("execution_replay",result)
        return result
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    except Exception as exc:
        store.log("execution_replay_error",{"symbol":req.symbol,"market":req.market,"error":str(exc)})
        raise HTTPException(502,f"Historical execution replay unavailable: {exc}")

@app.get("/api/operations")
def operations_status():
    recent=store.recent(200)
    errors=[{"ts":e.get("ts"),"kind":e.get("kind"),"payload":e.get("payload")} for e in recent
            if str(e.get("kind","")).endswith("_error") or e.get("kind")=="auto_scan_market_error"]
    agents=agent_status()["agents"]
    universe=automatic_scan_universe()
    with broker_lock:
        open_position_count=len(broker.positions)
    entry_allowed, entry_block_reason = position_supervision_allows_entries(
        last_position_supervision_cycle, open_position_count
    )
    supervision_health=position_supervision_status()
    supervision_health.update({
        "open_positions":open_position_count,
        "new_entries_allowed":entry_allowed,
        "entry_block_reason":entry_block_reason,
    })
    with research_lock:
        research_items=list(latest_research.values())[-60:]
        research_count=len(latest_research)
    return {"as_of":datetime.now(timezone.utc).isoformat(),
        "deployment":{"platform":"Render" if os.getenv("RENDER")=="true" else "other",
            "git_commit":os.getenv("RENDER_GIT_COMMIT","unknown"),
            "git_branch":os.getenv("RENDER_GIT_BRANCH","unknown"),
            "service_name":os.getenv("RENDER_SERVICE_NAME","unknown")},
        "paper_only":settings.paper_mode and not settings.live_trading_enabled,
        "autorun":settings.bot_autorun,"scan_interval_seconds":settings.scan_interval_seconds,
        "last_scan_cycle":last_auto_scan_cycle,
        "position_supervision":last_position_supervision_cycle,
        "position_supervision_status":supervision_health,
        "scan_age_seconds":scan_runtime_status()["age_seconds"],
        "scan_health":scan_runtime_status()["health"],
        "runtime":{"memory":runtime_memory_status(),"market_data_cache":market_data.cache_status()},
        "markets_configured":len(universe),"symbols_configured":sum(len(v) for v in universe.values()),
        "market_coverage":(last_auto_scan_cycle or {}).get("markets",[]),
        "data_quality":{"symbols_reporting":research_count,
            "stale_symbols":sum(1 for item in research_items
                if market_data_freshness(item.get("data_as_of"),item.get("timeframe"))["stale"]),
            "oldest_age_seconds":max((market_data_freshness(item.get("data_as_of"),item.get("timeframe"))["age_seconds"] for item in research_items),default=None),
            "latest_data":[{"symbol":item.get("symbol"),"market":item.get("market"),
                "data_as_of":item.get("data_as_of"),
                "age_seconds":market_data_freshness(item.get("data_as_of"),item.get("timeframe"))["age_seconds"]}
                for item in research_items]},
        "agents":{"total":len(agents),"executed":sum(1 for a in agents if a.get("last_run")),"degraded":sum(1 for a in agents if a.get("status")=="degraded")},
        "persistence":cloud_store.status(),"gemini":{"configured_keys":len(settings.gemini_api_keys),"model":settings.gemini_model},
        "macro":{"status":macro_context_cache.get("status"),"fetched_at":macro_context_cache.get("fetched_at"),
                 "indicator_count":len(macro_context_cache.get("indicators",[]))},
        "recent_errors":errors[:20],
        "limits":{"risk_per_trade":settings.risk_per_trade,"max_exposure":settings.max_exposure,
                  "max_daily_loss":settings.max_daily_loss,"max_drawdown":settings.max_drawdown}}

@app.post("/api/research/robustness")
def research_robustness(req:RobustnessRequest):
    try:
        frame=market_data.candles(req.symbol,req.market,req.timeframe,req.limit)
        base=run_backtest(frame,settings.initial_balance,settings.fee_rate,settings.spread_bps,
                          settings.slippage_bps,settings.risk_per_trade)
        from .optimizer import DEFAULT_PARAMS
        walk=walk_forward_validation(frame,DEFAULT_PARAMS,settings.initial_balance,settings.fee_rate,
            settings.spread_bps,settings.slippage_bps,settings.risk_per_trade,req.folds)
        return {"symbol":req.symbol,"market":req.market,"timeframe":req.timeframe,
            "backtest":base,"walk_forward":walk,
            "historical_scenarios":historical_scenario_analysis(frame),
            "monte_carlo":monte_carlo_trade_paths(base.get("trade_log",[]),initial_balance=settings.initial_balance),
            "warning":"Historical simulation and bootstrap sensitivity analysis; not a forecast."}
    except Exception as exc:
        raise HTTPException(502,f"Research validation unavailable: {exc}")

@app.get("/api/positions/intelligence")
def positions_intelligence():
    """Read-only per-position R-multiple, stop/target distance and protection stage."""
    with broker_lock:
        positions = list(broker.positions.values())
        marks = dict(broker.marks)
    rows = []
    for position in positions:
        mark = marks.get(position.symbol, position.entry)
        rows.append(assess_position(position, mark))
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "mode": "paper-only",
        "positions_seen": len(rows),
        "last_supervision_cycle": last_position_supervision_cycle,
        "positions": rows,
        "policy": "Advisory metrics plus automatic break-even/ATR stop protection; no position is opened or enlarged.",
    }


@app.get("/api/portfolio/valuation")
def portfolio_valuation():
    # Use the exact same broker marks and accounting formula as /api/state and
    # Telegram /status. A GET must not silently fetch a different price series
    # and report an equity value that the broker itself is not using.
    with broker_lock:
        valuation = broker.valuation()
    return valuation


@app.get("/api/portfolio/capital")
def portfolio_capital():
    """Read-only capital allocation, stop-risk and gross-exposure headroom."""
    with broker_lock:
        positions = list(broker.positions.values())
        marks = dict(broker.marks)
        valuation = broker.valuation()
    market_map = {position.symbol: market_for_symbol(position.symbol) for position in positions}
    with research_lock:
        latest_budgets = [
            {"symbol": item.get("symbol"), **(item.get("portfolio_budget") or {})}
            for item in latest_research.values()
            if item.get("portfolio_budget")
        ]
    report = build_portfolio_capital_report(
        positions=positions,
        marks=marks,
        equity=valuation.get("equity"),
        cash=valuation.get("cash"),
        initial_balance=valuation.get("initial_balance"),
        max_exposure=settings.max_exposure,
        market_by_symbol=market_map,
    )
    report["risk_budgets"] = latest_budgets[-60:]
    report["mode"] = "paper-only"
    report["policy"] = (
        "Dynamic risk budgets only scale down new paper entries. "
        "Existing positions, balances and hard broker limits are not modified."
    )
    return report


@app.get("/api/portfolio/history")
def portfolio_history(limit:int=500):
    return {"samples":store.portfolio_history(max(1,min(limit,2000))),
            "source":"persistent paper-scan snapshots; not 10-second tick history"}

@app.get("/api/autorun")
def autorun_status():
 universe=automatic_scan_universe()
 return {"enabled":settings.bot_autorun,"interval_seconds":settings.scan_interval_seconds,
         "symbols":settings.scan_symbols,"market":settings.scan_market,"timeframe":settings.scan_timeframe,
         "scan_scope":"all_markets","markets":{market:symbols for market,symbols in universe.items()},
         "total_symbols":sum(len(symbols) for symbols in universe.values()),
         "last_cycle":last_auto_scan_cycle}

@app.get("/api/events")
def events(limit:int=50):return store.recent(max(1,min(limit,200)))

@app.get("/api/news")
def news(limit:int=20):return headlines(limit=max(1,min(limit,50)))

@app.get("/api/memory")
def memory():return {"patterns":store.pattern_memory(current_trade_history()),"note":"Current paper-account outcomes only; the audit archive may include prior account lifecycles."}

@app.post("/api/advice")
async def advice(req:AdviceRequest):return await advise(req.signal,req.context)

AGENT_ROSTER=[
 ("market_validation","Market Validation","automatic"),
 ("strategy_ensemble","Strategy Router & Ensemble","automatic"),
 ("risk_review","Risk Review","automatic"),
 ("market_regime","Market Regime","automatic"),
 ("anomaly_detection","Anomaly Detection","automatic"),
 ("correlation_analysis","Correlation Analysis","automatic"),
 ("news_analysis","News Analysis","automatic"),
 ("sentiment_analysis","Sentiment Analysis","automatic"),
 ("position_supervisor","Position Supervisor","paper_auto_exit"),
 ("liquidity","Liquidity & Market Depth","ohlcv_proxy_plus_crypto_order_book_depth_when_available"),
 ("volatility_forecast","Volatility Forecast","automatic"),
 ("order_flow","Order Flow","requires_order_book_data"),
 ("macro_economics","Macro Economics","public_fred_data_plus_rss_event_triage"),
 ("multi_timeframe","Multi-Timeframe","derived_from_ohlcv"),
 ("predictive_model","Predictive Model","platt_calibrated_logistic_with_drift_monitor"),
 ("pattern_recognition","Pattern Recognition","automatic"),
 ("portfolio_allocation","Portfolio Allocation","dynamic_risk_budget_plus_indicative_weights"),
 ("execution_quality","Execution Quality","crypto_top_of_book_when_available_else_configured_paper_cost_estimate"),
 ("trade_review","Trade Review","automatic"),
 ("black_swan","Black Swan Risk","heuristic_alerts"),
 ("ai_decision_support","Gemini Decision Support","scheduled_and_on_demand"),
 ("ai_groq_reviewer","Groq Independent Reviewer","scheduled_and_on_demand"),
 ("ai_openrouter_reviewer","OpenRouter Independent Reviewer","scheduled_and_on_demand"),
]

@app.get("/api/agents")
def agent_status():
    agents=[]
    with research_lock:
        last_runs=dict(agent_last_runs)
    for agent_id,name,mode in AGENT_ROSTER:
        last=last_runs.get(agent_id)
        if agent_id=="ai_decision_support":
            configured=bool(settings.gemini_api_keys)
        elif agent_id=="ai_groq_reviewer":
            configured=bool(settings.groq_api_key)
        elif agent_id=="ai_openrouter_reviewer":
            configured=bool(settings.openrouter_api_key)
        else:
            configured=True
        if last:
            status=last.get("health","degraded")
            health=status
        else:
            status="idle" if configured else "not_configured"
            health=status
        agents.append({"id":agent_id,"name":name,"status":status,"health":health,
                       "configured":configured,"mode":mode,
                       "last_run":last.get("ts") if last else None,
                       "last_status":last.get("status") if last else None,
                       "last_detail":last.get("detail") if last else None,
                       "last_input":last.get("input") if last else None,
                       "last_output":last.get("output") if last else None,
                       "last_error":last.get("error") if last else None,
                       "duration_ms":last.get("duration_ms") if last else None})
    counts={"active":sum(a["status"]=="active" for a in agents),
            "idle":sum(a["status"]=="idle" for a in agents),
            "degraded":sum(a["status"]=="degraded" for a in agents),
            "not_configured":sum(a["status"]=="not_configured" for a in agents)}
    return {"total":len(agents),"agents":agents,"counts":counts,
        "configured_gemini_keys":len(settings.gemini_api_keys),
        "safety":"paper-only; unavailable data is reported explicitly; broker risk controls remain authoritative"}

def _verified_ai_context(signals, supplied_context):
    """Replace client-supplied research with server-owned, fresh, timestamp-matched evidence."""
    if isinstance(supplied_context, dict):
        context = dict(supplied_context)
    elif isinstance(supplied_context, str):
        try:
            parsed = json.loads(supplied_context)
            context = parsed if isinstance(parsed, dict) else {"raw_context": supplied_context[:4000]}
        except (TypeError, ValueError):
            context = {"raw_context": supplied_context[:4000]}
    else:
        context = {}

    with research_lock:
        snapshot = dict(latest_research)
    evidence_by_symbol = {}
    for signal in signals or []:
        if not isinstance(signal, dict):
            continue
        symbol = str(signal.get("symbol") or "")
        data_as_of = signal.get("data_as_of")
        if not symbol or not data_as_of:
            continue
        item = snapshot.get(symbol) or {}
        if str(item.get("data_as_of") or "") != str(data_as_of):
            continue
        timeframe = str(item.get("timeframe") or "")
        try:
            updated_at = datetime.fromisoformat(str(item.get("ts")).replace("Z", "+00:00"))
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            cache_age = (datetime.now(timezone.utc) - updated_at).total_seconds()
        except (TypeError, ValueError):
            continue
        max_age = MAX_DATA_AGE_SECONDS.get(timeframe, 7200)
        if cache_age < -30 or cache_age > max_age:
            continue
        evidence_by_symbol[symbol] = {
            "symbol": symbol, "market": item.get("market"),
            "timeframe": timeframe, "data_as_of": item.get("data_as_of"),
            "data_provider": item.get("data_provider"),
            "data_age_seconds": item.get("data_age_seconds"),
            "portfolio_budget": item.get("portfolio_budget"),
            "specialist_gate": item.get("gate"),
            "agent_errors": item.get("agent_errors"),
            "specialists": item.get("specialists") if isinstance(item.get("specialists"), dict) else {},
        }
    context["candidate_evidence"] = list(evidence_by_symbol.values())
    covered = sum(1 for signal in (signals or [])
                  if isinstance(signal, dict) and str(signal.get("symbol") or "") in evidence_by_symbol)
    context["evidence_coverage"] = covered / max(1, len([s for s in (signals or []) if isinstance(s, dict)]))
    context["evidence_source"] = "server_verified_latest_research"
    context["policy"] = (
        "Advisory only. Candidate evidence is server-owned and matched to the exact completed bar. "
        "Missing, mismatched or stale evidence is omitted; AI cannot authorize orders or override risk controls."
    )
    return context


@app.post("/api/ai/committee")
async def ai_committee(req:DecisionSupportRequest):
    if not settings.gemini_api_keys:
        raise HTTPException(503,"Configure Gemini API keys to enable the review committee.")
    if not req.signals:
        raise HTTPException(400,"At least one candidate signal is required.")
    try:
        verified_context=_verified_ai_context(req.signals,req.context)
        result=await gemini_committee_review(req.signals,verified_context,settings.gemini_model,settings.gemini_api_keys)
        result["decision_intelligence"]=build_decision_intelligence(req.signals,verified_context)
        independent=await run_independent_reviews(
            req.signals,verified_context,
            settings.groq_api_key,settings.groq_model,
            settings.openrouter_api_key,settings.openrouter_model)
        result["independent_reviews"]=independent["providers"]
        result["successful_independent_providers"]=independent["successful_independent_providers"]
        result["committee_consensus"]=aggregate_ai_committee(
            result,result.get("independent_reviews"))
        result["decision_intelligence"]["safety"]["independent_provider_count"]=result["committee_consensus"]["provider_count"]
        result["decision_intelligence"]["safety"]["committee_consensus_is_advisory"]=True
        result["decision_intelligence"]["safety"]["risk_override"]=False
        result["decision_intelligence"]["safety"]["independent_provider_note"]=(
            "Gemini aporta tres perspectivas de un único proveedor; Groq y OpenRouter solo cuentan si responden correctamente."
        )
        result["decision_recorded_at"]=datetime.now(timezone.utc).isoformat()
        reviews=result.get("reviews") or []
        completed=sum(1 for item in reviews if item.get("status")=="complete")
        total=len(reviews) or 3
        gemini_status="complete" if completed==total else "partial" if completed else "error"
        record_external_agent_run("ai_decision_support",gemini_status,
            f"{completed}/{total} Gemini committee perspectives completed.",
            {"reviews":reviews,"model":result.get("model")},
            error="One or more Gemini perspectives failed." if completed<total else None,
            input_data={"signal_count":len(req.signals)})
        for key,agent_id in (("groq","ai_groq_reviewer"),("openrouter","ai_openrouter_reviewer")):
            provider=result["independent_reviews"].get(key) or {}
            provider_status_value=provider.get("status","not_configured")
            if provider_status_value!="not_configured":
                record_external_agent_run(agent_id,provider_status_value,
                    f"{key.title()} independent review: {provider_status_value}.",
                    provider,error=provider.get("error"),
                    input_data={"signal_count":len(req.signals)},
                    duration_ms=provider.get("latency_ms"))
        store.log("ai_committee_review",result)
        return result
    except Exception as exc:
        record_external_agent_run("ai_decision_support","error","Gemini committee review failed.",
            error=str(exc),input_data={"signal_count":len(req.signals)})
        store.log("ai_committee_review_error",{"error":str(exc)})
        raise HTTPException(502,"Gemini committee review failed. Check service logs and API quota.")

@app.get("/api/ai/providers")
def ai_provider_status():
    return {
        "gemini":{"configured":bool(settings.gemini_api_keys),"configured_keys":len(settings.gemini_api_keys),
                 "model":settings.gemini_model,"perspectives":3,"independent_provider_count":1},
        **provider_status(settings.groq_api_key,settings.groq_model,
                          settings.openrouter_api_key,settings.openrouter_model),
        "ollama":{"configured":False,"deprecated_for_committee":True,
                  "note":"El comité ya utiliza proveedores cloud; Ollama local no se considera proveedor disponible en Render."},
        "committee_note":"Gemini, Groq y OpenRouter son proveedores distintos. Cada proveedor externo solo cuenta tras una respuesta válida.",
        "quota_manager":ai_quota_manager.status(),
        "safety":"advisory-only; paper-only; no risk override or live order execution",
    }


@app.get("/api/ai/quotas")
async def ai_quota_status():
    result=ai_quota_manager.status()
    result["providers"]["gemini"].update({
        "configured":bool(settings.gemini_api_keys),
        "model":settings.gemini_model,
        "configured_keys":len(settings.gemini_api_keys),
    })
    result["providers"]["groq"].update({
        "configured":bool(settings.groq_api_key.strip()),
        "model":settings.groq_model,
    })
    result["providers"]["openrouter"].update({
        "configured":bool(settings.openrouter_api_key.strip()),
        "model":settings.openrouter_model,
        "account":await openrouter_key_status(settings.openrouter_api_key),
    })
    last_auto_review=store.last_event("ai_auto_committee_review")
    try:
        auto_interval=max(900,min(86400,int(os.getenv("AI_AUTO_REVIEW_INTERVAL_SECONDS","1800"))))
    except (TypeError,ValueError):
        auto_interval=1800
    result["automation"]={
        "enabled":os.getenv("AI_AUTO_REVIEW_ENABLED","true").lower() in {"1","true","yes","on"},
        "interval_seconds":auto_interval,
        "last_run":last_auto_review.get("ts") if last_auto_review else None,
        "policy":"Fresh, risk-approved signals only; advisory reviews never authorize or execute trades.",
    }
    return result


@app.get("/api/ai/memory")
def ai_decision_memory(limit:int=Query(default=50,ge=1,le=200)):
    """Read-only decision memory: recent committee reviews and advisory analyses."""
    rows=store.recent(1000)
    selected=[]
    for event in rows:
        if event.get("kind") not in {"ai_committee_review","ai_auto_committee_review","ai_decision_support","ai_daily_review"}:
            continue
        payload=event.get("payload") or {}
        if isinstance(payload,str):
            try:
                import json
                payload=json.loads(payload)
            except (TypeError,ValueError):
                payload={"unavailable":"Stored payload could not be decoded."}
        selected.append({"ts":event.get("ts"),"kind":event.get("kind"),"payload":payload})
        if len(selected)>=limit:break
    return {"count":len(selected),"decisions":selected,
            "note":"Historical advisory records only; memory does not alter signals or risk limits."}


@app.get("/api/ai/evaluation")
def ai_committee_evaluation():
    """Operational evaluation; predictive accuracy is withheld until outcomes are resolved."""
    events=store.recent(2000)
    return {"committee":evaluate_committee_history(events),
            "prospective_forecasts":evaluate_forecast_history(events),
            "note":"La evaluación de previsiones usa resultados paper resueltos tras el horizonte; las métricas históricas de entrenamiento se muestran por separado."}

@app.post("/api/ai/decision-support")
async def ai_decision_support(req:DecisionSupportRequest):
 if not settings.gemini_api_keys:raise HTTPException(503,"Configure GEMINI_API_KEY through GEMINI_API_KEY_4 to enable Gemini Decision Support.")
 if not req.signals:raise HTTPException(400,"At least one candidate signal is required.")
 try:
  verified_context=_verified_ai_context(req.signals,req.context)
  result=await gemini_decision_support(req.signals,verified_context,settings.gemini_model,settings.gemini_api_keys)
  record_external_agent_run("ai_decision_support","complete","Gemini decision-support review completed.",
      result,input_data={"signal_count":len(req.signals)})
  store.log("ai_decision_support",result)
  return result
 except Exception as exc:
  record_external_agent_run("ai_decision_support","error","Gemini decision-support review failed.",
      error=str(exc),input_data={"signal_count":len(req.signals)})
  store.log("ai_decision_support_error",{"error":str(exc)})
  raise HTTPException(502,"Gemini Decision Support failed. Check service logs and API quota.")

@app.get("/api/ai/keys")
def ai_key_status():
    return key_pool_status(settings.gemini_api_keys)

@app.get("/api/ai/review")
def ai_review_status():
    return {"enabled":settings.ai_daily_review_enabled,"configured":bool(settings.gemini_api_keys),
            "key_pool":key_pool_status(settings.gemini_api_keys), "model":settings.gemini_model,"schedule":"Daily at 23:55 UTC",
            "last_review":store.last_daily_review(),"trade_summary":store.daily_review_summary(limit=100,trades=current_trade_history())}

@app.get("/api/ai/learning")
def ai_learning_status():
    return {"learning":learning_report(),"shadow_champion":last_ai_shadow_champion(),
            "last_cycle":last_ai_experiment_cycle(),
            "policy":"Read-only paper-trade learning; no production parameter changes."}


@app.get("/api/ai/experiments")
def ai_experiment_status():
    return {"enabled":settings.ai_daily_review_enabled,"last_cycle":last_ai_experiment_cycle(),
            "shadow_champion":last_ai_shadow_champion(),
            "policy":"Six-market walk-forward research; explicit human approval required for a shadow benchmark. Production strategy remains unchanged."}


@app.post("/api/ai/experiments/{experiment_id}/approve")
def approve_ai_shadow_experiment(experiment_id:str):
    cycle=last_ai_experiment_cycle()
    if not cycle or cycle.get("status")!="completed":
        raise HTTPException(409,"No completed experiment cycle is available.")
    candidate=next((item for item in cycle.get("experiments",[])
                    if item.get("experiment_id")==experiment_id),None)
    if not candidate:
        raise HTTPException(404,"Experiment not found in the latest cycle.")
    if candidate.get("status")!="eligible_for_human_review":
        raise HTTPException(409,"Only candidates passing all six market walk-forward validations can be approved.")
    previous=last_ai_shadow_champion()
    champion={"status":"shadow_approved","experiment_id":candidate["experiment_id"],
        "name":candidate.get("name"),"params":candidate.get("params"),
        "validation":candidate.get("walk_forward"),"approved_at":datetime.now(timezone.utc).isoformat(),
        "previous":previous,
        "execution_policy":"Research-only shadow benchmark. Never loaded by the production strategy or paper broker."}
    store.log("ai_shadow_champion",champion)
    return {"approved":True,"shadow_champion":champion,
            "production_changed":False,"note":"Approved as a research-only benchmark; production parameters and active positions are untouched."}

@app.post("/api/ai/experiments")
async def ai_experiments_now():
    if not settings.gemini_api_keys:
        raise HTTPException(503,"Configure GEMINI_API_KEY through GEMINI_API_KEY_4 to enable Gemini experiments.")
    if store.daily_review_summary(limit=200,trades=current_trade_history()).get("closed_trades",0)<10:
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
        raise HTTPException(503,"Configure GEMINI_API_KEY through GEMINI_API_KEY_4 in the hosting environment to enable Gemini analysis.")
    last=store.last_daily_review()
    trades=current_trade_history()
    signature=trade_history_signature(trades)
    if (last and last.get("ts","")[:10]==datetime.now(timezone.utc).date().isoformat()
            and last.get("trade_history_signature")==signature):
        return last
    if store.daily_review_summary(trades=trades).get("closed_trades",0)==0:
        raise HTTPException(409,"No completed paper trades are available for analysis yet.")
    try:return await run_daily_ai_review()
    except Exception as exc:
        store.log("ai_daily_review_error",{"error":str(exc)})
        raise HTTPException(502,"Daily AI review failed. Check service logs and Gemini API quota.")

@app.get("/api/market")
def market(symbol:str="BTC/USD",market:str="crypto",timeframe:str="1h",limit:int=300):
 try:
  frame=market_data.candles(symbol,market,timeframe,limit)
  last_ts=completed_bar_as_of(frame)
  if getattr(last_ts,"tzinfo",None) is None:last_ts=last_ts.replace(tzinfo=timezone.utc)
  age=max(0.0,(datetime.now(timezone.utc)-last_ts).total_seconds())
  return {"symbol":symbol,"market":market,"timeframe":timeframe,
   "data_as_of":last_ts.isoformat(),"data_age_seconds":round(age,1),"candle_count":len(frame),
   "provider":frame.attrs.get("provider","unknown"),
   "candles":[{"time":str(i),"open":float(r.open),"high":float(r.high),"low":float(r.low),"close":float(r.close),"volume":float(r.volume)}
   for i,r in frame.iterrows()]}
 except Exception as exc:raise HTTPException(502,f"Market data unavailable: {exc}")

def _fetch_backtest_signal_history(symbol, market, timeframe, start, end, max_bars):
 try:
  return market_data.candles_since(
      symbol, market, timeframe, since=start, until=end, max_bars=max_bars
  )
 except Exception as exc:
  if timeframe != "4h" or "unsupported granularity" not in str(exc).lower():
   raise
  hourly = market_data.candles_since(
      symbol, market, "1h", since=start, until=end,
      max_bars=min(50000, max_bars * 4 + 8)
  )
  grouped = hourly.resample("4h", label="left", closed="left")
  frame = grouped.agg({
      "open": "first", "high": "max", "low": "min",
      "close": "last", "volume": "sum",
  })
  counts = grouped["close"].count()
  current_bucket = pd.Timestamp(end).floor("4h")
  complete_buckets = counts == 4
  current_partial_bucket = (counts.index == current_bucket) & (counts >= 1)
  frame = frame.loc[complete_buckets | current_partial_bucket].dropna(
      subset=["open", "high", "low", "close"]
  )
  frame.attrs["provider"] = f"{hourly.attrs.get('provider', 'CCXT')} (1h resampled to 4h)"
  if frame.empty:
   raise ValueError("The hourly provider history could not form complete 4h candles.") from exc
  return frame


def _fetch_backtest_minute_history(symbol, market, start, end):
 frames = []
 cursor = pd.Timestamp(start)
 end = pd.Timestamp(end)
 for _ in range(100):
  frame = market_data.candles_since(
      symbol, market, "1m", since=cursor, until=end, max_bars=50000
  )
  if frame is None or frame.empty:
   break
  frames.append(frame)
  next_cursor = pd.Timestamp(frame.index[-1]) + pd.Timedelta(minutes=1)
  if next_cursor <= cursor or next_cursor > end:
   break
  cursor = next_cursor
  if len(frame) < 50000:
   break
 if not frames:
  raise ValueError("The provider returned no one-minute execution history.")
 minute_frame = pd.concat(frames).sort_index()
 minute_frame = minute_frame.loc[~minute_frame.index.duplicated(keep="last")]
 if minute_frame.index[0] > pd.Timestamp(start) + pd.Timedelta(minutes=1):
  raise ValueError("One-minute history does not cover the required ATR warm-up.")
 if minute_frame.index[-1] < end - pd.Timedelta(minutes=1):
  raise ValueError("One-minute history does not cover the final signal interval.")
 return minute_frame


def _run_api_backtest(req):
 if req.market == "crypto" and req.timeframe in {"1h", "4h", "1d"}:
  duration = {"1h": pd.Timedelta(hours=1),
              "4h": pd.Timedelta(hours=4),
              "1d": pd.Timedelta(days=1)}[req.timeframe]
  now = pd.Timestamp.now(tz="UTC").floor("min") - pd.Timedelta(minutes=1)
  bar_limit = max(req.limit, 63)
  window = min(duration * bar_limit, pd.Timedelta(days=180))
  signal_start = (now - window).floor(duration)
  signal_frame = _fetch_backtest_signal_history(
      req.symbol, req.market, req.timeframe,
      signal_start, now, bar_limit
  )
  completed_boundary = now.floor(duration)
  # Keep the current forming signal candle as the final interval marker.
  # Strategy functions intentionally drop that last row when generating signals.
  signal_frame = signal_frame.loc[signal_frame.index <= completed_boundary]
  if len(signal_frame) < 63:
   raise ValueError("At least 63 signal candles including the forming interval marker are required.")
  if pd.Timestamp(signal_frame.index[-1]) != completed_boundary:
   raise ValueError("Provider did not return the current forming signal candle; refusing a one-bar-late replay.")
  first_eval = pd.Timestamp(signal_frame.index[61])
  # ATR validation requires 60 completed hourly bars before the first
  # execution interval, including for short requested signal-history windows.
  minute_start = max(first_eval - pd.Timedelta(hours=60),
                     pd.Timestamp(signal_frame.index[0]))
  # Replay the current interval only through the latest completed 1m candle.
  minute_frame = _fetch_backtest_minute_history(
      req.symbol, req.market, minute_start, now
  )
  result = run_intrabar_backtest(
      signal_frame, minute_frame, req.timeframe,
      initial_balance=settings.initial_balance,
      fee_rate=settings.fee_rate,
      spread_bps=settings.spread_bps,
      slippage_bps=settings.slippage_bps,
      risk_fraction=settings.risk_per_trade,
      max_exposure=settings.max_exposure,
      max_daily_loss=settings.max_daily_loss,
      max_drawdown=settings.max_drawdown,
      symbol=req.symbol, market=req.market,
  )
  result["market"] = req.market
  result["intrabar_replay"] = True
  result["execution_timeframe"] = "1m"
  result["trailing_atr_timeframe"] = "1h"
  result["data_provider"] = minute_frame.attrs.get("provider", "CCXT")
  return result

 frame = market_data.candles(req.symbol, req.market, req.timeframe, req.limit)
 result = run_backtest(
     frame, settings.initial_balance, settings.fee_rate,
     settings.spread_bps, settings.slippage_bps,
     settings.risk_per_trade,
     max_exposure=settings.max_exposure,
     max_daily_loss=settings.max_daily_loss,
     max_drawdown=settings.max_drawdown,
     symbol=req.symbol,
 )
 result["market"] = req.market
 result["intrabar_replay"] = False
 result["execution_timeframe"] = req.timeframe
 result["warning"] = (
     str(result.get("warning", "")) +
     " This provider/timeframe path uses signal-timeframe OHLCV; it does not claim 1m intrabar replay."
 ).strip()
 return result


@app.post("/api/backtest")
def backtest(req:BacktestRequest):
 try:
  result=_run_api_backtest(req)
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
   data_as_of=completed_bar_as_of(frame)
   freshness=market_data_freshness(data_as_of,timeframe)
   if freshness["stale"]:
    stale_result={"symbol":symbol,"market":market,"timeframe":timeframe,
        "status":"stale_data","data_as_of":data_as_of.isoformat(),
        "data_age_seconds":freshness["age_seconds"],
        "max_age_seconds":freshness["max_age_seconds"],"signals":[],
        "selected_signal":None,
        "paper_execution":{"opened":False,
            "reason":"Stale market data; entries, position supervision and mark updates are blocked."}}
    results.append(stale_result)
    store.log("stale_market_data",stale_result)
    continue
   with broker_lock:
    position=broker.positions.get(symbol)
    open_positions_snapshot=dict(broker.positions)
    # Trade review only uses the most recent 100 records; avoid copying lifetime history.
    trade_history_snapshot=list(broker.trades[-100:])
   order_book=None
   if market=="crypto":
    try:order_book=market_data.order_book(symbol,market,20)
    except Exception:order_book=None
   analysis=pipeline.run(frame,symbol,market_frames=frames,news_items=news_items,position=position,
       open_positions=open_positions_snapshot,trade_history=trade_history_snapshot,timeframe=timeframe,
       fee_rate=settings.fee_rate,spread_bps=settings.spread_bps,slippage_bps=settings.slippage_bps,
       order_book=order_book,macro_context=dict(macro_context_cache))
   # Build a fresh cross-market risk universe. Stale cached candles are excluded;
   # insufficient history blocks only new entries, never changes existing positions.
   with research_lock:
    budget_frames=dict(latest_research_frames)
    budget_metadata=dict(latest_research)
   budget_frames.update(frames)
   fresh_budget_frames={}
   for budget_symbol,budget_frame in budget_frames.items():
    try:
     budget_as_of=completed_bar_as_of(budget_frame)
     budget_timeframe=(timeframe if budget_symbol in frames else
                       budget_metadata.get(budget_symbol,{}).get("timeframe",timeframe))
     budget_freshness=market_data_freshness(budget_as_of,budget_timeframe)
     if not budget_freshness["stale"]:
      fresh_budget_frames[budget_symbol]=budget_frame
    except (TypeError,ValueError,KeyError):
     continue
   portfolio_budget=dynamic_risk_budget(fresh_budget_frames,symbol,open_positions_snapshot)
   try:
    # AgentPipeline already combines specialist throttle and its local budget.
    # Rebuild from the raw throttle here so the cross-market budget is applied once.
    base_risk_multiplier=float(
        analysis.get("specialists",{}).get("risk_throttle",{}).get("risk_multiplier",0.0)
    )
   except (TypeError,ValueError,OverflowError):
    base_risk_multiplier=0.0
   if not math.isfinite(base_risk_multiplier) or base_risk_multiplier<=0:
    base_risk_multiplier=0.0
   base_risk_multiplier=min(1.0,base_risk_multiplier)
   budget_multiplier=(portfolio_budget.get("risk_scale",0.0)
                      if portfolio_budget.get("status")=="complete" else 0.0)
   analysis["base_risk_multiplier"]=round(base_risk_multiplier,4)
   analysis["portfolio_budget"]=portfolio_budget
   analysis["risk_multiplier"]=round(base_risk_multiplier*budget_multiplier,4)
   with research_lock:
    predictive=analysis.get("specialists",{}).get("predictive_model",{})
    completed_history=[
        {"ts":idx.isoformat() if hasattr(idx,"isoformat") else str(idx),"close":float(row.close)}
        for idx,row in frame.iloc[:-1].iterrows()
    ]
    forecast_audit=record_and_resolve_forecasts(
        store,symbol,market,timeframe,data_as_of.isoformat(),
        float(frame.close.iloc[-2]),predictive,completed_history)
    analysis["forecast_audit"]=forecast_audit
    for stage in analysis.get("pipeline",[]):
     if stage["agent"]=="order_flow" and stage.get("status")!="complete":
      previous=agent_last_runs.get("order_flow")
      if previous and previous.get("status")=="complete":continue
     record_agent_run(stage, {
         "symbol": symbol,
         "data_as_of": data_as_of.isoformat(),
         "data_provider": frame.attrs.get("provider", "unknown"),
     }, market, timeframe)
    # Refresh insertion order so the cache evicts least-recently-used symbols.
    latest_research.pop(symbol, None)
    latest_research_frames.pop(symbol, None)
    latest_research[symbol]={"symbol":symbol,"market":market,"timeframe":timeframe,
        "ts":datetime.now(timezone.utc).isoformat(),
        "data_provider":frame.attrs.get("provider","unknown"),
        "data_as_of":data_as_of.isoformat(),
        "data_age_seconds":freshness["age_seconds"],
        "selected_signal":analysis.get("selected_signal"),
        "risk_multiplier":analysis.get("risk_multiplier"),"portfolio_budget":analysis.get("portfolio_budget"),"specialists":analysis.get("specialists",{}),
        "agent_errors":analysis.get("agent_errors",{}),
        "gate":analysis.get("specialist_gate",{})}
    latest_research_frames[symbol]=frame
    while len(latest_research) > MAX_RESEARCH_CACHE_SYMBOLS:
        oldest=next(iter(latest_research))
        latest_research.pop(oldest, None)
        latest_research_frames.pop(oldest, None)
    supervisor_closed=False
   closed=None
   selected=analysis["selected_signal"]
   item={**analysis,"status":("error" if analysis.get("error") else "degraded" if analysis.get("agent_errors") else "ok"),
       "data_as_of":data_as_of.isoformat(),"data_age_seconds":freshness["age_seconds"],
       "max_age_seconds":freshness["max_age_seconds"],
       "data_provider":frame.attrs.get("provider","unknown"),"closed_position":None}
   gate=item.get("specialist_gate",{"allowed":True,"reasons":[]})
   signal_key=None
   entry_guard={"allowed":False,"reason":"No signal selected."}
   if selected:
    signal_key="|".join((symbol,timeframe,data_as_of.isoformat(),
                         str(selected.get("strategy","")),str(selected.get("side",""))))
    try:
     quote_frame=market_data.candles(symbol,market,"1m",100)
     quote_as_of=completed_bar_as_of(quote_frame)
     quote_freshness=market_data_freshness(quote_as_of,"1m")
     if quote_freshness["stale"]:
      raise ValueError("Current one-minute quote is stale.")
     quote_completed=quote_frame.iloc[:-1] if len(quote_frame)>1 else quote_frame
     current_price=float(quote_completed.close.iloc[-1])
     reference_price=float(selected["price"])
     signal_atr=float(atr(frame.iloc[:-1]).iloc[-1])
     if not all(math.isfinite(x) and x>0 for x in
                (current_price,reference_price,signal_atr)):
      raise ValueError("Signal or execution quote is invalid.")
     deviation=abs(current_price-reference_price)
     if deviation>0.5*signal_atr:
      raise ValueError("Price moved more than 0.5 signal-timeframe ATR; candidate expired.")
     adjusted_signal,adjustment_error=rebase_signal(
         Signal(**selected),current_price,signal_atr,max_distance_atr=0.5)
     if adjustment_error:
      raise ValueError(adjustment_error)
     selected=adjusted_signal.__dict__
     entry_guard={"allowed":True,"price":current_price,
                  "price_source":"fresh_completed_1m_close",
                  "signal_reference":reference_price,"deviation_atr":round(deviation/signal_atr,4),
                  "signal_key":signal_key}
    except Exception as quote_error:
     entry_guard={"allowed":False,"reason":str(quote_error)}
   item["entry_guard"]=entry_guard
   closed=None
   # Open-position marks, stops and targets are exclusively managed by the
   # minute supervisor. The slower signal timeframe must never close a trade.
   with broker_lock:
    if selected:
     if not gate.get("allowed",True):
      item["paper_execution"]={"opened":False,"reason":"; ".join(gate.get("reasons",[]))}
     elif not entry_guard.get("allowed"):
      item["paper_execution"]={"opened":False,"reason":entry_guard.get("reason","Execution quote validation failed.")}
     elif not cloud_persistence_allows_entries(cloud_store):
      item["paper_execution"]={"opened":False,"reason":"Supabase persistence degraded; new paper entries are blocked until cloud persistence recovers."}
     elif (supervision_gate := position_supervision_allows_entries(
         last_position_supervision_cycle, len(broker.positions)
     ))[0] is False:
      item["paper_execution"]={"opened":False,"reason":supervision_gate[1]}
     elif not broker.paused and not broker.lock_reason:
      item["paper_execution"]=broker.open(
          Signal(**selected),risk_scale=analysis.get("risk_multiplier",1.0),
          signal_key=signal_key)
     else:
      item["paper_execution"]={"opened":False,"reason":broker.lock_reason or "Trading paused."}
   item["closed_position"]=None
   if selected:
    store.log("signal",item)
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
 with broker_lock: state=broker.state()
 store.log("portfolio_snapshot",{"equity":state["equity"],"cash":state["cash"],
     "drawdown":state["drawdown"],"open_positions":len(state["open_positions"])})
 persist_broker_state()
 return {"results":results,"state":state,"agent_count":21}

@app.post("/api/scan")
def scan(symbols:list[str]=Query(default=["BTC/USD","ETH/USD","SOL/USD"]),market:str="crypto",timeframe:str="1h"):
 with scan_lock:return _scan_impl(symbols,market,timeframe)

@app.post("/api/pause")
def pause():
 with broker_lock:
  broker.paused=True
 store.log("control",{"paused":True});persist_broker_state()
 return {"paused":True}

@app.post("/api/resume")
def resume():
 with broker_lock:
  if broker.lock_reason:raise HTTPException(409,f"Risk lock cannot be bypassed: {broker.lock_reason}")
  broker.paused=False
 store.log("control",{"paused":False});persist_broker_state()
 return {"paused":False}

@app.post("/api/risk/unlock-drawdown")
def unlock_drawdown(acknowledge: bool = Query(default=False)):
    """Explicit, authenticated drawdown-lock release after a flat-account recovery."""
    if not acknowledge:
        raise HTTPException(400, "Set acknowledge=true to explicitly confirm drawdown-lock review.")
    if not scan_lock.acquire(blocking=False):
        raise HTTPException(409, "A market scan is active; retry the risk-lock release after it finishes.")
    try:
        with broker_lock:
            previous_state = broker.export_state()
            result = broker.release_drawdown_lock(acknowledged=True)
            if not result.get("released"):
                raise HTTPException(409, result.get("reason", "Drawdown lock cannot be released."))
            if not persist_broker_state():
                broker.restore_state(previous_state)
                raise HTTPException(503, "Risk-lock release was not persisted; the drawdown lock remains active.")
        store.log("risk_lock_release", result)
        return result
    finally:
        scan_lock.release()

@app.post("/api/paper/archive-reset")
def archive_reset_paper_account(acknowledge: bool = Query(default=False)):
    """Archive and verify the current account in Supabase before resetting Paper Trading."""
    global broker
    if not acknowledge:
        raise HTTPException(400, "Set acknowledge=true to confirm archive and Paper account reset.")
    if not cloud_store.enabled:
        raise HTTPException(503, "Supabase is required; current Paper account was not changed.")
    if not scan_lock.acquire(blocking=False):
        raise HTTPException(409, "A market scan is active; retry the archive/reset after it finishes.")
    try:
        with broker_lock:
            previous_broker = broker
            previous_state = deepcopy(previous_broker.export_state())
            try:
                archive = cloud_store.archive_paper_account(previous_state)
            except Exception as exc:
                raise HTTPException(503, f"Archive verification failed; Paper account was not reset: {exc}")
            fresh_broker = PaperBroker(settings.initial_balance, settings.fee_rate,
                settings.spread_bps, settings.slippage_bps, settings.risk_per_trade,
                settings.max_exposure, settings.max_daily_loss, settings.max_drawdown)
            broker = fresh_broker
            try:
                if not persist_broker_state():
                    raise RuntimeError("New Paper account state could not be saved to Supabase.")
                persisted = cloud_store.load_state()
                if persisted != fresh_broker.export_state():
                    raise RuntimeError("New Paper account state failed read-after-write verification.")
            except Exception as exc:
                broker = previous_broker
                try:
                    previous_broker.restore_state(previous_state)
                    if not persist_broker_state():
                        previous_broker.paused = True
                        previous_broker.lock_reason = "Archive/reset rollback persistence failed; entries blocked."
                except Exception:
                    previous_broker.paused = True
                    previous_broker.lock_reason = "Archive/reset rollback failed; entries blocked."
                raise HTTPException(503, f"Reset was rolled back; previous account retained. {exc}")
            store.log("paper_account_reset", {
                "archive_id": archive["archive_id"], "archive_verified": True,
                "previous_closed_trades": len(previous_state.get("trades", [])),
                "previous_open_positions": len(previous_state.get("positions", [])),
                "new_initial_balance": settings.initial_balance, "mode": "paper-only",
            })
            return {"reset": True, "mode": "paper-only", "archive": archive,
                    "new_account": {"initial_balance": fresh_broker.initial_balance,
                                    "equity": fresh_broker.state()["equity"],
                                    "open_positions": 0, "closed_trades": 0}}
    finally:
        scan_lock.release()
@app.post("/api/close/{symbol:path}")
def close(symbol:str):
 """Compatibility alias: never accept a client-supplied execution price."""
 return close_current(symbol)

@app.post("/api/close-current/{symbol:path}")
def close_current(symbol:str):
    """Manually close a paper position only at a fresh completed one-minute quote."""
    with broker_lock:
        position_snapshot=broker.positions.get(symbol)
        if position_snapshot is None:
            raise HTTPException(404,"No open paper position for this symbol.")

    price=None
    price_source="fresh_1m_close"
    try:
        frame=market_data.candles(symbol,market_for_symbol(symbol),"1m",100)
        if frame is not None and len(frame)>=30:
            as_of=completed_bar_as_of(frame)
            freshness=market_data_freshness(as_of,"1m")
            if not freshness["stale"]:
                completed=frame.iloc[:-1] if len(frame)>1 else frame
                candidate=float(completed.close.iloc[-1])
                if math.isfinite(candidate) and candidate>0:
                    price=candidate
                    price_source="fresh_1m_close"
    except Exception:
        # Fail closed rather than inventing or accepting a caller-provided price.
        pass

    if price is None:
        raise HTTPException(503,"No fresh market quote is available; manual close was not executed.")

    with broker_lock:
        if broker.positions.get(symbol) is not position_snapshot:
            raise HTTPException(409,"Paper position changed while fetching the quote; retry the manual close.")
        result=broker.close(symbol,price,"manual")
    if result.get("closed"):
        store.log("trade",result)
        persist_broker_state()
        try:
            notify(f"QUANTFORGE PAPER CLOSE: {symbol} | P/L {result['pnl']:.2f}")
        except Exception as exc:
            store.log("telegram_error",{"symbol":symbol,"error":str(exc)})
        return {**result,"price_source":price_source}
    return result
