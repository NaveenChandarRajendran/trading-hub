"""Telegram paper desk (ADR 0015): parsing, strike picking, SL / target / EOD exits and P&L through the real paper engine
with a fake feed, restart, alerts, the allowed-chat filter and the paper-only guard. No real Dhan or Telegram calls."""
import asyncio
import json
import os
import re
import shutil
import tempfile
from datetime import time, timedelta
from types import SimpleNamespace

import pytest

import paper_trading as P
from paper_api import PaperService
from paper_engine import BUY, MARKET, PaperEngine
from store import PaperJsonStore
from strategies import Strategies
from test_paper_api import Clock, FakeFeed, at, full

HERE = os.path.dirname(os.path.abspath(__file__))
CHAIN = json.load(open(os.path.join(HERE, "fixtures", "dhan_chain_NIFTY_2026-10-27.json")))["data"]
SPOT = CHAIN["last_price"]  # 22811.35
STRIKES = [float(k) for k in CHAIN["oc"]]
EXPIRY, LOT = "2026-10-27", 75


# ---------------------------------------------------------------- parsing
def test_parse_entry_defaults_and_options():
    assert P.parse_entry("NIFTY CE ATM") == P.Entry("NIFTY", "CE", 0, None, 20.0, 40.0, 1)
    assert P.parse_entry("banknifty pe atm+1 sl 30 tgt 60 lots 2") == P.Entry("BANKNIFTY", "PE", 1, None, 30.0, 60.0, 2)
    assert P.parse_entry(["NIFTY", "PE", "ATM-2", "tgt", "25.5"]).tgt_pts == 25.5
    assert P.parse_entry("NIFTY CE 24000 lots 3") == P.Entry("NIFTY", "CE", None, 24000.0, 20.0, 40.0, 3)


@pytest.mark.parametrize("text, words", [
    ("", "Missing"), ("NIFTY CE", "Missing"), ("SENSEX CE ATM", "NIFTY or BANKNIFTY"), ("NIFTY XX ATM", "CE or PE"),
    ("NIFTY CE OTM", "ATM, ATM+n"), ("NIFTY CE ATM+", "ATM, ATM+n"), ("NIFTY CE ATM sl", "needs a value"),
    ("NIFTY CE ATM stop 10", "Unknown option"), ("NIFTY CE ATM sl 10 sl 20", "twice"), ("NIFTY CE ATM sl abc", "number"),
    ("NIFTY CE ATM tgt 0", "above 0"), ("NIFTY CE ATM lots 1.5", "number"), ("NIFTY CE ATM lots 51", "at most"),
    ("NIFTY CE ATM+21", "±20"), ("NIFTY CE ATM sl nan", "above 0"),
])
def test_parse_entry_rejects_with_the_format(text, words):
    with pytest.raises(P.ParseError) as e:
        P.parse_entry(text)
    assert words in str(e.value) and "/entry" in str(e.value)


def test_parse_exit():
    assert P.parse_exit("") is None and P.parse_exit(["2"]) == 2 and P.parse_exit("#3") == 3
    for bad in ("0", "x", "1 2"):
        with pytest.raises(P.ParseError):
            P.parse_exit(bad)


# ---------------------------------------------------------------- strikes, levels, P&L
def test_atm_and_offsets_from_the_fixture_chain():
    pick = lambda s: P.pick_strike(STRIKES, SPOT, P.parse_entry(f"NIFTY CE {s}"))  # noqa: E731
    assert (pick("ATM"), pick("ATM+1"), pick("ATM-2")) == (22800.0, 22850.0, 22700.0)
    assert P.pick_strike(STRIKES, 22825.0, P.parse_entry("NIFTY PE ATM")) == 22800.0  # a tie goes to the lower strike
    assert pick("23500") == 23500.0
    with pytest.raises(P.ParseError, match="Nearest: 23500"):
        pick("23510")
    with pytest.raises(P.ParseError, match="outside"):
        P.pick_strike([22800.0, 22850.0], SPOT, P.parse_entry("NIFTY CE ATM+2"))
    with pytest.raises(P.ParseError, match="spot"):
        P.pick_strike(STRIKES, None, P.parse_entry("NIFTY CE ATM"))


def test_levels_round_to_the_tick_and_pnl():
    assert P.levels(101.07, 20, 40) == (81.05, 141.05)
    with pytest.raises(P.ParseError, match="smaller sl"):
        P.levels(15.0, 20, 40)
    assert P.gross_pnl(100.0, 140.5, 75) == 3037.5 and P.gross_pnl(100.0, 80.0, 150) == -3000.0
    assert P.exit_reason({"oco_group": "G", "order_type": "SL-M"}) == "SL"
    assert P.exit_reason({"oco_group": "G", "order_type": "LIMIT"}) == "TARGET"
    assert P.exit_reason({"order_type": "MARKET", "reason": "Auto square-off 15:20"}) == "EOD"
    assert P.exit_reason({"order_type": "MARKET", "reason": ""}) == "MANUAL"


def test_engine_target_on_ltp_fills_at_the_bid_only_when_switched_on():
    from paper_engine import Book as MBook
    for on, filled in ((True, True), (False, False)):
        e = PaperEngine(100000, day=at("09:20").date(), target_on_ltp=on)
        now = at("09:20")
        e.on_tick(7, MBook(100.0, [(99.5, 1000)], [(100.5, 1000)]), now)
        e.place_order(7, BUY, 1, LOT, MARKET, now)
        e.set_protection(7, now, target=140.0, stop=80.0)
        e.on_tick(7, MBook(140.0, [(139.0, 1000)], [(140.5, 1000)]), now + timedelta(seconds=5))  # LTP at target, bid below
        sells = [t for t in e.trades if t.side == "SELL"]
        assert bool(sells) is filled
        if on:
            assert sells[0].price == 139.0  # at the bid


# ---------------------------------------------------------------- the desk on the real paper engine
class Instruments:
    """NIFTY options of the fixture chain (lot 75), security id = the chain's."""

    def __init__(self):
        self.rows, self.by_id = [], {}
        for k, legs in sorted(CHAIN["oc"].items(), key=lambda x: float(x[0])):
            row = {"strike": float(k), "ce": None, "pe": None}
            for t in ("ce", "pe"):
                if legs.get(t):
                    inst = {"securityId": legs[t]["security_id"], "symbol": "NIFTY", "segment": "NSE_FNO", "expiry": EXPIRY,
                            "strike": float(k), "optionType": t.upper(), "lotSize": LOT, "tickSize": 0.05,
                            "name": f"NIFTY {EXPIRY} {float(k):g} {t.upper()}"}
                    row[t] = inst
                    self.by_id[inst["securityId"]] = inst
            self.rows.append(row)

    def get(self, sid):
        return self.by_id.get(int(sid))

    def future_ids(self):
        return set()

    def expiries(self, symbol, today=None):
        return [EXPIRY] if symbol == "NIFTY" else []

    def chain(self, symbol, expiry):
        return self.rows if (symbol, expiry) == ("NIFTY", EXPIRY) else []


ATM_CE = next(r["ce"]["securityId"] for r in Instruments().rows if r["strike"] == 22800.0)
USER = SimpleNamespace(id=1, username="naveen")


@pytest.fixture
def env():
    tmp = tempfile.mkdtemp()
    store, clock, sent = PaperJsonStore(tmp), Clock(), []
    built = []

    def make():
        paper = PaperService(store, FakeFeed(), Instruments(), clock=clock)
        strategies = Strategies(store, clock, books=paper)
        import telegram_desk
        desk = telegram_desk.Desk(paper, strategies, USER, lambda text, buttons=None: sent.append(text), clock=clock)
        desk.quote_wait = 0
        built.append(desk)
        return paper, desk

    yield SimpleNamespace(store=store, clock=clock, sent=sent, make=make)
    shutil.rmtree(tmp, ignore_errors=True)


def spot(paper, ltp=SPOT):
    paper.on_packet({"kind": "ticker", "segment": "IDX_I", "security_id": 13, "ltp": ltp})


def opt(paper, ltp, bid, ask, sid=ATM_CE):
    paper.on_packet(full(sid, ltp, bid, ask))


def enter(paper, desk, args="NIFTY CE ATM sl 20 tgt 40"):
    spot(paper)
    opt(paper, 100.0, 99.5, 100.5)
    text, pid = desk.entry_preview(args.split())
    return text, desk.confirm(pid)


def test_creates_the_telegram_strategy_with_its_rules(env):
    paper, desk = env.make()
    st = desk.strategy
    assert (st["name"], st["kind"], st["capital"]) == ("Telegram", "manual", 100000)
    e = paper.book(st).engine
    assert (e.square_off_at, e.target_on_ltp) == (time(15, 20), True)
    _, desk2 = env.make()  # a second start finds it again
    assert desk2.strategy["id"] == st["id"]


def test_entry_buys_at_the_ask_and_target_exits_at_the_bid(env):
    paper, desk = env.make()
    preview, filled = enter(paper, desk)
    assert preview.startswith(P.PAPER_TAG) and "NIFTY 2026-10-27 22800 CE" in preview and "Qty 75" in preview
    assert "LTP 100.00 · bid 99.50 / ask 100.50" in preview and "SL 80.00" in preview and "Target 140.00" in preview
    assert filled.startswith(P.PAPER_TAG) and "@ 100.50" in filled and "SL 80.50 · Target 140.50" in filled
    env.clock.now = at("09:25")
    before = len(env.sent)
    opt(paper, 140.5, 139.8, 141.0)  # LTP reaches the target; the bid is below it
    assert len(env.sent) == before  # no message of its own for a manual trade's exit (ADR 0018): it is in the summary
    gross = P.gross_pnl(100.5, 139.8, 75)
    rows = desk.trade_rows()
    assert rows[0]["reason"] == "TARGET" and rows[0]["gross"] == gross and rows[0]["net"] == round(gross - rows[0]["charges"], 2)
    assert rows[0]["charges"] > 0


def test_stop_loss_on_ltp_fills_at_the_bid(env):
    paper, desk = env.make()
    enter(paper, desk)
    before = len(env.sent)
    opt(paper, 80.5, 79.9, 80.6)
    assert len(env.sent) == before
    r = desk.trade_rows()[0]
    assert r["reason"] == "SL" and r["exit"] == 79.9 and r["gross"] < 0


def test_eod_square_off_at_1520(env):
    paper, desk = env.make()
    enter(paper, desk)
    env.clock.now = at("15:19")
    paper.tick_timer()
    assert not env.sent
    env.clock.now = at("15:20")
    paper.tick_timer()
    assert not env.sent  # squared off without a message of its own
    assert desk.trade_rows()[0]["reason"] == "EOD" and desk.trade_rows()[0]["exit"] == 99.5


def test_entries_blocked_outside_hours_and_previews_expire(env):
    paper, desk = env.make()
    spot(paper)
    opt(paper, 100.0, 99.5, 100.5)
    _, pid = desk.entry_preview("NIFTY CE ATM".split())
    env.clock.now = at("09:21") + timedelta(seconds=1)
    assert "expired, send /entry again" in desk.confirm(pid)
    assert "Nothing was bought" in desk.cancel("999")
    env.clock.now = at("15:20")
    with pytest.raises(Exception, match="market closed"):
        desk.entry_preview("NIFTY CE ATM".split())
    env.clock.now = at("10:00", "2026-10-24")  # a Saturday
    with pytest.raises(Exception, match="market closed"):
        desk.entry_preview("NIFTY CE ATM".split())


def test_one_open_trade_per_contract_exit_pnl_and_trades(env):
    paper, desk = env.make()
    enter(paper, desk)
    _, again = enter(paper, desk)
    assert "already open" in again
    assert "#1 NIFTY 2026-10-27 22800 CE · qty 75 @ 100.50" in desk.pnl()
    assert "SL 80.50 · Target 140.50" in desk.pnl()
    assert "no open trade #2" in desk.exit(["2"])
    opt(paper, 110.0, 109.5, 110.5)
    assert desk.exit([]) is None
    assert "Exited" in env.sent[-1] and "exit 109.50" in env.sent[-1]
    assert "MANUAL" in desk.trades() and desk.trades().startswith(P.PAPER_TAG)
    assert "No open trades" in desk.pnl() and "(1 closed)" in desk.pnl()
    assert "no open trades" in desk.exit_all()


def test_restart_reloads_open_trades_and_keeps_watching(env):
    paper, desk = env.make()
    enter(paper, desk)
    paper2, desk2 = env.make()  # a backend restart: new service and desk over the same store
    e = paper2.book(desk2.strategy).engine
    assert e.positions[ATM_CE].open_qty == 75 and e.target_on_ltp and e.square_off_at == time(15, 20)
    t, s = e.protection(ATM_CE)
    assert (t.price, s.trigger_price) == (140.5, 80.5)
    opt(paper2, 141.0, 140.0, 141.5)
    assert desk2.trade_rows()[0]["reason"] == "TARGET"


def test_token_expired_alert_once_and_summary_once(env):
    paper, desk = env.make()
    paper.feed.status["tokenExpired"] = True
    desk.tick()
    desk.tick()
    assert sum("token expired" in m for m in env.sent) == 1
    paper.feed.status["tokenExpired"] = False
    desk.tick()
    enter(paper, desk)
    opt(paper, 141.0, 140.0, 141.5)
    env.clock.now = at("15:31")
    desk.tick()
    desk.tick()
    sums = [m for m in env.sent if "Day summary" in m]
    assert len(sums) == 1 and "Trades 1 · won 1 · lost 0" in sums[0]
    assert "── Manual (Telegram strategy) ──" in sums[0] and "NIFTY 22800 CE +₹" in sums[0] and "(target) · bot" in sums[0]


# ---------------------------------------------------------------- the transport: allowed chat only
class FakeDesk:
    def __init__(self):
        self.calls = []

    def pnl(self):
        self.calls.append("pnl")
        return f"{P.PAPER_TAG} · P&L"


def update(chat_id):
    replies = []

    async def reply_text(text, reply_markup=None):
        replies.append(text)
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id), effective_user=SimpleNamespace(id=chat_id),
                           effective_message=SimpleNamespace(reply_text=reply_text)), replies


def test_other_chats_are_ignored():
    from telegram_bot import TelegramBot
    bot = TelegramBot("TEST:TOKEN", 111, make_desk=None)
    bot.desk = FakeDesk()
    u, replies = update(222)
    asyncio.run(bot.on_pnl(u, SimpleNamespace(args=[])))
    asyncio.run(bot.on_help(u, SimpleNamespace(args=[])))
    assert replies == [] and bot.desk.calls == []
    u, replies = update(111)
    asyncio.run(bot.on_pnl(u, SimpleNamespace(args=[])))
    assert replies == [f"{P.PAPER_TAG} · P&L"]


def test_config_from_env():
    from main import telegram_config
    assert telegram_config({}) is None
    assert telegram_config({"TELEGRAM_BOT_TOKEN": "x"}) is None  # no chat id: no bot
    assert telegram_config({"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_ALLOWED_CHAT_ID": "123"}) == {
        "token": "x", "chat_id": 123, "user": "naveen"}


# ---------------------------------------------------------------- paper only
ORDER_WORDS = ("/orders", "/super/orders", "/forever", "placeorder", "modify_order", "cancel_order", "/v2/",
               "dhan_client", "import requests", "import httpx", "api.dhan.co", "killswitch")


@pytest.mark.parametrize("module", ["telegram_bot.py", "telegram_desk.py", "paper_trading.py", "algo_alerts.py"])
def test_the_bot_has_no_path_to_real_orders(module):
    src = open(os.path.join(HERE, module), encoding="utf-8").read().lower()
    assert not [w for w in ORDER_WORDS if w in src]
    imports = set(re.findall(r"^\s*(?:from|import)\s+([a-z_]+)", src, re.M))
    assert imports <= {"asyncio", "logging", "threading", "telegram", "paper_trading", "telegram_desk", "itertools",
                       "datetime", "dhan_feed", "scalper_reports", "math", "re", "dataclasses", "algo_alerts"}


def test_create_app_starts_and_stops_the_bot_with_the_backend(env):
    from fastapi.testclient import TestClient

    from authfake import create_app
    from test_api import FakeClient
    from tracker import Tracker
    events = []

    class Bot:
        def start(self):
            events.append("start")

        def stop(self):
            events.append("stop")
    paper = PaperService(env.store, FakeFeed(), Instruments(), clock=env.clock)
    tracker = Tracker(FakeClient(), data_dir=tempfile.mkdtemp(), clock=env.clock)
    app = create_app(tracker, paper=paper, telegram=lambda svc, strategies: Bot())
    with TestClient(app):
        assert events == ["start"]
    assert events == ["start", "stop"]
    assert not hasattr(create_app(tracker, paper=paper, telegram=None).state, "telegram")  # no config: no bot


def test_the_bot_token_never_reaches_the_logs():
    import logging

    import telegram_bot  # noqa: F401  (sets the levels on import)
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING
