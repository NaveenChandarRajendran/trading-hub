"""
toi_tight_service.py - runs the Trending OI Algo – Tight Exits (rules: toi_tight_logic.py, docs/strategies/
trending-oi-algo-tight.md, ADR 0019). PAPER TRADING ONLY: orders go to the paper engine of its own account
"Trending OI Algo – Tight Exits" (algo_service.AlgoBroker), never to Dhan.

A subclass of the Trending OI Algo's service (toi_algo_service.ToiAlgoService), which it never modifies: the classic
algo keeps its code exactly. This class overrides only what differs:
  * its config (toi_tight_config: account, settings, slug) and its feed-owner key "toi_tight";
  * the rules: every call goes to toi_tight_logic (the classic entries + the tight exits);
  * the exit path: an exit at / after the engine's square-off goes through the engine's square-off, a flat account
    closes the trade from the engine's last sell, an exit / partial error is retried on the next tick (logged, one
    Telegram alert), a trade still open at 15:16 is reported, a restart fills in the P&L from the paper fills;
  * risk sizing at the entry, the day stop (exit all, this account only) and the week stop, kept in the state.
Its market data: the same paper feed (its own subscription key, same instruments: no extra Dhan subscription) and its
own ToiData (main.py), so it makes its own history calls at a start / restart.
"""
import logging
import threading
from datetime import datetime, time as dtime, timedelta

import toi_tight_config as T
import toi_tight_logic as TL
from algo_service import AlgoBroker
from candles import CandleBuilder, VolumeBuilder, epoch, in_session  # noqa: F401
from dhan_feed import to_book
from holidays import NSE_HOLIDAYS
from store import IST  # noqa: F401
from toi_algo_service import HEARTBEAT_MIN, SOURCE_SETUP, SUMMARY_AT, ToiAlgoService, ToiData  # noqa: F401
from toi_algo_data import today_only  # noqa: F401

log = logging.getLogger("toi_tight")

FNO, IDX, NIFTY_ID = "NSE_FNO", "IDX_I", 13


class ToiTightService(ToiAlgoService):
    def __init__(self, store, toi_store, paper, instruments, data: ToiData, clock, mode=T.MODE, holidays=NSE_HOLIDAYS):
        self.store, self.toi, self.paper, self.instruments, self.data, self.clock = store, toi_store, paper, instruments, data, clock
        self.mode, self.holidays = mode, holidays
        self.cfg, self.tight, self.feed_owner = T, True, T.FEED_OWNER
        self.lock = threading.RLock()
        self.broker = (AlgoBroker(store, instruments, clock, holidays, variant="TOIT", account_name=T.ACCOUNT_NAME,
                                  capital=T.CAPITAL) if mode == "paper" else None)
        self.state, self.day = None, None
        self.minutes, self.fut_minutes = {}, {}
        self.candles, self.volumes = CandleBuilder(), VolumeBuilder()
        self.spot = self.fut_ltp = self.last_tick = None
        self.fut = None
        self.expiry = None
        self.watch_ids = {}
        self.stale = False
        self._next_heartbeat = None
        self._summary_day = None
        self.name = T.STRATEGY_NAME
        self.alert_listeners = []  # fn(algo name, text): the Telegram bot's alerts (algo_alerts.py)
        self._exit_errors, self._exit_alerted, self._squareoff_alerted = {}, None, None
        self._err_seen = {}
        self._stop = threading.Event()
        self._thread = None
        if paper is not None:
            paper.listeners.append(self.on_packet)

    def settings(self):
        out = self.cfg.merged(self.toi.settings())
        if self.tight:
            out["exitProfile"] = self.cfg.EXIT_PROFILE  # config only: never a saved / editable setting
        return out

    def set_settings(self, changes, who="", now=None):
        """Saves overrides; logs every changed key old -> new with the time. Returns the merged settings."""
        now = now or self.clock()
        with self.lock:
            cur = self.settings()
            bad = [k for k in changes if k not in self.cfg.DEFAULTS]
            if bad:
                raise ValueError(f"unknown setting(s): {', '.join(bad)}")
            diff = {k: (cur[k], v) for k, v in changes.items() if cur[k] != v}
            if not diff:
                return cur
            saved = {**self.toi.settings(), **changes}
            self.toi.save_settings(saved, now, changes=diff, who=who)
            for k, (old, new) in diff.items():
                self._record("settings", f"Setting {k}: {old} -> {new}" + (f" (by {who})" if who else "")
                             + "; open trades keep their stop and lots", now=now, key=k, old=old, new=new)
            return self.settings()

    def start(self):
        if self.mode == "off":
            log.info("%s is off (mode off)", self.name)
            return
        self._thread = threading.Thread(target=self._run, name=self.feed_owner.replace("_", "-"), daemon=True)
        self._thread.start()

    def _reconcile(self, now):
        """After a restart: the open trade as the paper account holds it (a fill may have landed while it was down)."""
        o = self.state.get("open")
        if not o or not self.broker or not o.get("securityId"):
            return
        lot = (self.instruments.get(o["securityId"]) or {}).get("lotSize") or 65
        held = self.broker.open_qty(o["securityId"]) // lot
        for k in ("adding", "partialPending", "exiting"):
            o.pop(k, None)
        if held == 0:
            self._record("info", f"Restart: the {o['side']} position is already closed in the paper account", now=now)
            trip = self._trip(o["securityId"], o)
            self.state["closed"].append({**o, "exitAt": trip["exitAt"] if trip else now.strftime("%H:%M"),
                                         "exitPrice": trip["lastSell"] if trip else None,
                                         "pnl": trip["pnl"] if trip else None})
            self.state["open"] = None
        elif held != o["lots"]:
            self._record("info", f"Restart: {o['lots']} lots in the state, {held} in the paper account: using {held}", now=now)
            o["lots"] = held

    def _on_packet(self, pkt, now):
        seg, sid, ltp = pkt["segment"], pkt["security_id"], pkt["ltp"]
        if seg == IDX and sid == NIFTY_ID:
            self.spot, self.last_tick = ltp, now
            c = self.candles.on_tick(("I", sid), ltp, now)
            if c:
                self.minutes[c["time"]] = c
            if self.tight and self.state:
                self._limits(now, self.settings())
            if self.state and self.state.get("open"):
                o = self.state["open"]
                opt = self.broker.ltp(o["securityId"]) if self.broker and o.get("securityId") else None
                self._emit(TL.on_tick(self.state, ltp, now, self.settings(), opt), now)
        elif seg == FNO and self.fut and sid == self.fut["securityId"]:
            self.fut_ltp = ltp
            c = self.candles.on_tick(("F", sid), ltp, now)
            v = self.volumes.on_volume(("F", sid), pkt.get("volume"), now) if pkt["kind"] == "full" else None
            if c:
                row = self.fut_minutes.setdefault(c["time"], {})
                row.update(c)
                if v:
                    row["volume"] = v["volume"]
        elif seg == FNO and pkt["kind"] == "full" and self.broker and sid in self.watch_ids:
            self.broker.on_book(sid, to_book(pkt), now)

    def _subscribe(self):
        """The index, the VWAP future and the candidate options (and the open one)."""
        keys = {(IDX, NIFTY_ID)}
        if self.fut:
            keys.add((FNO, self.fut["securityId"]))
        keys |= {(FNO, sid) for sid in self.watch_ids}
        if self.paper is not None:
            self.paper.set_feed_keys(self.feed_owner, keys)

    def tick(self, now):
        if self.mode == "off" or not self.trading_day(now):
            return
        with self.lock:
            self._ensure_day(now)
            s = self.settings()
            if self.broker:
                self.broker.on_time(now)
            self._watch_strikes()
            self._feed_watch(now)
            if self.state.get("levels") is None and now.time() >= self.cfg.LEVELS_AT:
                self._lock_levels(now)
            end = self._last_closed_end(now)
            if end and epoch(end) > self.state.get("lastCandle", 0) and now - end >= timedelta(seconds=10):
                self.state["lastCandle"] = epoch(end)
                self._close_candle(end, now, s)
            if self.tight and in_session(now):
                self._limits(now, s)
                o = self.state.get("open")
                if o and self.spot is not None and now.time() < self.cfg.hhmm(s["squareOff"]):
                    opt = self.broker.ltp(o["securityId"]) if self.broker and o.get("securityId") else None
                    self._emit(TL.on_tick(self.state, self.spot, now, s, opt), now)
            if self.state.get("open") and self.spot is not None and now.time() >= self.cfg.hhmm(s["squareOff"]):
                o = self.state["open"]
                opt = self.broker.ltp(o["securityId"]) if self.broker and o.get("securityId") else None
                self._emit(TL.on_tick(self.state, self.spot, now, s, opt), now)
            self._squareoff_watch(now, s)
            self._heartbeat(now)
            if now.time() >= SUMMARY_AT and self._summary_day != self.day:
                self._summary_day = self.day
                self.write_summary(now)

    def _squareoff_watch(self, now, s):
        """A minute after the square-off the algo's account must be flat and its trade closed: if not, say so (once a
        day) instead of waiting silently."""
        due = (datetime.combine(now.date(), self.cfg.hhmm(s["squareOff"])) + timedelta(minutes=1)).time()
        if now.time() < due or self._squareoff_alerted == self.day:
            return
        o = self.state.get("open")
        held = (self.broker.open_qty(o["securityId"]) if self.broker and o and o.get("securityId") else 0)
        if o or held:
            self._squareoff_alerted = self.day
            msg = (f"Square-off: still open at {now:%H:%M} ({o['side'] if o else ''} {o['lots'] if o else ''} lots in the "
                   f"state, {held} qty in the paper account)")
            self._record("error", msg, now=now)
            self._alert(f"⚠️ {self.name}: {msg}")

    def _close_candle(self, end, now, s):
        ind = self.indicators(end)
        if ind is None:
            return
        self._week_check(now, s)
        today = today_only(ind["five"], end.date())
        rows = []
        try:
            rows = list(reversed(self.data.trending_rows(int(s["candleMin"])) or []))
        except Exception as e:
            self._error("Trending OI", e)
        o = self.state.get("open")
        opt_ltp = delta = lot = None
        if o and o.get("securityId"):
            opt_ltp = self.broker.ltp(o["securityId"]) if self.broker else None
            delta, lot = self._delta_lot(o["strike"], o["side"])
        c = {"now": end, "candle": ind["candle"], "spot": ind["candle"]["close"], "st": ind["st"], "vwap": ind["vwap"],
             "rsi": ind["rsi"], "rows": rows, "dayLow": min(x["low"] for x in today) if today else None,
             "dayHigh": max(x["high"] for x in today) if today else None, "dayPnl": self.broker.day_pnl() if self.broker else 0.0,
             "capital": self.cfg.CAPITAL, "stale": self.stale, "halted": self.state.get("halted", False),
             "optionLtp": opt_ltp, "delta": delta, "lotSize": lot}
        self._emit(TL.on_candle(self.state, c, s), now, c)
        last_row = rows[-1] if rows else {}
        try:
            self.toi.save_candle({"day": self.day, "start": ind["candle"]["time"], **{k: ind["candle"][k] for k in ("open", "high", "low", "close")},
                                  "supertrend": ind["st"]["value"] if ind["st"] else None, "st_up": ind["st"]["up"] if ind["st"] else None,
                                  "vwap": ind["vwap"], "vwap_future": ind["vwapFuture"], "basis": ind["basis"], "rsi": ind["rsi"],
                                  "toi_strength": last_row.get("strengthPct"), "toi_sentiment": last_row.get("sentiment"),
                                  "no_trade": self.state.get("noTrade")})
        except Exception as e:
            self._error("candle store", e)

    def _act(self, a, now, c):
        s = self.settings()
        do = a["do"]
        if do == "enter":
            try:
                ch = self.data.chain(self.expiry)
            except Exception as e:
                return TL.on_entry_failed(self.state, f"option chain unavailable ({e})")
            label, strike, note = TL.choose_strike(list(ch["oc"]), a["spot"], a["side"], self._why_not(ch["oc"], a["side"], True),
                                                  tuple(s["strikeFallback"]))
            if strike is None:
                return TL.on_entry_failed(self.state, note)
            sid = self._security(strike, a["side"])
            if sid is None:
                return TL.on_entry_failed(self.state, f"{TL.fmt(strike)} {a['side']} not in Dhan's instrument list")
            self.watch_ids[sid] = (strike, a["side"])
            self._subscribe()
            sized = []
            if self.tight:  # rules 3 / 11: the size from the risk, with this strike's price and delta
                lots, text = self._size(ch, strike, a["side"], sid, s)
                if lots <= 0:
                    return [TL.event("skip", f"No entry: risk too large: {text}", side=a["side"])] + TL.on_entry_failed(
                        self.state, f"risk too large ({text})")
                self.state["open"]["lots"] = a["lots"] = lots
                sized = [TL.event("info", f"Size: {text}", side=a["side"])]
            if self.mode != "paper":
                leg = (ch["oc"].get(float(strike)) or {}).get(a["side"].lower()) or {}
                return sized + TL.on_filled(self.state, strike, sid, float(leg.get("last_price") or 0),
                                           (note + "; " if note else "") + "signals only", now=now)
            try:
                order = self.broker.buy(sid, a["lots"], now, f"{SOURCE_SETUP} entry {a['side']}")
            except Exception as e:
                return TL.on_entry_failed(self.state, f"paper order refused: {e}")
            if order["status"] != "FILLED":
                return TL.on_entry_failed(self.state, f"paper order {order['status']}: {order.get('reason') or ''}")
            return sized + TL.on_filled(self.state, strike, sid, order["avg_price"], note, now=now)
        o = self.state.get("open")
        if o is None:
            return []
        sid, lot = o.get("securityId"), (self.instruments.get(o.get("securityId")) or {}).get("lotSize") or 65
        if do == "add":
            if self.mode != "paper":
                return TL.on_add_filled(self.state, a["lots"], (c or {}).get("optionLtp") or o["avg"])
            try:
                order = self.broker.buy(sid, a["lots"], now, f"{SOURCE_SETUP} add ({a['kind']})")
            except Exception as e:  # e.g. the engine refusing orders: the add is dropped, the trade goes on
                return TL.on_add_failed(self.state, f"paper order refused: {e}")
            if order["status"] != "FILLED":
                return TL.on_add_failed(self.state, f"paper order {order['status']}: {order.get('reason') or ''}")
            return TL.on_add_filled(self.state, a["lots"], order["avg_price"])
        if do == "partial":
            if self.mode != "paper":
                price = self.broker.ltp(sid) if self.broker else o["avg"]
            elif self.broker.open_qty(sid) == 0:  # already flat (the engine's square-off): close from its last sell
                return self._close_from_engine(o, sid, lot, a.get("spot"), now, f"partial {a['level']}")
            else:
                try:
                    price = self.broker.sell(sid, a["lots"], now, f"{SOURCE_SETUP} partial {a['level']}")
                except Exception as e:
                    self._exit_failed(o, f"Partial exit ({a['level']})", str(e), now)
                    return TL.on_partial_failed(self.state, str(e))
            if price is None:
                return TL.on_partial_failed(self.state, "no buyers in the book")
            return TL.on_partial_filled(self.state, a["lots"], price, round((price - o["avg"]) * a["lots"] * lot, 2))
        if do == "exit":
            if self.mode != "paper":
                price = o.get("avg")
            elif self.broker.open_qty(sid) == 0:  # already flat (the engine's square-off): close from its last sell
                return self._close_from_engine(o, sid, lot, a.get("spot"), now, a["reason"])
            else:
                try:
                    if now >= self._engine_square_off(now):  # the engine takes no new orders now: its own square-off sells
                        self.broker.on_time(now)
                        price = self.broker.last_sell_price(sid) if self.broker.open_qty(sid) == 0 else None
                    else:
                        price = self.broker.exit(sid, now, f"{SOURCE_SETUP} {a['reason']}")
                except Exception as e:
                    price = None
                    self._exit_failed(o, f"Exit ({a['reason']})", str(e), now)
                    return []
            if price is None:
                self._exit_failed(o, f"Exit ({a['reason']})", "no buyers in the book", now)
                return []
            self._exit_alerted = None
            pnl = round(o.get("booked", 0.0) + (price - o["avg"]) * o["lots"] * lot, 2)
            return TL.on_exited(self.state, a.get("spot"), pnl, now)
        return []

    def _size(self, ch, strike, side, sid, s):
        leg = (ch["oc"].get(float(strike)) or {}).get(side.lower()) or {}
        price = (self.broker.ltp(sid) if self.broker else None) or float(leg.get("last_price") or 0)
        d = (leg.get("greeks") or {}).get("delta")
        delta = abs(float(d)) if d else s["deltaFallback"]
        lot = ch.get("lotSize") or (self.instruments.get(sid) or {}).get("lotSize") or 65
        day_net = self.broker.day_pnl() if self.broker else 0.0
        return TL.size_lots(s, lot, delta, self.state["open"]["risk"], price, day_net)

    def _limits(self, now, s):
        """Tight Exits rules 9 / 10 on this algo's own account only: the hard day stop (exit + halt, on every tick) and
        the week stop (no entries until next Monday). The halts are kept in the state, so a restart keeps them."""
        if not self.tight or not self.broker or not self.state:
            return
        pnl = self.broker.day_pnl()
        if pnl <= -s["dayLossExit"] and not self.state.get("dayHalt"):
            self._emit(TL.day_stop(self.state, self.spot, pnl, s["dayLossExit"]), now)
            self._alert(f"⛔ {self.name}: day stop, P&L {TL.fmt(pnl)} reached -{TL.fmt(s['dayLossExit'])}; no new entries today")

    def week_net(self, now):
        """This account's net from Monday to now: earlier days' realized - charges + today's day P&TL."""
        monday = (now.date() - timedelta(days=now.weekday())).isoformat()
        yesterday = (now.date() - timedelta(days=1)).isoformat()
        accs = [a["id"] for a in self.store.accounts() if a.get("name") == self.cfg.ACCOUNT_NAME]
        before = sum(r["realized"] - r["charges"] for acc in accs for r in self.store.day_summary(acc, monday, yesterday)) \
            if monday <= yesterday else 0.0
        return round(before + (self.broker.day_pnl() if self.broker else 0.0), 2)

    def _week_check(self, now, s):
        if not self.tight or not self.broker or self.state.get("weekHalt"):
            return
        net = self.week_net(now)
        if net <= -s["weekLossStop"]:
            self.state["weekHalt"] = f"week stop: net since Monday {TL.fmt(net)} <= -{TL.fmt(s['weekLossStop'])}: no new entries until next Monday"
            self._record("halt", f"Week stop: net since Monday {TL.fmt(net)} reached -{TL.fmt(s['weekLossStop'])}: no new "
                                 "entries until next Monday (an open trade keeps its own exits)", now=now)
            self._alert(f"⛔ {self.name}: week stop, net since Monday {TL.fmt(net)}; no new entries until next Monday")
            self._save(now)

    def _engine_square_off(self, now):
        at = self.broker.engine.square_off_at if self.broker and self.broker.engine else dtime(15, 15)
        return now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)

    def _close_from_engine(self, o, sid, lot, spot, now, why):
        """The paper account is already flat in the open option (the engine's own square-off sold it, or a fill
        landed while the exit errored): the trade closes at the engine's last sell, P&L from the paper fills."""
        price = self.broker.last_sell_price(sid)
        trip = self._trip(sid, o)
        pnl = trip["pnl"] if trip and trip.get("pnl") is not None else (
            round(o.get("booked", 0.0) + (price - o["avg"]) * o["lots"] * lot, 2) if price is not None and o.get("avg") else None)
        o.pop("partialPending", None)
        self._exit_alerted = None
        self._record("info", f"{why}: the paper account is already flat in {TL.fmt(o.get('strike'))} {o['side']} "
                             f"(sold @ {TL.fmt(price)}); closing the trade from the paper fills", side=o["side"], now=now)
        return TL.on_exited(self.state, spot, pnl, now)

    def _trip(self, sid, o):
        """The paper round trip of the open trade: same option, started at or after its entry candle closed."""
        if not self.broker or not self.broker.engine:
            return None
        return round_trip(self.broker.engine.trades, sid, o.get("entryAt") or "00:00")

    def _exit_failed(self, o, what, why, now):
        """An exit / partial order failed: the trade stays open and the rules try again on the next tick (stop checks
        keep running). Logged at most once a minute per reason; the first failure of a trade is a Telegram alert."""
        o.pop("exiting", None)
        o.pop("partialPending", None)
        key = (what, why)
        last = self._exit_errors.get(key)
        if last is None or (now - last).total_seconds() >= 60:
            self._exit_errors[key] = now
            self._record("error", f"{what} not filled: {why}; retrying on the next tick", side=o.get("side"), now=now)
        if self._exit_alerted != o.get("entryAt"):
            self._exit_alerted = o.get("entryAt")
            self._alert(f"⚠️ {self.name}: {what.lower()} not filled ({why}); retrying on every tick")

    def _alert(self, text):
        for fn in list(self.alert_listeners):
            try:
                fn(self.name, text)
            except Exception as e:
                log.warning("alert listener: %s", e)


def round_trip(trades, security_id, since="00:00"):
    """The paper engine's trades -> the first complete round trip in security_id that started at or after `since`
    ("HH:MM"): gross P&L (sell value - buy value), charges, last sell price and time ("HH:MM"). None if there is none."""
    rt = None
    for t in sorted((t for t in trades if t.security_id == security_id), key=lambda t: (t.time, t.id)):
        if rt is None:
            if t.side != "BUY" or t.time.strftime("%H:%M") < since:
                continue
            rt = {"qty": 0, "buy": 0.0, "sell": 0.0, "charges": 0.0}
        rt["qty"] += t.qty if t.side == "BUY" else -t.qty
        rt["buy" if t.side == "BUY" else "sell"] += t.value
        rt["charges"] += t.charges.total
        if rt["qty"] <= 0:
            return {"pnl": round(rt["sell"] - rt["buy"], 2), "charges": round(rt["charges"], 2), "lastSell": t.price,
                    "exitAt": t.time.strftime("%H:%M")}
    return None
