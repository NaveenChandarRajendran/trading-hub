"""
main.py - FastAPI server of Trading Hub: serves the built UI and every API.

Run (in this folder): python main.py      then open http://127.0.0.1:8000 and log in
DHAN_CLIENT_ID, DHAN_ACCESS_TOKEN and DATABASE_URL are read from backend/.env.local (variables already set win).
Options:  --port 8000  --strikes 7  --track NIFTY,BANKNIFTY  --force  --host 127.0.0.1
Users: python scripts/create_user.py --username naveen --name "Naveen" (no sign-up page).

Login (auth.py, ADR 0008): every route below and both WebSockets need a session cookie (401 / close 4401 without one).
Open without one: POST /api/auth/login and the UI page (GET /).

Endpoints:
    POST /api/auth/login | /api/auth/logout, GET /api/auth/me   (auth_api.py)
    /api/strategies[/{id}[/capital|reset|archive|unarchive]]   (the user's own strategies; strategies_api.py)
    /api/plans[/{id}], /api/strategies/{id}/plan               (growth plans + tracker inputs; growth_plans_api.py)
    /api/builder/drafts|margin|positions                      (Strategy Builder; builder_api.py)
    /api/options/basket|exit|positions                        (options strategies, ADR 0010; options_api.py)
    GET  /api/trending-oi?symbol=NIFTY&expiry=2026-10-27&interval=5
    GET  /api/expiries?symbol=NIFTY
    GET  /api/option-chain?symbol=NIFTY&expiry=2026-10-27   (shared, cached Dhan chain for the live OI pages)
    GET  /api/dashboard/summary?symbol=NIFTY&expiry=&stocks=HDFCBANK,...   (dashboard glance cards, see dashboard_api.py)
    GET  /api/quotes?symbols=HDFCBANK,ICICIBANK   (live prices of NSE stocks, for index components)
    GET  /api/history?symbol=HDFCBANK             (daily candles, for the previous close)
    GET  /api/sr/history?symbol=NIFTY&expiry=&date=   (OI support / resistance level history, see sr_api.py)
    GET|PUT|DELETE /api/dashboard/fixed-levels?index=&expiry=   (Dashboard "Fix zones", see dashboard_levels_api.py)
    /api/algo/*                                  (OI breakout algo, paper only: status, events, day, reports; algo_api.py)
    /api/scalper/*                               (Power Scalper, paper only: Scalper account, orders, OCO, reports)
    GET  /api/status
    POST /api/token   {"accessToken": "..."}   (replace an expired token without restarting)
    /api/paper/*, /ws/paper                     (paper trading, simulation only: see paper_api.py)

Storage: Postgres only (DATABASE_URL, e.g. postgresql://USER:PASSWORD@localhost:5432/algo_trading). Without it, or
when the database can't be reached, the backend refuses to start; there is no JSON-file fallback. ./data only holds
caches (Dhan instrument lists).
"""
import argparse
import logging
import os
import re
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from calc import build_rows, select_for_interval
from chain_cache import FALLBACK_LOT_SIZE, chain_response, strike_rows
from last_trades import LastTrades
import algo_api
import auth_api
import scalper_api
import algo_config
import orb_config as orb_cfg
import orb_quick_config as orbq_cfg
import toi_tight_config as tight_cfg
import trending_oi_algo_config as toi_cfg
import dashboard_api
import dashboard_levels_api
import builder_api
import options_api
import growth_plans_api
from algo_filters import load_constituents
from algo_service import AlgoData, AlgoService
from auth import Auth, AuthMiddleware, AuthPgStore
from candles import parse_intraday, recent_sessions
import paper_api
from paper_levels import TrackerLevels
import sr_api
import strategies_api
from dhan_client import SCRIP, DhanClient, DhanError, TokenExpired
from dhan_feed import DhanFeed
from instruments import OptionInstruments, SecurityIds
from envfile import load_env_file
from store import IST, PaperPgStore, PgStore
from builder import Drafts
from growth_plans import Plans
from strategies import Strategies, bootstrap, ensure_algo_strategy, ensure_toi_strategy
from tracker import Tracker

ALLOWED_INTERVALS = (1, 3, 5, 10, 15, 30)
EXPIRY_CACHE_SECONDS = 3600
QUOTE_CACHE_SECONDS = 2.0
MAX_SYMBOLS = 100
HISTORY_DAYS = 10
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(REPO, "frontend", "dist")
UI_MISSING = ("<!doctype html><meta charset=utf-8><title>Trading Hub</title><body style='font-family:sans-serif;padding:2rem'>"
              "<h1>Trading Hub</h1><p>The UI is not built yet. Run <code>npm run build</code> in <code>frontend/</code>, "
              "then reload this page.</p>")


class TokenBody(BaseModel):
    accessToken: str


def strategy_live(paper, algo, st, options=None, toi=None, orb=None, orbq=None, tight=None):
    """(unbooked P&L, open positions) of a strategy today: its paper Book, an algo's broker (the Trending OI Algo's or
    the ORB Algo's for its own account, else the OI breakout algo's), or its options engine."""
    if st["kind"] == "options":
        return options.live(st) if options else (0.0, 0)
    if st["kind"] == "algo":
        for svc, name in ((toi, toi_cfg.STRATEGY_NAME), (orb, orb_cfg.STRATEGY_NAME), (orbq, orbq_cfg.STRATEGY_NAME),
                          (tight, tight_cfg.STRATEGY_NAME)):
            if svc is not None and svc.broker is not None and svc.broker.account.get("strategy_id") == st["id"]:
                algo = svc
                break
            if st["name"] == name:  # that algo's strategy, but the algo isn't placing orders here
                return 0.0, 0
        broker = algo.broker if algo else None
        if broker is None or broker.engine is None:
            return 0.0, 0
        with algo.lock:
            return broker.engine.unrealized(), sum(p.open_qty > 0 for p in broker.engine.positions.values())
    book = paper.book(st)
    with paper.lock:
        return book.engine.unrealized(), sum(p.open_qty > 0 for p in book.engine.positions.values())


def create_app(tracker, track=(), security_ids=None, paper=None, instruments=None, algo_mode=None, scalper=None, *, auth,
               ui_dir=None, toi_mode=None, orb_mode=None, telegram=None, orb_quick_mode=None, toi_tight_mode=None,
               recap_db=None):
    """telegram: {"token", "chat_id", "user"} starts the PAPER-only Telegram bot (ADR 0015; needs paper), or a
    function (paper, strategies) -> bot with start() / stop() (tests). None: no bot.
    paper: optional paper_api.PaperService; its routes and feed are added when given.
    algo_mode: "paper" | "signals" | "off" runs the OI breakout algo (needs paper; None = not created, as in tests).
    toi_mode: the same for the Trending OI Algo (toi_algo_service.py; Postgres only).
    orb_mode: the same for the ORB Algo (orb_service.py; Postgres only).
    orb_quick_mode: the same for ORB Quick (orb_quick_service.py; Postgres only).
    scalper: True creates the Power Scalper service (needs paper), or pass a ScalperService (tests).
    instruments: OptionInstruments for lot sizes (defaults to the paper service's; a fallback table without either).
    auth: auth.Auth (required): AuthMiddleware puts every route except the login call and the UI page behind a session.
    ui_dir: folder with the built UI (frontend/dist); GET / serves its index.html."""
    expiry_cache = {}  # symbol -> (time, [expiries])
    quote_cache = {}  # tuple(ids) -> (time, quotes)
    quote_lock = threading.Lock()
    history_cache = {}  # (symbol, IST date) -> {"timestamp": [...], "close": [...]}
    sec_ids = security_ids or SecurityIds()  # symbol -> Dhan security ID; cache in data/security_ids.json
    instruments = instruments or (paper.instruments if paper else None)
    lot_cache = {}  # (symbol, expiry) -> lot size from Dhan's instrument list

    def lot_size(symbol, expiry):
        if (symbol, expiry) not in lot_cache:
            lot = None
            try:
                rows = instruments.chain(symbol, expiry) if instruments else []
                lot = next((r[k]["lotSize"] for r in rows for k in ("ce", "pe") if r[k]), None)
            except Exception as e:  # instrument CSV unreachable and no cache yet
                logging.getLogger("main").warning("lot size for %s %s unavailable: %s", symbol, expiry, e)
            if lot is None:
                return FALLBACK_LOT_SIZE[symbol]  # not cached, so the instrument list is tried again next time
            lot_cache[(symbol, expiry)] = lot
        return lot_cache[(symbol, expiry)]

    def get_expiries(symbol):
        hit = expiry_cache.get(symbol)
        if hit and time.time() - hit[0] < EXPIRY_CACHE_SECONDS:
            return hit[1]
        exps = tracker.client.expiries(symbol)
        expiry_cache[symbol] = (time.time(), exps)
        return exps

    def quotes_for_ids(security_ids):
        """Live prices for NSE stocks. One Dhan call serves everybody asking within QUOTE_CACHE_SECONDS."""
        key = tuple(sorted(set(security_ids)))
        with quote_lock:
            hit = quote_cache.get(key)
            if hit and time.time() - hit[0] < QUOTE_CACHE_SECONDS:
                return hit[1]
            q = tracker.client.ohlc(key) if key else {}
            quote_cache[key] = (time.time(), q)
            return q

    def cached_history(sym):
        """Daily candles already fetched today, or None (never calls Dhan)."""
        return history_cache.get((sym, datetime.now(IST).date().isoformat()))

    def history_for(sym, security_id):
        """Daily candles for one stock, cached per IST day: candles before today do not change during the day.
        Failures are never cached, so they are retried. Raises TokenExpired / DhanError."""
        today = datetime.now(IST).date()
        key = (sym, today.isoformat())
        hit = history_cache.get(key)
        if hit is None:
            hit = tracker.client.historical(security_id, (today - timedelta(days=HISTORY_DAYS)).isoformat(), today.isoformat())
            history_cache[key] = hit
        return hit

    if scalper is True and paper:
        from scalper_service import ScalperService
        scalper = ScalperService(paper.store, paper, paper.instruments, clock=paper.clock,
                                 intraday=lambda sym, frm, to, sid: tracker.client.intraday(sym, frm, to, option_id=sid))
    options = None
    if paper:  # options strategies (ADR 0010): multi-leg baskets held to expiry
        from options_service import OptionsService, dhan_spot_close
        options = OptionsService(paper.store, paper, margin_multi=getattr(tracker.client, "margin_multi", None),
                                 clock=paper.clock,
                                 spot_close=dhan_spot_close(tracker.client) if hasattr(tracker.client, "intraday") else None)
    algo = None
    if paper and algo_mode in ("paper", "signals"):
        constituents = load_constituents()
        algo_warmer = dashboard_api.HistoryWarmer(history_for)

        def algo_chain(symbol, expiry):
            entry, _cached = tracker.chains.get(symbol, expiry)
            return {"spot": entry.chain["spot"], "oc": entry.chain["oc"], "lotSize": lot_size(symbol, expiry)}

        def algo_trending(symbol, expiry):
            rows = trending_oi_body(symbol, expiry, algo_config.TOI_INTERVAL)["rows"]
            return rows[0] if rows else None

        def algo_components(symbol):
            lst = constituents[symbol]
            ids, _unknown = sec_ids.resolve([c["symbol"] for c in lst])
            by_id = quotes_for_ids(list(ids.values()))
            quotes = {sym: by_id[str(sid)]["ltp"] for sym, sid in ids.items() if str(sid) in by_id}
            history, missing = {}, {}
            for sym, sid in ids.items():
                h = cached_history(sym)
                if h is None:
                    missing[sym] = sid
                else:
                    history[sym] = h
            if missing:
                algo_warmer.request(missing)  # previous closes load in the background; no verdict until then
            return {"constituents": lst, "quotes": quotes, "history": history}

        def algo_intraday(symbol):
            sessions = recent_sessions(datetime.now(IST).date())
            frm, to = f"{sessions[0]} 09:15:00", f"{sessions[-1] + timedelta(days=1)} 09:15:00"  # toDate is exclusive
            return parse_intraday(tracker.client.intraday(symbol, frm, to))

        algo = AlgoService(paper.store, paper, paper.instruments, AlgoData(
            expiries=get_expiries, chain=algo_chain, trending=algo_trending, components=algo_components,
            intraday=algo_intraday, token_expired=lambda: tracker.client.token_expired,
            check_token=getattr(tracker.client, "check_token", None)),
            clock=paper.clock, mode=algo_mode)

    toi = None
    if paper and toi_mode in ("paper", "signals") and getattr(paper.store, "pg", None) is not None:
        from toi_algo_service import ToiAlgoService, ToiData
        from toi_algo_store import PgToiStore

        def toi_trending(interval):
            return trending_oi_body("NIFTY", get_expiries("NIFTY")[0], interval)["rows"]  # newest first

        def toi_history(future_id=None):
            sessions = recent_sessions(datetime.now(IST).date())
            frm, to = f"{sessions[0]} 09:15:00", f"{sessions[-1] + timedelta(days=1)} 09:15:00"  # toDate is exclusive
            return parse_intraday(tracker.client.intraday("NIFTY", frm, to, future_id=future_id))

        def toi_levels(day):
            row = paper.store.algo_levels(day).get("NIFTY")
            return {k: v for k, v in row["levels"].items()} if row else None

        def toi_chain(expiry):
            entry, _cached = tracker.chains.get("NIFTY", expiry)
            return {"spot": entry.chain["spot"], "oc": entry.chain["oc"], "lotSize": lot_size("NIFTY", expiry)}

        toi = ToiAlgoService(paper.store, PgToiStore(paper.store.pg), paper, paper.instruments, ToiData(
            expiries=lambda: get_expiries("NIFTY"), chain=toi_chain, trending_rows=toi_trending,
            intraday=lambda: toi_history(), future_intraday=lambda sid: toi_history(sid),
            futures=lambda: paper.instruments.futures() if hasattr(paper.instruments, "futures") else [],
            levels=toi_levels, token_expired=lambda: tracker.client.token_expired), clock=paper.clock, mode=toi_mode)

    tight = None  # Trending OI Algo – Tight Exits (ADR 0019): its own service, store and data calls
    if paper and toi_tight_mode in ("paper", "signals") and getattr(paper.store, "pg", None) is not None:
        from toi_algo_service import ToiData
        from toi_tight_service import ToiTightService
        from toi_tight_store import PgTightStore, TightPool

        def tight_history(future_id=None):
            sessions = recent_sessions(datetime.now(IST).date())
            frm, to = f"{sessions[0]} 09:15:00", f"{sessions[-1] + timedelta(days=1)} 09:15:00"  # toDate is exclusive
            return parse_intraday(tracker.client.intraday("NIFTY", frm, to, future_id=future_id))

        def tight_levels(day):
            row = paper.store.algo_levels(day).get("NIFTY")
            return {k: v for k, v in row["levels"].items()} if row else None

        def tight_chain(expiry):
            entry, _cached = tracker.chains.get("NIFTY", expiry)
            return {"spot": entry.chain["spot"], "oc": entry.chain["oc"], "lotSize": lot_size("NIFTY", expiry)}

        tight_dsn = os.getenv("DATABASE_URL", "").strip()  # its own 2-connection pool, off the shared one (tests: shared)
        tight_pg = TightPool(tight_dsn) if tight_dsn else paper.store.pg
        tight = ToiTightService(paper.store, PgTightStore(tight_pg), paper, paper.instruments, ToiData(
            expiries=lambda: get_expiries("NIFTY"), chain=tight_chain,
            trending_rows=lambda interval: trending_oi_body("NIFTY", get_expiries("NIFTY")[0], interval)["rows"],
            intraday=lambda: tight_history(), future_intraday=lambda sid: tight_history(sid),
            futures=lambda: paper.instruments.futures() if hasattr(paper.instruments, "futures") else [],
            levels=tight_levels, token_expired=lambda: tracker.client.token_expired), clock=paper.clock, mode=toi_tight_mode)

    def orb_history():  # from 09:00: from 09:15:00 Dhan leaves out the first day's 09:15 candle; toDate is exclusive
        sessions = recent_sessions(datetime.now(IST).date())
        frm, to = f"{sessions[0]} 09:00:00", f"{sessions[-1] + timedelta(days=1)} 09:00:00"
        return parse_intraday(tracker.client.intraday("NIFTY", frm, to))

    def orb_chain(expiry):
        entry, _cached = tracker.chains.get("NIFTY", expiry)
        return {"spot": entry.chain["spot"], "oc": entry.chain["oc"], "lotSize": lot_size("NIFTY", expiry)}

    def orb_data():  # what the ORB Algo and ORB Quick read besides the feed (the same NIFTY sources)
        from orb_service import OrbData
        return OrbData(expiries=lambda: get_expiries("NIFTY"), chain=orb_chain, intraday=orb_history,
                       token_expired=lambda: tracker.client.token_expired)

    orb = None
    if paper and orb_mode in ("paper", "signals") and getattr(paper.store, "pg", None) is not None:
        from orb_service import OrbAlgoService
        from orb_store import PgOrbStore
        orb = OrbAlgoService(paper.store, PgOrbStore(paper.store.pg), paper, paper.instruments, orb_data(),
                             clock=paper.clock, mode=orb_mode)

    orbq = None
    if paper and orb_quick_mode in ("paper", "signals") and getattr(paper.store, "pg", None) is not None:
        from orb_quick_service import OrbQuickService
        from orb_store import QUICK_SUM, PgOrbStore
        orbq = OrbQuickService(paper.store, PgOrbStore(paper.store.pg, prefix="orb_quick", summary_cols=QUICK_SUM), paper,
                               paper.instruments, orb_data(), clock=paper.clock, mode=orb_quick_mode)

    def start_default_tracking():
        tracker.restore_today()  # resume whatever was tracked earlier today (backend restarted mid-session)
        for sym in track:
            try:
                tracker.register(sym, get_expiries(sym)[0])
            except Exception as e:  # token missing/expired etc. - page can still register later
                logging.getLogger("main").warning("could not auto-track %s: %s", sym, e)

    bots = []  # the Telegram bot, once the strategies exist (below)

    recorder = recap_svc = None  # Trade Recap (ADR 0020): read-only per-minute P&L of every active paper account
    if paper and recap_db is not None:
        from holidays import NSE_HOLIDAYS as _HOLIDAYS
        from pnl_recorder import PnlRecorder, paper_sources
        from recap_api import RecapService
        recorder = PnlRecorder(paper_sources(paper, [("OI Breakout Algo", algo), ("Trending OI Algo", toi),
                                                     ("Trending OI – Tight Exits", tight), ("ORB Algo", orb),
                                                     ("ORB Quick", orbq)]),
                               recap_db, paper.clock, holidays=frozenset(_HOLIDAYS), instruments=paper.instruments)
        recap_svc = RecapService(recap_db, paper.clock, paper.instruments, frozenset(_HOLIDAYS))

    @asynccontextmanager
    async def lifespan(_app):
        tracker.start()
        if paper:
            paper.start()
        threading.Thread(target=start_default_tracking, daemon=True).start()
        if algo:
            algo.start()
        if toi:
            toi.start()
        if tight:
            tight.start()
        if recorder:
            recorder.start()
        if orb:
            orb.start()
        if orbq:
            orbq.start()
        if scalper:
            scalper.start()
        if options:
            try:
                options.load_all()
            except Exception:
                logging.getLogger("main").exception("options strategies could not be loaded")
            options.start()
        for bot in bots:
            try:
                bot.start()
            except Exception:
                logging.getLogger("main").exception("Telegram bot not started; the backend runs on without it")
        yield
        for bot in bots:
            bot.stop()
        if scalper:
            scalper.stop()
        if recorder:
            recorder.stop()
        for svc in (algo, toi, orb, orbq, tight):
            if svc:
                svc.stop_thread()
        if paper:
            paper.stop()
        tracker.stop()

    app = FastAPI(title="Trading Hub", lifespan=lifespan)
    # The UI is served from this server (GET /) and Vite proxies /api and /ws in development, so every call is
    # same-origin: no CORS, and the SameSite=Lax session cookie is always sent (ADR 0008).
    app.add_middleware(AuthMiddleware, auth=auth)
    auth_api.register(app, auth)

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def ui():
        page = os.path.join(ui_dir, "index.html") if ui_dir else None
        if page and os.path.isfile(page):
            return FileResponse(page, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(UI_MISSING, status_code=503)

    @app.get("/api/expiries")
    def expiries(symbol: str = "NIFTY"):
        symbol = symbol.upper()
        if symbol not in SCRIP:
            raise HTTPException(400, f"symbol must be one of {list(SCRIP)}")
        try:
            return {"symbol": symbol, "expiries": get_expiries(symbol)}
        except DhanError as e:
            raise HTTPException(502, str(e))

    last_trades = LastTrades(tracker.client)  # legs with no trade today: their real last traded price

    @app.get("/api/option-chain")
    def option_chain(symbol: str = "NIFTY", expiry: str = ""):
        """Whole option chain for the live pages, from the shared cache (one Dhan call per key per 10 s at most)."""
        symbol = symbol.upper()
        if symbol not in SCRIP:
            raise HTTPException(400, f"symbol must be one of {list(SCRIP)}")
        if expiry and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expiry):
            raise HTTPException(400, "expiry must look like 2026-10-27")
        try:
            if not expiry:
                expiry = get_expiries(symbol)[0]
            entry, cached = tracker.chains.get(symbol, expiry)
        except TokenExpired as e:
            raise HTTPException(401, f"{e} Send a new one with POST /api/token.")
        except DhanError as e:
            raise HTTPException(502, f"Dhan option chain failed: {e}")
        rows = last_trades.rows(symbol, expiry, entry, strike_rows(entry.chain))  # LTP = the last trade, never a close
        return chain_response(symbol, expiry, entry, cached, lot_size(symbol, expiry), tracker.clock(),
                              tracker.market_open(), tracker.client.token_expired, rows=rows)

    def trending_oi_body(symbol, expiry, interval):
        """Body of GET /api/trending-oi (also used by the dashboard). Raises DhanError (expiries / first fetch),
        ValueError (too many expiries tracked) or another Exception (database unreachable)."""
        if not expiry:
            expiry = get_expiries(symbol)[0]
        key = tracker.register(symbol, expiry)
        v = tracker.view(key)
        snaps = v["snaps"]
        chosen, live = select_for_interval(snaps, interval)
        rows = build_rows(chosen)
        if live and rows and tracker.market_open():  # no LIVE tag once the market has closed
            rows[-1]["live"] = True
        for r in rows:
            r.setdefault("live", False)
            r["date"] = f"{r['ts'][8:10]}-{r['ts'][5:7]}-{r['ts'][0:4]}"
            r["time"] = r["ts"][11:16] + ":00"
        rows.reverse()  # newest first, like OI Pulse
        for i, r in enumerate(rows, 1):
            r["no"] = i

        if tracker.client.token_expired:
            message = "Dhan token expired. POST a new one to /api/token."
        elif not snaps and not tracker.market_open() and not tracker.force:
            message = "Market is closed and nothing was recorded today."
        elif not snaps:
            message = "Waiting for the first snapshot (within a minute)."
        else:
            message = ""
        return {
            "meta": {
                "symbol": symbol, "expiry": expiry, "interval": interval,
                "strikes": [int(k) for k in v["strikes"]], "strikeCount": len(v["strikes"]),
                "spot": snaps[-1]["spot"] if snaps else None,
                "asOf": snaps[-1]["ts"] if snaps else None,
                "marketOpen": tracker.market_open(),
                "tokenExpired": tracker.client.token_expired,
                "lastError": v["last_error"], "message": message,
            },
            "rows": rows,
        }

    @app.get("/api/trending-oi")
    def trending_oi(symbol: str = "NIFTY", expiry: str = "", interval: int = 5):
        symbol = symbol.upper()
        if symbol not in SCRIP:
            raise HTTPException(400, f"symbol must be one of {list(SCRIP)}")
        if interval not in ALLOWED_INTERVALS:
            raise HTTPException(400, f"interval must be one of {list(ALLOWED_INTERVALS)}")
        try:
            return trending_oi_body(symbol, expiry, interval)
        except DhanError as e:
            raise HTTPException(502, str(e))
        except ValueError as e:
            raise HTTPException(409, str(e))
        except Exception as e:  # database unreachable while loading today's rows
            logging.getLogger("main").exception("could not load today's rows")
            raise HTTPException(503, f"Database unavailable: {e}")

    @app.get("/api/quotes")
    def quotes(symbols: str = ""):
        """Live last prices for NSE stocks (index components): ?symbols=HDFCBANK,ICICIBANK,..."""
        syms = list(dict.fromkeys(x.strip().upper() for x in symbols.split(",") if x.strip()))
        if not syms or len(syms) > MAX_SYMBOLS:
            raise HTTPException(400, f"send 1 to {MAX_SYMBOLS} symbols, comma separated")
        try:
            ids, unknown = sec_ids.resolve(syms)
        except Exception as e:
            raise HTTPException(502, f"could not load Dhan instrument list: {e}")
        try:
            q = quotes_for_ids(ids.values())
        except TokenExpired as e:
            raise HTTPException(401, str(e))
        except DhanError as e:
            raise HTTPException(502, str(e))
        return {"asOf": datetime.now().isoformat(timespec="seconds"), "ids": ids, "unknown": unknown, "quotes": q}

    @app.get("/api/history")
    def history(symbol: str = ""):
        """Daily candles for one stock (for the previous close). The browser never sees the Dhan token."""
        sym = symbol.strip().upper()
        if not sym:
            raise HTTPException(400, "symbol is required")
        try:
            ids, _unknown = sec_ids.resolve([sym])
        except Exception as e:
            raise HTTPException(502, f"could not load Dhan instrument list: {e}")
        if sym not in ids:
            raise HTTPException(404, f"no Dhan security ID for {sym}")
        try:
            hit = history_for(sym, ids[sym])
        except TokenExpired as e:
            raise HTTPException(401, str(e))
        except DhanError as e:
            raise HTTPException(502, str(e))
        return {"symbol": sym, "id": ids[sym], **hit}

    @app.get("/api/status")
    def status():
        return {
            "marketOpen": tracker.market_open(), "force": tracker.force,
            "tokenExpired": tracker.client.token_expired,
            "hasCredentials": bool(tracker.client.client_id and tracker.client.token),
            "storage": tracker.store.kind, "chainFetches": tracker.chains.fetches,
            "paper": {"storage": paper.store.kind, "feedConnected": paper.feed.status["connected"]} if paper else None,
        }

    @app.post("/api/token")
    def set_token(body: TokenBody):
        if len(body.accessToken.strip()) < 20:
            raise HTTPException(400, "that does not look like a Dhan access token")
        tracker.client.set_token(body.accessToken)
        if paper:
            paper.feed.set_token(body.accessToken)
        return {"ok": True}

    dashboard_api.register(app, dashboard_api.DashboardDeps(
        tracker=tracker, get_expiries=get_expiries, lot_size=lot_size, trending_oi_body=trending_oi_body,
        resolve_ids=sec_ids.resolve, quotes_for_ids=quotes_for_ids, cached_history=cached_history, history_for=history_for,
        near_future=lambda symbol: instruments.near_future(symbol) if instruments else None))
    sr_api.register(app, tracker, get_expiries)
    dashboard_levels_api.register(app, tracker.store, tracker.clock)
    if paper:
        strategies = Strategies(paper.store, paper.clock, books=paper)
        paper_api.register(app, paper, strategies)
        live = lambda st: strategy_live(paper, algo, st, options, toi, orb, orbq, tight)  # noqa: E731
        strategies_api.register(app, strategies, live=live)
        growth_plans_api.register(app, Plans(paper.store, strategies, paper.clock), live=live)
        builder_api.register(app, Drafts(paper.store, paper.clock), paper, strategies,
                             margin_multi=getattr(tracker.client, "margin_multi", None))
        strategies.options = options
        options_api.register(app, options, strategies)
        if telegram:
            def alert(name, account, svc, mode):  # an algo the bot reports (ADR 0018); not running = off
                return {"name": name, "account": account, "service": svc, "mode": (mode or "off") if svc else "off"}
            algos = [alert("ORB Quick", orbq_cfg.ACCOUNT_NAME, orbq, orb_quick_mode),
                     alert("ORB Algo", orb_cfg.ACCOUNT_NAME, orb, orb_mode),
                     alert("Trending OI Algo", toi_cfg.ACCOUNT_NAME, toi, toi_mode),
                     alert("Trending OI – Tight Exits", tight_cfg.ACCOUNT_NAME, tight, toi_tight_mode),
                     alert("OI Breakout Algo", algo_config.ACCOUNT_NAME, algo, algo_mode)]
            bot = (telegram(paper, strategies) if callable(telegram)
                   else telegram_bot_for(telegram, paper, strategies, auth, algos))
            if bot:
                bots.append(bot)
                app.state.telegram = bot
        app.state.options = options
    if algo:
        algo_api.register(app, algo)
        app.state.algo = algo
    if toi:
        import toi_algo_api
        toi_algo_api.register(app, toi)
        app.state.toi_algo = toi
    if recap_svc is not None:
        import recap_api
        recap_api.register(app, recap_svc)
    if tight:
        import toi_tight_api
        toi_tight_api.register(app, tight)
        app.state.toi_tight = tight
    if algo or toi or orb or orbq or tight:  # the Algos hub: one API shape over every algo (algos_api.py, adapters in algo_adapters.py)
        import algo_adapters
        import algos_api
        from algo_settings import MemorySettings, PgSettings
        pg = getattr(paper.store, "pg", None)
        adapters = {}
        if algo:  # its saved settings are applied to algo_config here, before the algo's thread starts
            adapters["oi-breakout"] = algo_adapters.OiBreakoutAdapter(algo, PgSettings(pg) if pg is not None else MemorySettings())
        if toi:
            adapters["trending-oi"] = algo_adapters.ToiAdapter(toi)
        if tight:
            from toi_tight_adapter import ToiTightAdapter
            adapters[tight_cfg.SLUG] = ToiTightAdapter(tight)
        if orb:
            adapters["orb"] = algo_adapters.OrbAdapter(orb)
            app.state.orb_algo = orb
        if orbq:
            adapters["orb-quick"] = algo_adapters.OrbQuickAdapter(orbq)
            app.state.orb_quick = orbq
        algos_api.register(app, adapters)
    if scalper:
        scalper_api.register(app, scalper, strategies)
        app.state.scalper = scalper
    return app


def recap_db(env=os.environ):
    """Trade Recap's own 2-connection pool (pnl_recorder.RecapDb) on DATABASE_URL, or None (no recorder) when unset."""
    dsn = env.get("DATABASE_URL", "").strip()
    if not dsn:
        return None
    from pnl_recorder import RecapDb
    return RecapDb(dsn)


def telegram_config(env=os.environ):
    """{"token", "chat_id", "user"} from TELEGRAM_BOT_TOKEN / TELEGRAM_ALLOWED_CHAT_ID / TELEGRAM_USER, or None (no bot)."""
    token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
    if not token:
        return None
    if not chat.lstrip("-").isdigit():
        logging.getLogger("main").warning("TELEGRAM_BOT_TOKEN is set but TELEGRAM_ALLOWED_CHAT_ID is missing or not a "
                                          "number: the Telegram bot is off")
        return None
    return {"token": token, "chat_id": int(chat), "user": env.get("TELEGRAM_USER", "naveen").strip() or "naveen"}


def telegram_bot_for(cfg, paper, strategies, auth, algos=()):
    """The PAPER-only Telegram bot (telegram_bot.py) trading into cfg["user"]'s "Telegram" strategy, or None."""
    found = auth.store.user_by_name(Auth.norm(cfg["user"]))
    if not found:
        logging.getLogger("main").error("TELEGRAM_USER %r is not a Trading Hub user: the Telegram bot is off", cfg["user"])
        return None
    from telegram_bot import TelegramBot  # only imported when the bot is configured
    from telegram_desk import Desk
    user = found[0]
    return TelegramBot(cfg["token"], cfg["chat_id"], lambda send: Desk(paper, strategies, user, send, algos=algos))


ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env.local")
NO_DB = ("DATABASE_URL is not set. The backend stores everything in Postgres and has no file fallback.\n"
         "Add this line to backend/.env.local and start again:\n"
         "    DATABASE_URL=postgresql://USER:PASSWORD@localhost:5432/algo_trading")


def open_stores(env_file=ENV_FILE):
    """(PgStore, PaperPgStore) from DATABASE_URL (read from backend/.env.local). Exits with a clear message when it is
    missing or the database can't be reached: never a fallback."""
    load_env_file(env_file)
    dsn = os.getenv("DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit(NO_DB)
    try:
        store = PgStore(dsn)
    except Exception as e:
        raise SystemExit(f"Cannot connect to Postgres with DATABASE_URL from backend/.env.local: {e}\n"
                         "Check that the PostgreSQL service is running and the user, password and database name "
                         "in DATABASE_URL are right.")
    logging.getLogger("main").info("Storing everything in Postgres")
    return store, PaperPgStore(store)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--strikes", type=int, default=7, help="strikes each side of ATM (7 -> 15 strikes)")
    ap.add_argument("--track", default="NIFTY,BANKNIFTY", help="symbols tracked from start (nearest expiry)")
    ap.add_argument("--data-dir", default="data", help="cache folder (Dhan instrument lists); data lives in Postgres")
    ap.add_argument("--force", action="store_true", help="poll even when the market is closed (testing)")
    a = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    import uvicorn

    store, paper_store = open_stores()
    if bootstrap(store, algo_config.CAPITAL, datetime.now(IST), log=logging.getLogger("main").info):
        logging.getLogger("main").warning("User naveen has no password yet. In backend/: "
                                          "python scripts/create_user.py --username naveen")
    client = DhanClient()
    tracker = Tracker(client, store=store, each_side=a.strikes, force=a.force)
    track = [s.strip().upper() for s in a.track.split(",") if s.strip()]
    paper = paper_api.PaperService(
        paper_store, DhanFeed(client.client_id, client.token, token_ok=lambda: not client.token_expired),
        OptionInstruments(os.path.join(a.data_dir, "option_instruments.json")), levels=TrackerLevels(tracker))
    logging.getLogger("main").info("OI breakout algo: ALGO_MODE=%s (paper orders only, never real orders)", algo_config.MODE)
    if toi_cfg.MODE != "off":
        ensure_toi_strategy(store, toi_cfg.STRATEGY_NAME, toi_cfg.CAPITAL, datetime.now(IST), log=logging.getLogger("main").info)
    logging.getLogger("main").info("Trending OI Algo: TOI_ALGO_MODE=%s (paper orders only, never real orders)", toi_cfg.MODE)
    if tight_cfg.MODE != "off":
        ensure_algo_strategy(store, tight_cfg.STRATEGY_NAME, tight_cfg.CAPITAL, datetime.now(IST), log=logging.getLogger("main").info)
    logging.getLogger("main").info("Trending OI Algo – Tight Exits: TOI_TIGHT_MODE=%s (paper orders only, never real orders)",
                                   tight_cfg.MODE)
    if orb_cfg.MODE != "off":
        ensure_algo_strategy(store, orb_cfg.STRATEGY_NAME, orb_cfg.CAPITAL, datetime.now(IST), log=logging.getLogger("main").info)
    logging.getLogger("main").info("ORB Algo: ORB_ALGO_MODE=%s (paper orders only, never real orders)", orb_cfg.MODE)
    if orbq_cfg.MODE != "off":
        ensure_algo_strategy(store, orbq_cfg.STRATEGY_NAME, orbq_cfg.CAPITAL, datetime.now(IST), log=logging.getLogger("main").info)
    logging.getLogger("main").info("ORB Quick: ORB_QUICK_MODE=%s (paper orders only, never real orders)", orbq_cfg.MODE)
    auth = Auth(AuthPgStore(store))
    logging.getLogger("main").info("Open http://%s:%s and log in (users: scripts/create_user.py)", a.host, a.port)
    uvicorn.run(create_app(tracker, track, paper=paper, algo_mode=algo_config.MODE, scalper=True, auth=auth,
                           ui_dir=UI_DIR, toi_mode=toi_cfg.MODE, orb_mode=orb_cfg.MODE, telegram=telegram_config(),
                           orb_quick_mode=orbq_cfg.MODE, toi_tight_mode=tight_cfg.MODE, recap_db=recap_db()),
                host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
