import os
import sqlite3
import logging
from datetime import datetime, timezone

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.error import TelegramError, Forbidden, BadRequest
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ChatJoinRequestHandler, ContextTypes, filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "8726267646").strip()
DB_PATH = os.getenv("DB_PATH", "livechat.sqlite3")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is missing.")
if not OWNER_ID_RAW.isdigit():
    raise RuntimeError("OWNER_ID must be your numeric Telegram user ID.")
OWNER_ID = int(OWNER_ID_RAW)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("verified-livechat")

# Per-admin temporary panel actions. Persistent data is stored in SQLite.
pending = {}


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY,
            added_by INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS channels (
            chat_id TEXT PRIMARY KEY,
            title TEXT,
            invite_link TEXT
        );
        CREATE TABLE IF NOT EXISTS reply_map (
            admin_message_id INTEGER NOT NULL,
            admin_chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY(admin_message_id, admin_chat_id)
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """)
        cols = [r[1] for r in con.execute("PRAGMA table_info(channels)").fetchall()]
        if "invite_link" not in cols:
            con.execute("ALTER TABLE channels ADD COLUMN invite_link TEXT")
        con.execute(
            "INSERT OR IGNORE INTO admins(user_id, added_by, created_at) VALUES(?,?,?)",
            (OWNER_ID, OWNER_ID, datetime.now(timezone.utc).isoformat())
        )


def is_admin(uid):
    with connect() as con:
        return con.execute("SELECT 1 FROM admins WHERE user_id=?", (uid,)).fetchone() is not None


def all_admins():
    with connect() as con:
        return [r["user_id"] for r in con.execute("SELECT user_id FROM admins").fetchall()]


def all_users():
    with connect() as con:
        return [r["user_id"] for r in con.execute("SELECT user_id FROM users").fetchall()]


def channels():
    with connect() as con:
        return con.execute("SELECT chat_id,title,invite_link FROM channels ORDER BY title").fetchall()


def save_user(user):
    with connect() as con:
        con.execute("""
            INSERT INTO users(user_id, username, full_name, created_at)
            VALUES(?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name
        """, (user.id, user.username, user.full_name, datetime.now(timezone.utc).isoformat()))


def save_route(message_id, admin_id, user_id):
    with connect() as con:
        con.execute(
            "INSERT OR REPLACE INTO reply_map VALUES(?,?,?)",
            (message_id, admin_id, user_id)
        )


def find_route(message_id, admin_id):
    with connect() as con:
        row = con.execute(
            "SELECT user_id FROM reply_map WHERE admin_message_id=? AND admin_chat_id=?",
            (message_id, admin_id)
        ).fetchone()
        return row["user_id"] if row else None


def get_setting(key, default):
    with connect() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with connect() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value)
        )


def welcome_text(user):
    template = get_setting(
        "welcome_text",
        "🎉 স্বাগতম, {first_name}!\\n\\nআপনি এখন সরাসরি আমাদের Admin-কে মেসেজ করতে পারবেন। "
        "যেকোনো লেখা, ছবি, ভিডিও, ভয়েস বা ফাইল পাঠান।"
    )
    return template.replace("{first_name}", user.first_name or "বন্ধু")


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Verification Channel", callback_data="channels")],
        [InlineKeyboardButton("✏️ Verification Text", callback_data="edit_verify_text")],
        [InlineKeyboardButton("🎉 Welcome Message", callback_data="edit_welcome")],
        [InlineKeyboardButton("📣 Broadcast", callback_data="broadcast")],
        [InlineKeyboardButton("➕ Add Admin", callback_data="addadmin")],
        [InlineKeyboardButton("📊 Statistics", callback_data="stats")],
        [InlineKeyboardButton("❔ Help", callback_data="help")]
    ])


def channel_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Add channel", callback_data="channel_add")],
        [InlineKeyboardButton("➖ Remove channel", callback_data="channel_remove")],
        [InlineKeyboardButton("📋 List channels", callback_data="channel_list")],
        [InlineKeyboardButton("⬅️ Back", callback_data="panel")]
    ])


def verify_keyboard():
    rows = []
    for ch in channels():
        label = ch["title"] or ch["chat_id"]
        target = ch["chat_id"]
        if target.startswith("@"):
            url = "https://t.me/" + target[1:]
            rows.append([InlineKeyboardButton("📢 Join " + label, url=url)])
        elif ch["invite_link"]:
            rows.append([InlineKeyboardButton("📢 Request to Join " + label, url=ch["invite_link"])])
        else:
            rows.append([InlineKeyboardButton("📢 Open channel " + label, callback_data="verify_info")])
    rows.append([InlineKeyboardButton("✅ Verify membership", callback_data="verify")])
    return InlineKeyboardMarkup(rows)


async def is_verified(bot, user_id):
    configured_channels = channels()
    if not configured_channels:
        return False
    for ch in configured_channels:
        try:
            member = await bot.get_chat_member(chat_id=ch["chat_id"], user_id=user_id)
            if member.status in ("left", "kicked"):
                return False
        except (TelegramError, BadRequest) as exc:
            log.warning("Channel membership check failed for %s: %s", ch["chat_id"], exc)
            return False
    return True


async def send_verification(message):
    text = get_setting(
        "verification_text",
        "🔐 Channel Verification Required\\n\\n"
        "বট ব্যবহার করতে নিচের Private Channel-এ Join Request পাঠান। "
        "Request Auto Approve হলে ফিরে এসে Verify membership চাপুন।"
    )
    await message.reply_text(text, reply_markup=verify_keyboard())


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if is_admin(user.id):
        await update.effective_message.reply_text(
            "👑 Admin Control Panel\\n\\n"
            "ইউজারের মেসেজে Reply করে উত্তর দিন। নিচের বাটন দিয়ে বট পরিচালনা করুন।",
            reply_markup=main_menu()
        )
        return
    save_user(user)
    if not await is_verified(context.bot, user.id):
        await send_verification(update.effective_message)
        return
    await update.effective_message.reply_text(welcome_text(user))


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.effective_message.reply_text("👑 Admin Control Panel", reply_markup=main_menu())


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    data = q.data

    if data == "verify":
        save_user(q.from_user)
        if await is_verified(context.bot, uid):
            await q.edit_message_text(welcome_text(q.from_user))
        else:
            await q.answer("এখনো সব চ্যানেলে Join পাওয়া যায়নি।", show_alert=True)
        return

    if data == "verify_info":
        await q.answer("Private channel হলে invite link দিয়ে Join করুন।", show_alert=True)
        return

    if not is_admin(uid):
        await q.answer("এই প্যানেল ব্যবহারের অনুমতি নেই।", show_alert=True)
        return

    if data == "panel":
        await q.edit_message_text("👑 Admin Control Panel", reply_markup=main_menu())
    elif data == "edit_verify_text":
        pending[uid] = "verification_text"
        current = get_setting("verification_text", "🔐 Channel Verification Required\\n\\nবট ব্যবহার করতে নিচের Private Channel-এ Join Request পাঠান। Request Auto Approve হলে ফিরে এসে Verify membership চাপুন।")
        await q.edit_message_text(
            "✏️ Verification-এর উপরের লেখা পরিবর্তন করুন।\\n"
            "এখন নতুন লেখাটি পাঠান।\\n\\nবর্তমান লেখা:\\n" + current +
            "\\n\\nবাতিল করতে /cancel লিখুন।"
        )
    elif data == "edit_welcome":
        pending[uid] = "welcome_text"
        current = get_setting("welcome_text", "🎉 স্বাগতম, {first_name}!\\n\\nআপনি এখন Admin-কে মেসেজ করতে পারবেন।")
        await q.edit_message_text(
            "🎉 Welcome Message পরিবর্তন করুন।\\n"
            "নতুন মেসেজ পাঠান। {first_name} লিখলে ইউজারের নাম বসবে।\\n\\nবর্তমান লেখা:\\n" + current +
            "\\n\\nবাতিল করতে /cancel লিখুন।"
        )
    elif data == "channels":
        await q.edit_message_text("📢 Verification Channel Manager", reply_markup=channel_menu())
    elif data == "channel_add":
        pending[uid] = "channel_add"
        await q.edit_message_text(
            "চ্যানেল যোগ করতে পরের মেসেজে Channel Username বা Chat ID পাঠান।\n"
            "উদাহরণ: @mychannel অথবা -1001234567890\n\n"
            "বটকে ওই চ্যানেলে Admin করতে হবে।"
        )
    elif data == "channel_remove":
        rows = []
        for ch in channels():
            rows.append([InlineKeyboardButton(
                f"❌ {ch['title'] or ch['chat_id']}",
                callback_data="delch:" + ch["chat_id"]
            )])
        rows.append([InlineKeyboardButton("⬅️ Back", callback_data="channels")])
        await q.edit_message_text(
            "যে চ্যানেলটি সরাতে চান সেটি নির্বাচন করুন।",
            reply_markup=InlineKeyboardMarkup(rows)
        )
    elif data.startswith("delch:"):
        chat_id = data[6:]
        with connect() as con:
            con.execute("DELETE FROM channels WHERE chat_id=?", (chat_id,))
        await q.edit_message_text("✅ চ্যানেল সরানো হয়েছে।", reply_markup=channel_menu())
    elif data == "channel_list":
        chs = channels()
        text = "📋 Verification Channels\n\n" + ("\n".join(
            f"• {c['title'] or c['chat_id']} — `{c['chat_id']}`" for c in chs
        ) if chs else "এখনো কোনো চ্যানেল যোগ করা হয়নি।")
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=channel_menu())
    elif data == "broadcast":
        pending[uid] = "broadcast"
        await q.edit_message_text(
            "📣 Broadcast Mode\n\nএখন যে মেসেজটি সব ইউজারকে পাঠাতে চান সেটি পাঠান। "
            "Text, photo, video, document ইত্যাদি পাঠানো যাবে।\n\n"
            "বাতিল করতে /cancel লিখুন।"
        )
    elif data == "addadmin":
        if uid != OWNER_ID:
            await q.answer("শুধু মূল Owner নতুন Admin যোগ করতে পারবেন।", show_alert=True)
            return
        pending[uid] = "addadmin"
        await q.edit_message_text(
            "নতুন Admin-এর Numeric Telegram User ID পাঠান।\n"
            "শুধু বিশ্বস্ত ব্যক্তিকে Admin করুন।\n\nবাতিল করতে /cancel লিখুন।"
        )
    elif data == "stats":
        with connect() as con:
            u = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            a = con.execute("SELECT COUNT(*) n FROM admins").fetchone()["n"]
            c = con.execute("SELECT COUNT(*) n FROM channels").fetchone()["n"]
        await q.edit_message_text(
            f"📊 Bot Statistics\n\n👥 Users: {u}\n👑 Admins: {a}\n📢 Verification channels: {c}",
            reply_markup=main_menu()
        )
    elif data == "help":
        await q.edit_message_text(
            "Help:\n• ইউজারের মেসেজে Reply দিন।\n"
            "• Channel Manager থেকে চ্যানেল যোগ/সরান।\n"
            "• Broadcast দিয়ে সব ইউজারকে মেসেজ পাঠান।\n"
            "• Add Admin শুধু Owner ব্যবহার করতে পারবেন।\n"
            "• /cancel দিয়ে চলমান Admin action বাতিল করুন।",
            reply_markup=main_menu()
        )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pending.pop(update.effective_user.id, None)
    await update.effective_message.reply_text("চলমান কাজ বাতিল হয়েছে।")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return

    # Admin action flows
    if is_admin(user.id):
        action = pending.get(user.id)
        if action in ("verification_text", "welcome_text"):
            if not msg.text:
                await msg.reply_text("অনুগ্রহ করে Text Message পাঠান।")
                return
            key = "verification_text" if action == "verification_text" else "welcome_text"
            set_setting(key, msg.text)
            pending.pop(user.id, None)
            await msg.reply_text("✅ মেসেজ সফলভাবে আপডেট হয়েছে। /panel দিয়ে প্যানেলে ফিরুন।")
            return
        if action == "channel_add":
            chat_id = (msg.text or "").strip()
            if not chat_id or not (chat_id.startswith("@") or chat_id.lstrip("-").isdigit()):
                await msg.reply_text("সঠিক @channelusername অথবা numeric Chat ID পাঠান।")
                return
            try:
                chat = await context.bot.get_chat(chat_id)
                me = await context.bot.get_chat_member(chat.id, context.bot.id)
                if me.status not in ("administrator", "creator"):
                    await msg.reply_text("আগে বটকে ওই চ্যানেলে Admin করুন, তারপর আবার চেষ্টা করুন।")
                    return
                invite = await context.bot.create_chat_invite_link(
                    chat_id=chat.id,
                    name="Bot verification",
                    creates_join_request=True
                )
                with connect() as con:
                    con.execute(
                        "INSERT OR REPLACE INTO channels(chat_id,title,invite_link) VALUES(?,?,?)",
                        (str(chat.id), chat.title or chat.username or str(chat.id), invite.invite_link)
                    )
                pending.pop(user.id, None)
                await msg.reply_text(
                    f"✅ Verification channel যোগ হয়েছে: {chat.title}\n"
                    "🔗 Join Request link তৈরি হয়েছে। ইউজার Request পাঠালে বট Auto Approve করবে।\n"
                    "এখন /panel দিয়ে প্যানেল খুলুন।"
                )
            except TelegramError as exc:
                await msg.reply_text(
                    "চ্যানেল পাওয়া যায়নি বা বটের প্রয়োজনীয় Admin access নেই। "
                    "চ্যানেল Public হলে @username দিন; Private হলে numeric Chat ID দিন।"
                )
                log.warning("Channel add failed: %s", exc)
            return

        if action == "addadmin":
            if user.id != OWNER_ID:
                pending.pop(user.id, None)
                return
            raw = (msg.text or "").strip()
            if not raw.isdigit():
                await msg.reply_text("Numeric User ID দিন।")
                return
            new_id = int(raw)
            with connect() as con:
                con.execute(
                    "INSERT OR IGNORE INTO admins(user_id,added_by,created_at) VALUES(?,?,?)",
                    (new_id, user.id, datetime.now(timezone.utc).isoformat())
                )
            pending.pop(user.id, None)
            await msg.reply_text(f"✅ Admin যোগ করা হয়েছে: {new_id}")
            try:
                await context.bot.send_message(
                    new_id, "👑 আপনাকে এই বটের Admin করা হয়েছে। /start দিয়ে Admin Panel খুলুন।"
                )
            except TelegramError:
                await msg.reply_text("নোট: নতুন Admin-কে আগে বটের /start চাপতে হবে।")
            return

        if action == "broadcast":
            pending.pop(user.id, None)
            targets = all_users()
            ok = 0
            failed = 0
            status = await msg.reply_text(f"📣 Broadcast শুরু হয়েছে... মোট {len(targets)} জন")
            for target in targets:
                try:
                    await context.bot.copy_message(
                        chat_id=target, from_chat_id=msg.chat_id, message_id=msg.message_id
                    )
                    ok += 1
                except TelegramError:
                    failed += 1
            await status.edit_text(
                f"✅ Broadcast শেষ\n\nসফল: {ok}\nব্যর্থ: {failed}"
            )
            return

        # Admin replies by replying to a forwarded user message.
        if msg.reply_to_message:
            target_id = find_route(msg.reply_to_message.message_id, user.id)
            if target_id:
                try:
                    await context.bot.copy_message(
                        chat_id=target_id, from_chat_id=msg.chat_id, message_id=msg.message_id
                    )
                    await msg.reply_text("✅ ইউজারের কাছে পাঠানো হয়েছে।")
                except TelegramError:
                    await msg.reply_text("❌ পাঠানো যায়নি। ইউজার বট Block করে থাকতে পারেন।")
                return
        # Don't treat ordinary admin chat messages as user messages.
        await msg.reply_text("Admin Panel: /panel\nইউজারকে উত্তর দিতে তার ফরোয়ার্ড করা মেসেজে Reply দিন।")
        return

    # User message flow: check verification every time.
    save_user(user)
    if not await is_verified(context.bot, user.id):
        await send_verification(msg)
        return

    info = (
        "📩 নতুন মেসেজ\n"
        f"👤 নাম: {user.full_name}\n"
        f"🆔 User ID: {user.id}\n"
        f"🔗 Username: @{user.username}" if user.username else
        f"📩 নতুন মেসেজ\n👤 নাম: {user.full_name}\n🆔 User ID: {user.id}\n🔗 Username: নেই"
    )
    delivered = 0
    for admin_id in all_admins():
        try:
            notice = await context.bot.send_message(admin_id, info)
            copied = await context.bot.copy_message(
                chat_id=admin_id, from_chat_id=msg.chat_id, message_id=msg.message_id
            )
            save_route(notice.message_id, admin_id, user.id)
            save_route(copied.message_id, admin_id, user.id)
            delivered += 1
        except TelegramError as exc:
            log.warning("Could not forward to admin %s: %s", admin_id, exc)
    if delivered:
        await msg.reply_text("✅ আপনার মেসেজ Admin-এর কাছে পাঠানো হয়েছে।")
    else:
        await msg.reply_text("দুঃখিত, এই মুহূর্তে Admin-কে মেসেজ পাঠানো যাচ্ছে না।")



async def handle_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    request = update.chat_join_request
    if not request:
        return
    chat_id = str(request.chat.id)
    configured = {str(ch["chat_id"]) for ch in channels()}
    if chat_id not in configured:
        return
    try:
        await context.bot.approve_chat_join_request(
            chat_id=request.chat.id,
            user_id=request.from_user.id
        )
        log.info("Auto-approved join request: user=%s channel=%s",
                 request.from_user.id, chat_id)
        try:
            await context.bot.send_message(
                chat_id=request.from_user.id,
                text="✅ আপনার Join Request অনুমোদন করা হয়েছে। এখন বটে ফিরে এসে Verify membership চাপুন।"
            )
        except TelegramError:
            pass
    except TelegramError as exc:
        log.exception("Could not auto-approve join request: %s", exc)


async def post_init(app):
    # Make bot commands discoverable in Telegram.
    from telegram import BotCommand
    await app.bot.set_my_commands([
        BotCommand("start", "Start the bot"),
        BotCommand("panel", "Open admin panel"),
        BotCommand("cancel", "Cancel current admin action"),
        BotCommand("help", "Help")
    ])


def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("help", panel))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(ChatJoinRequestHandler(handle_join_request))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))
    log.info("Verified Telegram live-chat bot started.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
