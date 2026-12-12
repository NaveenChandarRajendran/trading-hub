"""
orb_quick_service.py - runs ORB Quick (orb_quick_logic.py, docs/strategies/orb-quick.md) all day on NIFTY. PAPER ONLY.

Built from the ORB Algo's pieces (orb_service.py), which it does not change:
- orders go to the paper engine of its own "ORB Quick" account (algo_service.AlgoBroker), never to Dhan. This module
  imports no Dhan order code (test_orb_quick.py checks that). The account squares off at squareOff (15:25, ADR 0013).
- NIFTY index ticks -> 1-minute candles (candles.CandleBuilder), each evaluated once, ~2 s after it closes.
- At the start of the day, after a restart or a late start, today's candles come from Dhan's intraday history and run
  through the rules in catch-up mode: a signal from a candle that closed while the algo was not running is "missed".
- Liquidity (orb_service.why_not), option expiry (the next weekly on an expiry day), the feed watchdog, the kill switch.

Exits are on the option PREMIUM: every tick of the open option (Full packet, depth) is checked against its target and
stop (orb_quick_logic.on_tick) and the exit is a market sell of all lots right then (at the bid). The best premium
reached is kept in the state (saved on the next timer second).

Records (orb_store.PgOrbStore on the orb_quick_* tables): every decision, the state after every change (a restart
resumes an open trade and never evaluates a candle twice), the 15:35 summary per trade type. Settings: DEFAULTS +
overrides (th_algo_settings, slug "orb-quick"), each change logged old -> new.
"""
import logging
import threading
from datetime import datetime, time as dtime, timedelta

import orb_quick_config as cfg
import orb_quick_logic as L
from algo_logic import round_trip_charges
from algo_service import AlgoBroker
from candles import CandleBuilder, in_session
from dhan_feed import to_book
from holidays import NSE_HOLIDAYS
from orb_service import OrbData, why_not  # noqa: F401  (OrbData: what main.py passes in)
from store import IST
from toi_algo_data import option_expiry

log = logging.getLogger("orb_quick")

NIFTY_ID = 13
FNO, IDX = "NSE_FNO", "IDX_I"
CLOSE_DELAY = 2  # seconds after a minute ends before its candle is evaluated (late ticks)
FEED_OWNER = "orb_quick"


class OrbQuickService:
    def __init__(self, store, quick_store, paper, instruments, data: OrbData, clock, mode=cfg.MODE, holidays=NSE_HOLIDAYS):
        self.store, self.orb, self.paper, self.instruments, self.data, self.clock = store, quick_store, paper, instruments, data, clock
        self.mode, self.holidays = mode, holidays
        self.lock = threading.RLock()
        self.broker = (AlgoBroker(store, instruments, clock, holidays, variant="ORBQ", account_name=cfg.ACCOUNT_NAME,
                                  capital=cfg.CAPITAL, square_off=cfg.hhmm(self.settings()["squareOff"]))
                       if mode == "paper" else None)
        self.state, self.day = None, None
        self.minutes = {}  # epoch start -> today's 1-minute NIFTY candle
        self.candles = CandleBuilder()
        self.spot = self.last_tick = None
        self.expiry = None
        self.watch_ids = {}  # option security id -> (strike, "CE" | "PE") kept subscribed
        self.quotes = {}  # option security id -> last LTP (also without a paper broker: signals mode)
        self.stale = False
        self._dirty = False  # the best premium moved: save on the next timer second
        self._next_heartbeat = None
        self._summary_day = None
        self._err_seen = {}
        self._stop = threading.Event()
        self._thread = None
        if paper is not None:
            paper.listeners.append(self.on_packet)

    # ------------------------------------------------------------ settings
    def settings(self):
        return cfg.merged(self.orb.settings_store.overrides(cfg.SLUG))

    def set_settings(self, changes, who="", now=None):
        """Saves overrides (validated by the caller, algo_adapters.OrbQuickAdapter); logs each change old -> new."""
        now = now or self.clock()
        with self.lock:
            cur = self.settings()
            bad = [k for k in changes if k not in cfg.DEFAULTS]
            if bad:
                raise ValueError(f"unknown setting(s): {', '.join(bad)}")
            diff = {k: (cur[k], v) for k, v in changes.items() if cur[k] != v}
            if not diff:
                return cur
            saved = {**self.orb.settings_store.overrides(cfg.SLUG), **changes}
            self.orb.settings_store.save(cfg.SLUG, saved, diff, who, now)
            for k, (old, new) in diff.items():
                self._record("settings", f"Setting {k}: {old} -> {new}" + (f" (by {who})" if who else "")
                             + "; an open trade keeps its target, stop and lots", now=now, key=k, old=old, new=new)
            if "squareOff" in diff and self.broker:
                self.broker.square_off = cfg.hhmm(changes["squareOff"])
                if self.broker.engine:
                    self.broker.engine.square_off_at = self.broker.square_off
            return self.settings()

    # ------------------------------------------------------------ lifecycle
    def start(self):
        if self.mode == "off":
            log.info("ORB Quick is off (ORB_QUICK_MODE=off)")
            return
        self._thread = threading.Thread(target=self._run, name="orb-quick", daemon=True)
        self._thread.start()

    def stop_thread(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(1.0):
            try:
                self.tick(self.clock())
            except Exception as e:  # never let the loop die
                self._error("timer", e)

    def trading_day(self, now):
        return now.weekday() < 5 and now.date().isoformat() not in self.holidays

    # ------------------------------------------------------------ records
    def _record(self, typ, message, setup="", side=None, now=None, **details):
        now = now or self.clock()
        ev = {"day": now.date().isoformat(), "ts": now, "type": typ, "setup": setup, "side": side, "message": message,
              "details": details}
        try:
            self.orb.add_event(ev)
        except Exception as e:
            log.warning("orb_quick event not stored: %s (%s)", e, message)
        log.info("%s %s %s", typ.upper(), setup, message)

    def _error(self, where, exc):
        now = self.clock()
        key = (where, str(exc))
        last = self._err_seen.get(key)
        if last is None or (now - last).total_seconds() >= 60:
            self._err_seen[key] = now
            log.exception("orb_quick %s failed", where)
            self._record("error", f"{where}: {exc}", now=now)

    def _save(self, now=None):
        self._dirty = False
        try:
            self.orb.save_state(self.state["day"], self.state, now or self.clock())
        except Exception as e:
            log.warning("orb_quick state not stored: %s", e)

    def _emit(self, outs, now):
        """Events to the log; actions to the paper broker (the answers go back to the rules)."""
        for o in outs:
            if o["type"] == "event":
                self._record(o["kind"], o["message"], setup=o["data"].get("setup", ""), side=o["data"].get("side"), now=now)
            else:
                self._emit(self._act(o, now), now)
        self._save(now)

    # ------------------------------------------------------------ day start, catch-up, restart
    def _ensure_day(self, now):
        day = now.date().isoformat()
        if self.day == day:
            return
        self.day = day
        saved = self.orb.state(day)
        self.state = saved or L.new_state(day, self.settings())
        self.minutes = {}
        try:
            self.expiry = option_expiry(self.data.expiries(), now.date())
        except Exception as e:
            self._error("expiries", e)
        try:
            for c in self.data.intraday():
                if datetime.fromtimestamp(c["time"], IST).date() == now.date():
                    self.minutes[c["time"]] = dict(c)
        except Exception as e:
            self._error("index history", e)
        if saved:
            self._reconcile(now)
            o = self.state["open"]
            self._record("info", f"Restarted: resumed today's state ({self.state['trades']} trade"
                                 f"{'s' if self.state['trades'] != 1 else ''}"
                                 + (f", open: {o['name'].lower()} {o['side']} {L.fmt(o.get('strike'))}, target {L.fmt(o.get('target'))}, "
                                    f"stop {L.fmt(o.get('stop'))} (checked again from the next tick)" if o else "") + ")", now=now)
        before = self.state.get("lastMinute", 0)
        n = self._process(now, live=False)
        if n:
            self._record("info", f"Caught up {n} candle{'s' if n != 1 else ''} from Dhan's history up to "
                                 f"{datetime.fromtimestamp(self.state['lastMinute'] + 60, IST):%H:%M}: OR and state "
                                 + ("continued" if before else "built") + "; signals from them are not traded", now=now)
        self._subscribe()
        self._save(now)

    def _reconcile(self, now):
        """After a restart: the open trade as the paper account holds it (a square-off may have sold while down)."""
        o = self.state["open"]
        if not o:
            return
        o.pop("exiting", None)
        if o.get("pending"):  # the entry's answer never came back: undone
            self._emit(L.on_entry_failed(self.state, "the backend stopped while the order was placed"), now)
            return
        if o.get("securityId"):
            self.watch_ids[o["securityId"]] = (o.get("strike"), o["side"])
        if self.broker and o.get("securityId") and self.broker.open_qty(o["securityId"]) == 0:
            price = self.broker.last_sell_price(o["securityId"])
            self._emit(self._closed(o, price, self.spot, now, "closed in the paper account",
                                    "the paper account no longer holds it (sold while the algo was down)"), now)

    # ------------------------------------------------------------ feed
    def on_packet(self, pkt, now):
        if pkt.get("kind") not in ("full", "ticker", "quote") or self.mode == "off":
            return
        with self.lock:
            try:
                seg, sid, ltp = pkt["segment"], pkt["security_id"], pkt["ltp"]
                if seg == IDX and sid == NIFTY_ID:
                    self.spot, self.last_tick = ltp, now
                    c = self.candles.on_tick(("I", sid), ltp, now)
                    if c:
                        self.minutes[c["time"]] = c
                elif seg == FNO and pkt["kind"] == "full" and sid in self.watch_ids:
                    self.quotes[sid] = ltp
                    if self.broker:
                        self.broker.on_book(sid, to_book(pkt), now)
                    self._premium(sid, ltp, now)
            except Exception as e:
                self._error("packet", e)

    def _premium(self, sid, ltp, now):
        """Target / stop of the open trade on its option's tick."""
        st = self.state
        o = (st or {}).get("open")
        if not o or o.get("securityId") != sid or st["day"] != now.date().isoformat():
            return
        best = o.get("best")
        outs = L.on_tick(st, ltp, now)
        if outs:
            self._emit(outs, now)
        elif o.get("best") != best:
            self._dirty = True

    def _subscribe(self):
        keys = {(IDX, NIFTY_ID)} | {(FNO, sid) for sid in self.watch_ids}
        if self.paper is not None:
            self.paper.set_feed_keys(FEED_OWNER, keys)

    def _watch_strikes(self):
        """The entry strikes of both sides around spot (so an entry has a book), and the open option."""
        if self.spot is None or not self.expiry:
            return
        off = self.settings()["strikeOffset"]
        rows = self.instruments.chain(cfg.SYMBOL, self.expiry)
        by = {(r["strike"], t): (r[t.lower()] or {}).get("securityId") for r in rows for t in ("CE", "PE")}
        ids = {}
        for side in ("CE", "PE"):
            for o in {max(0, off - 1), off, off + 1}:  # the spot can move a strike before the signal
                _atm, k = L.strike_for([r["strike"] for r in rows], self.spot, side, o)
                if k is not None and by.get((k, side)):
                    ids[by[(k, side)]] = (k, side)
        o = self.state["open"]
        if o and o.get("securityId"):
            ids[o["securityId"]] = (o.get("strike"), o["side"])
        if ids != self.watch_ids:
            self.watch_ids = ids
            self._subscribe()

    # ------------------------------------------------------------ the timer
    def tick(self, now):
        if self.mode == "off" or not self.trading_day(now):
            return
        with self.lock:
            self._ensure_day(now)
            s = self.settings()
            self._feed_watch(now)
            self._watch_strikes()  # before the candles: an entry needs its option's book subscribed
            self._process(now, live=True)
            if self.broker:
                self.broker.on_time(now)  # the engine's own square-off at squareOff (ADR 0013)
            if now.time() >= cfg.hhmm(s["squareOff"]):
                self._emit(L.square_off(self.state, self.spot, now, s), now)
            self._heartbeat(now)
            if now.time() >= cfg.SUMMARY_AT and self._summary_day != self.day:
                self._summary_day = self.day
                self.write_summary(now)
            if self._dirty:
                self._save(now)

    def _process(self, now, live):
        """Every closed, not yet evaluated 1-minute candle of today, in order. Returns how many."""
        s = self.settings()
        sq = cfg.hhmm(s["squareOff"])
        n = 0
        for t in sorted(self.minutes):
            start = datetime.fromtimestamp(t, IST)
            if t <= self.state.get("lastMinute", 0) or (start + timedelta(minutes=1)).time() >= sq:
                continue  # the candle closing at squareOff is not evaluated: everything is sold then
            if now < start + timedelta(seconds=60 + CLOSE_DELAY):
                break
            ctx = {"live": live, "stale": self.stale, "capital": cfg.CAPITAL,
                   "dayPnl": self.broker.day_pnl() if self.broker else 0.0}
            self._emit(L.on_minute(self.state, self.minutes[t], s, ctx), now)
            n += 1
        return n

    def _feed_watch(self, now):
        stale = (in_session(now) and now.time() >= dtime(9, 16)
                 and (self.last_tick is None or (now - self.last_tick).total_seconds() > cfg.STALE_NO_ENTRY_SEC))
        if stale != self.stale:
            self.stale = stale
            self._record("feed", f"Live feed stale: no NIFTY tick for over {cfg.STALE_NO_ENTRY_SEC} s, no new entries"
                         if stale else "Live feed back", now=now)

    def _heartbeat(self, now):
        if not in_session(now):
            return
        if self._next_heartbeat is None or now >= self._next_heartbeat:
            self._next_heartbeat = now + timedelta(minutes=cfg.HEARTBEAT_MIN)
            slots = ", ".join(f"{sl['name'].lower()} {sl['status']}" for sl in self.state["slots"].values())
            o = self.open_view()
            trade = (f"; open {o['name'].lower()} {o['side']} {L.fmt(o.get('strike'))}: premium {L.fmt(o['ltp'])} "
                     f"(entry {L.fmt(o.get('entryPrice'))}, best {L.fmt(o.get('best'))}), P&L {L.fmt(o['pnl'])}") if o else ""
            self._record("heartbeat", f"Heartbeat: NIFTY {L.fmt(self.spot)}, {self.state['trades']} trade"
                                      f"{'s' if self.state['trades'] != 1 else ''}; {slots}{trade}"
                                      + (", feed stale" if self.stale else ""), now=now)

    # ------------------------------------------------------------ actions -> paper orders
    def _security(self, strike, side):
        for r in self.instruments.chain(cfg.SYMBOL, self.expiry):
            if r["strike"] == float(strike):
                return (r[side.lower()] or {}).get("securityId")
        return None

    def _lot(self, sid):
        return (self.instruments.get(sid) or {}).get("lotSize") or 65

    def _ltp(self, sid):
        if self.broker and sid:
            v = self.broker.ltp(sid)
            if v is not None:
                return v
        return self.quotes.get(sid)

    def _act(self, a, now):
        if a["do"] == "enter":
            return self._enter(a, now)
        o = self.state["open"]
        if not o:
            return []
        sid = o.get("securityId")
        if self.mode != "paper" or not sid:
            price = self._ltp(sid)
        elif self.broker.open_qty(sid) < o["qty"]:  # the engine's square-off already sold it
            price = self.broker.last_sell_price(sid)
        else:
            try:
                price = self.broker.sell(sid, o["lots"], now, f"ORB Quick {o['name'].lower()} exit: {a['reason']}")
            except Exception as e:
                return L.on_exit_failed(self.state, str(e))
            if price is None:
                return L.on_exit_failed(self.state, "no buyers in the book")
        return self._closed(o, price, self.spot if a["reason"] in ("target", "stop") else (a.get("spot") or self.spot),
                            now, a["reason"], a.get("why", ""))

    def _enter(self, a, now):
        side, offset = a["side"], a["offset"]
        if not self.expiry:
            return L.on_entry_failed(self.state, "no option expiry")
        try:
            ch = self.data.chain(self.expiry)
        except Exception as e:
            return L.on_entry_failed(self.state, f"option chain unavailable ({e})")
        atm, strike = L.strike_for(list(ch["oc"]), a["spot"], side, offset)
        label = f"{offset} ITM" if offset else "ATM"
        if strike is None:
            return L.on_entry_failed(self.state, f"no {label} {side} strike next to ATM {L.fmt(atm)}")
        why = why_not(ch["oc"], side)(strike)
        if why:
            return L.on_entry_failed(self.state, f"{label} {L.fmt(strike)} {side} not liquid: {why} (no other strike is tried)")
        sid = self._security(strike, side)
        if sid is None:
            return L.on_entry_failed(self.state, f"{L.fmt(strike)} {side} not in Dhan's instrument list")
        self.watch_ids[sid] = (strike, side)
        self._subscribe()
        option = f"NIFTY {L.fmt(strike)} {side} ({self.expiry})"
        qty = a["lots"] * self._lot(sid)
        note = f"ATM {L.fmt(atm)}, {label}"
        if self.mode != "paper":
            leg = (ch["oc"].get(float(strike)) or {}).get(side.lower()) or {}
            return L.on_filled(self.state, strike, sid, float(leg.get("last_price") or 0), qty, option, note + "; signals only")
        o = self.state["open"]
        order = self.broker.buy(sid, a["lots"], now, f"ORB Quick {o['name'].lower()}")
        if order["status"] != "FILLED":
            return L.on_entry_failed(self.state, f"paper order {order['status']}: {order.get('reason') or ''}".strip())
        return L.on_filled(self.state, strike, sid, order["avg_price"], order["qty"], option, note)

    def _closed(self, o, price, spot, now, reason, why):
        qty = o.get("qty") or o["lots"] * self._lot(o.get("securityId"))
        pnl = round((price - o["entryPrice"]) * qty, 2) if price is not None and o.get("entryPrice") is not None else None
        charges = round_trip_charges(o["entryPrice"], price, qty) if pnl is not None else None
        return L.on_exited(self.state, spot, price, pnl, charges, now, reason, why, self.settings())

    # ------------------------------------------------------------ kill switch, summary, status
    def stop(self, exit_all=False, who=""):
        now = self.clock()
        with self.lock:
            self._ensure_day(now)
            self.state["halted"] = True
            self._record("info", ("Kill switch: stop + exit all" if exit_all else "Kill switch: no new entries")
                         + (f" (by {who})" if who else ""), now=now)
            o = self.state["open"]
            if exit_all and o and not o.get("exiting") and not o.get("pending"):
                o["exiting"] = True
                self._emit([L.action("exit", reason="kill switch", why="kill switch: stop + exit all", spot=self.spot)], now)
            self._save(now)

    def resume(self, who=""):
        now = self.clock()
        with self.lock:
            self._ensure_day(now)
            self.state["halted"] = False
            self._record("info", "Kill switch off: new entries allowed" + (f" (by {who})" if who else ""), now=now)
            self._save(now)

    def write_summary(self, now=None):
        """One row per trade type: trades, wins / losses (net of charges), premium and spot points, P&L."""
        now = now or self.clock()
        rows = []
        for k in cfg.TRADES:
            ts = [t for t in self.state.get("closed", []) if t["trade"] == k]
            net = [(t.get("pnl") or 0) - (t.get("charges") or 0) for t in ts]
            gross, charges = round(sum(t.get("pnl") or 0 for t in ts), 2), round(sum(t.get("charges") or 0 for t in ts), 2)
            rows.append({"day": self.day, "setup": k, "trades": len(ts), "wins": sum(1 for x in net if x > 0),
                         "losses": sum(1 for x in net if x < 0),
                         "premium_points": round(sum(t.get("premiumPts") or 0 for t in ts), 2),
                         "points": round(sum(t.get("points") or 0 for t in ts), 2),
                         "gross_pnl": gross, "charges": charges, "net_pnl": round(gross - charges, 2), "updated_at": now})
        self.orb.save_summary(rows)
        total = {k: round(sum(r[k] for r in rows), 2) for k in ("trades", "wins", "losses", "gross_pnl", "charges", "net_pnl")}
        self._record("info", f"Daily summary: {int(total['trades'])} trade{'s' if total['trades'] != 1 else ''}, "
                             f"{int(total['wins'])} won, {int(total['losses'])} lost; gross {L.fmt(total['gross_pnl'])}, "
                             f"charges {L.fmt(total['charges'])}, net {L.fmt(total['net_pnl'])}", now=now)
        return rows

    def open_view(self):
        """The open trade with the live premium and P&L, or None."""
        o = (self.state or {}).get("open")
        if not o:
            return None
        ltp = self._ltp(o.get("securityId"))
        qty = o.get("qty") or o["lots"] * self._lot(o.get("securityId"))
        pnl = round((ltp - o["entryPrice"]) * qty, 2) if ltp is not None and o.get("entryPrice") is not None else None
        return {**o, "ltp": ltp, "pnl": pnl, "pointsNow": L.spot_points(o, self.spot)}

    def status(self):
        now = self.clock()
        with self.lock:
            st = self.state or {}
            o = self.open_view()
            return {"mode": self.mode, "asOf": now.isoformat(), "marketOpen": in_session(now) and self.trading_day(now),
                    "stale": self.stale, "halted": st.get("halted", False), "tokenExpired": bool(self.data.token_expired()),
                    "spot": self.spot, "expiry": self.expiry, "state": st, "open": [o] if o else [],
                    "funds": self.broker.funds() if self.broker and self.broker.engine else None, "settings": self.settings()}
