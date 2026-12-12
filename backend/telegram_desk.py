"""
telegram_desk.py - the Telegram paper desk (ADR 0015): runs /entry, /exit, /exitall, /pnl, /trades against the PAPER
engine (paper_api.PaperService) of one manual strategy named "Telegram". Messages it sends on its own (ADR 0018):
the paper algos' entries / exits (algo_alerts.py), the Dhan-token warning and one day summary at 15:31; a manual trade's
exit is only reported when /exit or /exitall asked for it (SL / target / 15:20 exits show in the summary).
No Telegram library here (telegram_bot.py is the transport) and no Dhan client: prices come from the paper service's
live feed (read-only market data) and orders go ONLY to the in-memory paper engine. PAPER ONLY, never real orders.

Rules of the Telegram strategy's account (PaperService.set_rules): last entry / auto square-off 15:20 IST; OCO target
triggers on LTP and exits at the bid (the stop already does: SL-M). Entries are market BUYs at the best ask.
One open trade per contract: the engine keeps one position (and one SL / target pair) per contract.
"""
import itertools
import logging
import threading
from datetime import datetime, time

import algo_alerts
import paper_trading as P
from dhan_feed import to_book
from scalper_reports import round_trips

log = logging.getLogger("telegram_desk")

STRATEGY_NAME = "Telegram"
CAPITAL = 100000
SQUARE_OFF = time(15, 20)
SUMMARY_AT = time(15, 31)
SUMMARY_UNTIL = time(15, 45)  # a restart later in the evening doesn't resend it
PREVIEW_TTL = 60  # seconds a Confirm button stays valid
QUOTE_WAIT = 5.0  # seconds to wait for a first live price
FNO, IDX = "NSE_FNO", "IDX_I"
SPOT_IDS = {"NIFTY": 13, "BANKNIFTY": 25}  # Dhan IDX_I security ids of the indices (feed keys)
SOURCE = "telegram"


class DeskError(Exception):
    """Shown to the user as is."""


class Desk:
    def __init__(self, paper, strategies, user, send, clock=None, algos=()):
        """paper: PaperService; strategies: strategies.Strategies; user: the auth User the trades belong to;
        send(text, buttons=None): posts a message to the allowed chat (non-blocking);
        algos: [{"name", "account", "service", "mode"}] the paper algos to report (algo_alerts.py), in summary order."""
        self.paper, self.strategies, self.user, self.send = paper, strategies, user, send
        self.clock = clock or paper.clock
        self.quotes = {}  # (segment, security id) -> {"ltp", "bid", "ask"}
        self._cv = threading.Condition()
        self.previews = {}  # id -> {"entry", "sid", "contract", "lot_size", "at"}
        self._ids = itertools.count(1)
        self._wanted = set()  # option keys a preview asked for
        self._summary_day = None
        self._token_alerted = False
        self._asked = set()  # security ids whose exit /exit or /exitall asked for: their fill is replied to
        self.algos = list(algos)
        self.alerts = algo_alerts.AlgoAlerts(self.algos, send, self.clock)
        self.strategy = self._strategy()
        self.book = paper.set_rules(self.strategy, square_off=SQUARE_OFF, target_on_ltp=True)
        paper.listeners.append(self.on_packet)
        paper.event_listeners.append(self.on_event)
        self._sync_feed()

    # ---------------------------------------------------------------- setup
    def _strategy(self):
        mine = [s for s in self.strategies.list(self.user) if s["name"] == STRATEGY_NAME and s["kind"] == "manual"]
        if mine:
            return mine[0]
        log.info("creating the %s strategy for %s", STRATEGY_NAME, self.user.username)
        return self.strategies.create(self.user, STRATEGY_NAME, "Paper trades from the Telegram bot (ADR 0015).", CAPITAL)

    def _book(self):
        self.book = self.paper.book(self.strategy)  # a new capital period after a reset loads a new Book
        return self.book

    def _sync_feed(self):
        keys = {(IDX, sid) for sid in SPOT_IDS.values()} | self._wanted
        self.paper.set_feed_keys(SOURCE, keys)

    # ---------------------------------------------------------------- market data (feed thread)
    def on_packet(self, pkt, now=None):
        if pkt.get("kind") not in ("full", "ticker", "quote"):
            return
        key = (pkt["segment"], pkt["security_id"])
        q = dict(self.quotes.get(key) or {})
        q["ltp"] = pkt.get("ltp")
        if pkt["kind"] == "full":
            b = to_book(pkt)
            q["bid"], q["ask"] = b.best_bid, b.best_ask
        with self._cv:
            self.quotes[key] = q
            self._cv.notify_all()

    def quote(self, key, need_depth=False, wait=QUOTE_WAIT):
        def ready():
            q = self.quotes.get(key)
            return q and q.get("ltp") and (not need_depth or q.get("ask") is not None)
        with self._cv:
            self._cv.wait_for(ready, timeout=wait)
            return dict(self.quotes.get(key) or {})

    # ---------------------------------------------------------------- commands (called off the bot's event loop)
    def _check_open(self, now):
        if not self._book().engine.accepting_orders(now):
            raise DeskError(f"{P.PAPER_TAG}: market closed. Entries are accepted 09:15–{SQUARE_OFF:%H:%M} IST "
                            "on trading days.")

    def entry_preview(self, args):
        """-> (text, preview id). Raises paper_trading.ParseError / DeskError."""
        e = P.parse_entry(args)
        now = self.clock()
        self._check_open(now)
        inst = self.paper.instruments
        expiries = inst.expiries(e.symbol, now.date().isoformat())
        if not expiries:
            raise DeskError(f"No {e.symbol} expiries in Dhan's instrument list.")
        expiry = expiries[0]
        rows = [r for r in inst.chain(e.symbol, expiry) if r[e.option_type.lower()]]
        spot = self.quote((IDX, SPOT_IDS[e.symbol])).get("ltp") if e.strike is None else None
        strike = P.pick_strike([r["strike"] for r in rows], spot, e)
        leg = next(r for r in rows if float(r["strike"]) == strike)[e.option_type.lower()]
        sid, lot_size = int(leg["securityId"]), int(leg["lotSize"])
        self._wanted.add((FNO, sid))
        self._sync_feed()
        q = self.quote((FNO, sid), need_depth=True)
        if not q.get("ltp"):
            raise DeskError(f"No live price for {P.contract(e.symbol, expiry, strike, e.option_type)} yet; "
                            "try again in a few seconds.")
        stop, target = P.levels(q["ltp"], e.sl_pts, e.tgt_pts)
        c = P.contract(e.symbol, expiry, strike, e.option_type)
        pid = str(next(self._ids))
        self.previews[pid] = {"entry": e, "sid": sid, "contract": c, "lot_size": lot_size, "at": now}
        qty = e.lots * lot_size
        return P.preview_text(c, q, qty, e.lots, lot_size, e, stop, target), pid

    def cancel(self, pid):
        p = self.previews.pop(pid, None)
        return f"{P.PAPER_TAG}: cancelled{(' ' + p['contract']) if p else ''}. Nothing was bought."

    def confirm(self, pid):
        """Buys at the best ask (market BUY in the paper engine), then sets SL / target from the fill price."""
        p = self.previews.pop(pid, None)
        now = self.clock()
        if p is None or (now - p["at"]).total_seconds() > PREVIEW_TTL:
            return f"{P.PAPER_TAG}: expired, send /entry again."
        self._check_open(now)
        e, sid = p["entry"], p["sid"]
        book = self._book()
        pos = book.engine.positions.get(sid)
        if pos and pos.open_qty > 0:
            return f"{P.PAPER_TAG}: {p['contract']} is already open. /exit it first (one open trade per contract)."
        q = self.quote((FNO, sid), need_depth=True, wait=2.0)
        try:
            order = self.paper.place_order(book, sid, "BUY", e.lots, "MARKET", source=SOURCE)
        except Exception as ex:  # OrderError / LookupError / ValueError from the paper engine
            return f"{P.PAPER_TAG}: not bought: {ex}"
        if order.get("status") != "FILLED":
            return f"{P.PAPER_TAG}: not bought: {order.get('reason') or order.get('status')}"
        price = float(order["avg_price"])
        error = ""
        try:
            stop, target = P.levels(price, e.sl_pts, e.tgt_pts)
            self.paper.set_protection(book, sid, target=target, stop=stop, source=SOURCE)
        except Exception as ex:
            stop = target = None
            error = str(ex)
        n = self._number(sid)
        return P.filled_text(n, p["contract"], q, order["qty"], price, stop, target, error)

    def _open(self):
        """Open positions, numbered in order of entry: [(n, security id, position)]."""
        book = self._book()
        first_buy = {}
        for t in book.engine.trades:
            if t.side == "BUY":
                first_buy.setdefault(t.security_id, t.time)
        rows = sorted(((sid, p) for sid, p in book.engine.positions.items() if p.open_qty > 0),
                      key=lambda x: first_buy.get(x[0]) or now_min(self.clock()))
        return [(i + 1, sid, p) for i, (sid, p) in enumerate(rows)]

    def _number(self, sid):
        return next((n for n, s, _ in self._open() if s == sid), 0)

    def exit(self, args):
        n = P.parse_exit(args)
        rows = self._open()
        if not rows:
            return f"{P.PAPER_TAG}: no open trades."
        if n is None:
            if len(rows) > 1:
                return f"{P.PAPER_TAG}: {len(rows)} trades open; say which: /exit <n> (numbers in /pnl)."
            n = rows[0][0]
        sid = next((s for m, s, _ in rows if m == n), None)
        if sid is None:
            return f"{P.PAPER_TAG}: no open trade #{n}. See /pnl."
        self._asked.add(sid)
        try:
            self.paper.exit_position(self._book(), sid, source=SOURCE)
        except Exception as ex:
            self._asked.discard(sid)
            return f"{P.PAPER_TAG}: could not exit #{n}: {ex}"
        return None  # the fill message comes from on_event

    def exit_all(self):
        rows = self._open()
        if not rows:
            return f"{P.PAPER_TAG}: no open trades."
        self._asked.update(s for _, s, _ in rows)
        try:
            self.paper.exit_all(self._book(), source=SOURCE)
        except Exception as ex:
            return f"{P.PAPER_TAG}: could not exit: {ex}"
        return None

    def _name(self, sid):
        inst = self.paper._instrument(sid)
        if inst and inst.get("strike") is not None:
            return P.contract(inst.get("symbol", ""), inst.get("expiry", ""), float(inst["strike"]), inst.get("optionType", ""))
        return (inst or {}).get("name") or str(sid)

    def _quote_of(self, sid):
        q = dict(self.quotes.get((FNO, sid)) or {})
        b = self._book().engine.books.get(sid)
        if b is not None:
            q.setdefault("ltp", b.ltp)
            q.setdefault("bid", b.best_bid)
            q.setdefault("ask", b.best_ask)
        return q

    def pnl(self):
        book = self._book()
        out = []
        for n, sid, p in self._open():
            q = self._quote_of(sid)
            t, s = book.engine.protection(sid)
            ltp = q.get("ltp")
            out.append({"n": n, "contract": self._name(sid), "qty": p.open_qty, "entry": p.avg_buy, **q,
                        "unrealised": round((ltp - p.avg_buy) * p.open_qty, 2) if ltp else 0.0,
                        "stop": s.trigger_price if s else None, "target": t.price if t else None})
        rows = self.trade_rows()
        return P.pnl_text(out, {**P.summary(rows), "trades": sum(not r["open"] for r in rows)})

    def trade_rows(self):
        """Today's round trips: entry, exit, reason, gross, charges, net (oldest first)."""
        book = self._book()
        fills = self.paper.trades(book)
        orders = {o["id"]: o for o in self.paper.orders(book)}
        closed, still_open = round_trips(fills)
        out = []
        for rt, is_open in [(r, False) for r in closed] + [(r, True) for r in still_open]:
            sid = rt["securityId"]
            sells = [f for f in fills if f["security_id"] == sid and f["side"] == "SELL" and f["time"] <= (rt["exitAt"] or "~")
                     and f["time"] >= rt["entryAt"]]
            reason = P.exit_reason(orders.get(sells[-1]["order_id"], {})) if sells and not is_open else ""
            gross = round(rt.get("pnl") or 0.0, 2)
            charges = round(rt.get("charges") or 0.0, 2)
            out.append({"contract": self._name(sid), "qty": rt.get("qty") or rt.get("buyQty"),
                        "entry": rt.get("avgBuy"), "exit": rt.get("avgSell"), "entryAt": rt["entryAt"][11:16],
                        "exitAt": (rt["exitAt"] or "")[11:16], "reason": reason, "gross": gross, "charges": charges,
                        "net": round(gross - charges, 2), "open": is_open})
        return sorted(out, key=lambda r: r["entryAt"])

    def trades(self):
        return P.trades_text(self.trade_rows())

    # ---------------------------------------------------------------- engine events (under the paper lock)
    def on_event(self, book, kind, data):
        if book.strategy_id != self.strategy["id"] or kind != "order":
            return
        if data.get("side") != "SELL" or data.get("status") != "FILLED":
            return
        sid = data["security_id"]
        pos = book.engine.positions.get(sid)
        if pos is not None and pos.open_qty > 0:
            return  # a partial sell from the web pages; the trade is still open
        self._wanted.discard((FNO, sid))
        if sid not in self._asked:
            return  # SL / target / 15:20 / an exit from the app: no message (it is in the 15:31 summary)
        self._asked.discard(sid)
        rows = [r for r in self.trade_rows() if not r["open"] and r["contract"] == self._name(sid)]
        if not rows:
            return
        r = rows[-1]
        reason = P.exit_reason(data)
        self.send(P.exit_text(r["contract"], reason, r["qty"], r["entry"], r["exit"], r["gross"], r["charges"],
                              self._quote_of(sid)))

    # ---------------------------------------------------------------- timer (desk thread, every few seconds)
    def tick(self, now=None):
        now = now or self.clock()
        status = getattr(self.paper.feed, "status", {}) or {}
        if status.get("tokenExpired"):
            if not self._token_alerted:
                self._token_alerted = True
                self.send(f"{P.PAPER_TAG} ⚠️ Dhan token expired: no live prices, so SL / target can't be checked. "
                          "Set a new token (POST /api/token or restart with a new DHAN_ACCESS_TOKEN).")
        else:
            self._token_alerted = False
        cal = self.paper.calendar
        if (cal.is_trading_day(now) and SUMMARY_AT <= now.time() < SUMMARY_UNTIL
                and self._summary_day != now.date()):
            self._summary_day = now.date()
            self.send(self.day_summary(now.date().isoformat()))
        self.alerts.flush(now)
        self._sync_feed()

    def day_summary(self, day):
        """The 15:31 message: every paper algo + this Telegram strategy (bot and app trades) + the month so far."""
        store = self.paper.store
        mine = [a["id"] for a in store.accounts() if a.get("strategy_id") == self.strategy["id"]]
        cal = self.paper.calendar
        return algo_alerts.day_summary(store, day, self.algos, mine,
                                       lambda sid: algo_alerts.contract_of(self.paper._instrument(sid), sid),
                                       lambda d: cal.is_trading_day(datetime.combine(d, time(12, 0))))


def now_min(now):
    return now.replace(hour=0, minute=0, second=0, microsecond=0)
