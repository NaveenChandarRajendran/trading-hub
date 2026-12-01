"""
telegram_bot.py - the Telegram transport of the paper desk (ADR 0015): python-telegram-bot, long polling (outbound
only: no HTTP route, no AuthMiddleware change), commands -> telegram_desk.Desk. PAPER ONLY, never real orders.

Config (env, backend/.env.local): TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_CHAT_ID, optional TELEGRAM_USER (the Trading Hub
user whose "Telegram" strategy gets the trades; default naveen). Without a token main.py starts no bot.
Every update from another chat is ignored (logged, no reply). Updates queued while the backend was down are dropped
at start, so an old /entry is never acted on.
"""
import asyncio
import logging
import threading

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CallbackQueryHandler, CommandHandler

import paper_trading as P
from telegram_desk import DeskError

log = logging.getLogger("telegram_bot")
# httpx logs every request URL at INFO, and Telegram's URLs carry the bot token: keep it out of the logs
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
TICK_SECONDS = 3


class TelegramBot:
    def __init__(self, token, chat_id, make_desk, application=None):
        """make_desk(send) -> telegram_desk.Desk (built at start, on the caller's thread).
        application: an already built python-telegram-bot Application (tests); default: built from the token."""
        self.token, self.chat_id, self.make_desk = token, int(chat_id), make_desk
        self.app = application
        self.desk = None
        self.loop = None
        self._thread = None
        self._ticker = None
        self._stopping = threading.Event()
        self._ready = threading.Event()

    # ---------------------------------------------------------------- outbound
    def send(self, text, buttons=None):
        """Posts to the allowed chat from any thread (non-blocking)."""
        if self.loop is None or not self.loop.is_running():
            log.warning("bot not running; message dropped: %s", text.splitlines()[0])
            return
        fut = asyncio.run_coroutine_threadsafe(self.app.bot.send_message(self.chat_id, text, reply_markup=buttons), self.loop)
        fut.add_done_callback(lambda f: f.exception() and log.error("send failed: %s", f.exception()))

    # ---------------------------------------------------------------- handlers
    def allowed(self, update):
        chat = getattr(update, "effective_chat", None)
        if chat is not None and chat.id == self.chat_id:
            return True
        user = getattr(update, "effective_user", None)
        log.warning("ignored a Telegram update from chat %s (user %s)", getattr(chat, "id", None), getattr(user, "id", None))
        return False

    async def _reply(self, update, text, buttons=None):
        if text:
            await update.effective_message.reply_text(text, reply_markup=buttons)

    async def _run_desk(self, update, fn, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except (P.ParseError, DeskError) as e:
            await self._reply(update, str(e))
        except Exception:
            log.exception("command failed")
            await self._reply(update, f"{P.PAPER_TAG}: something went wrong; nothing was traded. See the backend log.")
        return None

    async def on_entry(self, update, context):
        if not self.allowed(update):
            return
        out = await self._run_desk(update, self.desk.entry_preview, list(getattr(context, "args", None) or []))
        if out:
            text, pid = out
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Confirm", callback_data=f"ok:{pid}"),
                                        InlineKeyboardButton("✖ Cancel", callback_data=f"no:{pid}")]])
            await self._reply(update, text, kb)

    async def on_button(self, update, context):
        if not self.allowed(update):
            return
        query = update.callback_query
        await query.answer()
        action, _, pid = (query.data or "").partition(":")
        try:
            await query.edit_message_reply_markup(None)  # a button works once
        except Exception:
            pass
        if action == "ok":
            text = await self._run_desk(update, self.desk.confirm, pid)
        else:
            text = await self._run_desk(update, self.desk.cancel, pid)
        await self._reply(update, text)

    async def on_exit(self, update, context):
        if self.allowed(update):
            await self._reply(update, await self._run_desk(update, self.desk.exit, list(getattr(context, "args", None) or [])))

    async def on_exitall(self, update, context):
        if self.allowed(update):
            await self._reply(update, await self._run_desk(update, self.desk.exit_all))

    async def on_pnl(self, update, context):
        if self.allowed(update):
            await self._reply(update, await self._run_desk(update, self.desk.pnl))

    async def on_trades(self, update, context):
        if self.allowed(update):
            await self._reply(update, await self._run_desk(update, self.desk.trades))

    async def on_help(self, update, context):
        if self.allowed(update):
            await self._reply(update, P.HELP)

    def handlers(self):
        cmds = {"entry": self.on_entry, "exit": self.on_exit, "exitall": self.on_exitall, "pnl": self.on_pnl,
                "trades": self.on_trades, "help": self.on_help, "start": self.on_help}
        return [CommandHandler(name, fn) for name, fn in cmds.items()] + [CallbackQueryHandler(self.on_button)]

    # ---------------------------------------------------------------- lifecycle
    def start(self):
        self.desk = self.make_desk(self.send)
        self._thread = threading.Thread(target=self._run, name="telegram-bot", daemon=True)
        self._thread.start()
        self._ticker = threading.Thread(target=self._tick_loop, name="telegram-desk", daemon=True)
        self._ticker.start()

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._startup())
        except Exception:
            log.exception("Telegram bot could not start (check TELEGRAM_BOT_TOKEN); the backend runs on without it")
            self._ready.set()
            return
        self._ready.set()
        self.loop.run_forever()
        try:
            self.loop.run_until_complete(self._shutdown())
        except Exception:
            log.exception("Telegram bot shutdown")
        self.loop.close()

    async def _startup(self):
        if self.app is None:
            self.app = Application.builder().token(self.token).build()
        for h in self.handlers():
            self.app.add_handler(h)
        await self.app.initialize()
        await self.app.start()
        await self.app.updater.start_polling(drop_pending_updates=True)
        log.info("Telegram paper bot polling (chat %s)", self.chat_id)

    async def _shutdown(self):
        if self.app.updater and self.app.updater.running:
            await self.app.updater.stop()
        if self.app.running:
            await self.app.stop()
        await self.app.shutdown()

    def _tick_loop(self):
        while not self._stopping.wait(TICK_SECONDS):
            try:
                self.desk.tick()
            except Exception:
                log.exception("desk tick failed")

    def stop(self):
        self._stopping.set()
        if self.loop is not None and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self._thread:
            self._thread.join(timeout=15)
