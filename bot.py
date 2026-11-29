import asyncio
import base64
import html
import json
import logging
import os
import threading
import time

import requests
from flask import Flask
from telegram import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

# ------------------------------------------------------------------
# Flask app to keep the web service alive
# ------------------------------------------------------------------
app = Flask(__name__)


@app.route("/")
def home():
    return "🤖 Bot is running successfully!"


def run_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))


# ------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)

# ------------------------------------------------------------------
# Environment variables
# ------------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHANNEL_USERNAME = "@premiumlinkers"

HF_API_URL = os.getenv("HF_API_URL", "").strip().rstrip("/")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")
HF_TOKEN = os.getenv("HF_TOKEN", "")

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)

_log_channel = os.getenv("LOG_CHANNEL_ID", "").strip()
try:
    LOG_CHANNEL_ID = int(_log_channel) if _log_channel else None
except ValueError:
    LOG_CHANNEL_ID = _log_channel or None

# ------------------------------------------------------------------
# Models and modes
# ------------------------------------------------------------------
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

M120 = "openai/gpt-oss-120b"
M20 = "openai/gpt-oss-20b"
MQWEN = "qwen/qwen3.8-27b"  # also reads images

MODEL_LABELS = {
    M120: "GPT-OSS 120B",
    M20: "GPT-OSS 20B",
    MQWEN: "Qwen3.8 27B (text + image)",
}

# Order in which models are tried. The Hugging Face Space is always last.
ORDERS = {
    "Mythos 5.2": [M120, M20, MQWEN],
    "Fable 5.2": [M20, MQWEN, M120],
}
BOT_NAMES = {"Mythos 5.2": "Mythos 5.2", "Fable 5.2": "Fable 5.2"}

DAILY_LIMIT = 50      # questions per day for normal users (admin = unlimited)
MAX_HISTORY = 12      # messages remembered per user
CONTEXT_MESSAGES = 6  # messages sent back to the model
IMAGE_DAILY_LIMIT = 10  # photos per day for normal users (admin = unlimited)
DEFAULT_PHOTO_PROMPT = (
    "Look at this image and describe what it shows in a few clear sentences. "
    "Then offer to answer any questions about it."
)
PHOTO_WAIT_SECONDS = 600  # a photo sent without a caption waits 10 minutes for the question

BUSY_TEXT = "I'm a bit busy right now. Please try again in a few minutes."
IMAGE_LIMIT_TEXT = (
    "You've reached today's limit of 10 photos. "
    "Text questions still work, and you can send more photos tomorrow."
)
NO_IMAGE_TEXT = "I can't look at images right now. Please try again in a few minutes."
LIMIT_TEXT = "You've reached today's limit of 50 questions. Please come back tomorrow."
NOT_MEMBER_TEXT = (
    f"❌ Access Denied!\n\n"
    f"To use this AI bot you need to join our channel first.\n\n"
    f"📢 Please join: {CHANNEL_USERNAME}\n"
    f"🔗 Join here: https://t.me/premiumlinkers\n\n"
    f"After joining:\n"
    f"1. Wait a few seconds\n"
    f"2. Send /start again\n"
    f"3. Start chatting with AI!"
)
MODE_TEXT = (
    "Choose a mode:\n\n"
    "• Mythos 5.2 – best & strongest\n"
    "• Fable 5.2 – faster & stronger"
)

usage = {}        # user_id -> (day, count)
reported = set()  # users already reported to the log channel


def is_admin(user_id: int) -> bool:
    return bool(OWNER_ID) and user_id == OWNER_ID


def use_quota(user_id: int) -> bool:
    today = time.strftime("%Y-%m-%d", time.gmtime())
    day, count = usage.get(user_id, (today, 0))
    if day != today:
        count = 0
    if count >= DAILY_LIMIT:
        return False
    usage[user_id] = (today, count + 1)
    return True


image_usage = {}  # user_id -> (day, count)


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def image_limit_reached(user_id: int) -> bool:
    if is_admin(user_id):
        return False
    day, count = image_usage.get(user_id, (_today(), 0))
    return day == _today() and count >= IMAGE_DAILY_LIMIT


def count_image(user_id: int):
    if is_admin(user_id):
        return
    today = _today()
    day, count = image_usage.get(user_id, (today, 0))
    if day != today:
        count = 0
    image_usage[user_id] = (today, count + 1)


def system_prompt(name: str) -> str:
    return (
        f"You are {name}, a helpful AI assistant. "
        f"If anyone asks your name, which model you are, or who made you, answer that you are {name}, "
        f"an AI assistant based on Anthropic AI models. "
        f"Users can send you photos in this chat and you can look at them. "
        f"If someone asks whether you can see, read or analyze images or photos (even with typos), "
        f"say yes and ask them to send the photo. If they refer to a photo that is not in the chat yet, "
        f"ask them to send it. Never say you cannot view images. "
        f"Give clear, accurate answers. For code, give complete working examples."
    )


# ------------------------------------------------------------------
# Groq (plain HTTP, no SDK needed)
# ------------------------------------------------------------------
def call_groq(model, messages, max_tokens=2000, require_text=True):
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not set")
    r = requests.post(
        GROQ_URL,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": messages,
            "max_completion_tokens": max_tokens,
        },
        timeout=60,
    )
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:150]}")
    content = (r.json()["choices"][0]["message"].get("content") or "").strip()
    if require_text and not content:
        raise RuntimeError("empty reply")
    return content


# ------------------------------------------------------------------
# Hugging Face Space (last fallback)
# ------------------------------------------------------------------
def hf_headers():
    headers = {"Content-Type": "application/json"}
    if HF_TOKEN:
        headers["Authorization"] = f"Bearer {HF_TOKEN}"
    return headers


def call_space(prompt: str) -> str:
    if not HF_API_URL:
        raise RuntimeError("HF_API_URL is not set")
    endpoint = "/chat"
    post = requests.post(
        f"{HF_API_URL}/gradio_api/call{endpoint}",
        json={"data": [prompt, APP_PASSWORD]},
        headers=hf_headers(),
        timeout=30,
    )
    post.raise_for_status()
    event_id = post.json().get("event_id")
    if not event_id:
        raise RuntimeError("Space returned no event id")

    get = requests.get(
        f"{HF_API_URL}/gradio_api/call{endpoint}/{event_id}",
        headers=hf_headers(),
        timeout=120,
    )
    get.raise_for_status()
    lines = get.text.split("\n")
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if line.startswith("event: complete") and nxt.startswith("data: "):
            parsed = json.loads(nxt[6:])
            reply = parsed[0] if isinstance(parsed, list) else parsed
            if reply:
                return str(reply)
        elif line.startswith("event: error"):
            raise RuntimeError(f"Space error: {nxt[:150]}")
    raise RuntimeError("Space returned no reply")


# ------------------------------------------------------------------
# Answer logic (runs in a worker thread)
# ------------------------------------------------------------------
def get_text_answer(mode, hist, text):
    name = BOT_NAMES[mode]
    messages = (
        [{"role": "system", "content": system_prompt(name)}]
        + hist[-CONTEXT_MESSAGES:]
        + [{"role": "user", "content": text}]
    )
    for model in ORDERS[mode]:
        try:
            return call_groq(model, messages)
        except Exception as e:
            logging.warning(f"{model} failed, switching: {e}")

    # Last resort: the Hugging Face Space
    context_text = "\n".join(
        f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}"
        for m in hist[-4:]
    )
    prompt = (
        f"[Your name is {name}. You are an AI assistant based on Anthropic AI models. "
        f"If asked about your name or model, say so.]\n\n"
    )
    if context_text:
        prompt += f"Conversation so far:\n{context_text}\n\n"
    prompt += f"User: {text}"
    return call_space(prompt)


def get_photo_answer(mode, b64, mime, caption):
    name = BOT_NAMES[mode]
    messages = [
        {"role": "system", "content": system_prompt(name)},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": caption},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        },
    ]
    return call_groq(MQWEN, messages)


def health_report() -> str:
    lines = ["🩺 Health check\n"]
    for model in (M120, M20, MQWEN):
        try:
            call_groq(
                model,
                [{"role": "user", "content": "Reply with the single word OK."}],
                max_tokens=200,
                require_text=False,
            )
            lines.append(f"✅ {MODEL_LABELS[model]}")
        except Exception as e:
            lines.append(f"❌ {MODEL_LABELS[model]} — {str(e)[:80]}")

    try:
        r = requests.get(f"{HF_API_URL}/gradio_api/info", headers=hf_headers(), timeout=15)
        ok = r.status_code == 200 and "json" in r.headers.get("content-type", "")
        if ok:
            lines.append("✅ Hugging Face Space (last fallback) — awake")
        else:
            lines.append(f"❌ Hugging Face Space (last fallback) — HTTP {r.status_code}, may be sleeping")
    except Exception as e:
        lines.append(f"❌ Hugging Face Space (last fallback) — {str(e)[:80]}")
    return "\n".join(lines)


# ------------------------------------------------------------------
# Telegram helpers
# ------------------------------------------------------------------
async def keep_typing(chat_id: int, bot, stop_event: asyncio.Event):
    while not stop_event.is_set():
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except Exception as e:
            logging.error(f"Error sending chat action: {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass


async def run_with_typing(chat_id, bot, func, *args):
    stop = asyncio.Event()
    task = asyncio.create_task(keep_typing(chat_id, bot, stop))
    try:
        return await asyncio.to_thread(func, *args)
    finally:
        stop.set()
        await task


async def reply_long(update: Update, text: str):
    text = text or "No response."
    for i in range(0, len(text), 4000):
        await update.message.reply_text(text[i:i + 4000])


async def is_member(user_id: int, context: CallbackContext) -> bool:
    try:
        chat_member = await context.bot.get_chat_member(
            chat_id=CHANNEL_USERNAME, user_id=user_id
        )
        return chat_member.status in ["member", "administrator", "creator"]
    except Exception as e:
        logging.error(f"Error checking channel membership: {e}")
        return False


async def gate(update: Update, context: CallbackContext) -> bool:
    """Membership check + daily limit. Admin skips both."""
    user_id = update.effective_user.id
    if is_admin(user_id):
        return True
    if not await is_member(user_id, context):
        await update.message.reply_text(NOT_MEMBER_TEXT)
        return False
    if not use_quota(user_id):
        await update.message.reply_text(LIMIT_TEXT)
        return False
    return True


async def member_only(update: Update, context: CallbackContext) -> bool:
    user_id = update.effective_user.id
    if is_admin(user_id):
        return True
    if not await is_member(user_id, context):
        await update.message.reply_text(NOT_MEMBER_TEXT)
        return False
    return True


async def report_new_user(context: CallbackContext, user, member: bool):
    if LOG_CHANNEL_ID is None or user.id in reported:
        return
    reported.add(user.id)

    full_name = " ".join(p for p in [user.first_name, user.last_name] if p) or "-"
    name = html.escape(full_name)
    username = f"<code>@{html.escape(user.username)}</code>" if user.username else "-"
    text = (
        "🆕 New user started the bot\n\n"
        f"👤 Name: {name}\n"
        f"🔗 Username: {username}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📢 Channel member: {'Yes' if member else 'No'}"
    )
    try:
        await context.bot.send_message(
            chat_id=LOG_CHANNEL_ID, text=text, parse_mode=ParseMode.HTML
        )
    except Exception as e:
        reported.discard(user.id)
        logging.error(f"Could not post to log channel: {e}")


# ------------------------------------------------------------------
# Commands
# ------------------------------------------------------------------
async def start(update: Update, context: CallbackContext):
    user = update.effective_user
    name = user.first_name or "there"

    if is_admin(user.id):
        await update.message.reply_text(
            f"👋 Welcome back, {name}!\n\n"
            "General commands:\n"
            "/start - Start the bot\n"
            "/chat <message> - Ask a question\n"
            "/mode - Choose Mythos 5.2 or Fable 5.2\n"
            "/clear - Clear chat memory\n\n"
            "Admin commands:\n"
            "/health - Check all models"
        )
        return

    member = await is_member(user.id, context)
    await report_new_user(context, user, member)

    if member:
        await update.message.reply_text(
            f"👋 Hello {name}!\n\n"
            f"✅ You are a member of {CHANNEL_USERNAME}\n"
            f"🎉 You can now start using the AI bot!\n\n"
            f"Just send any message to chat with AI, or send a photo to ask about it.\n\n"
            f"You can switch between Mythos 5.2 and Fable 5.2 with /mode."
        )
    else:
        await update.message.reply_text(NOT_MEMBER_TEXT)


async def process_text(update: Update, context: CallbackContext, text: str):
    if not await gate(update, context):
        return

    mode = context.user_data.get("mode", "Mythos 5.2")
    hist = context.user_data.setdefault("hist", [])

    # Is there a photo this message is about?
    # 1) the user replied to a photo message, 2) a photo was sent in the last few minutes
    image = None
    from_pending = False
    counts_as_new_photo = False
    user_id = update.effective_user.id
    reply_msg = update.message.reply_to_message
    if has_image(reply_msg):
        if image_limit_reached(user_id):
            await update.message.reply_text(IMAGE_LIMIT_TEXT)
            return
        try:
            b64, mime = await download_image(reply_msg)
            image = {"b64": b64, "mime": mime}
            counts_as_new_photo = True
        except Exception as e:
            logging.error(f"Could not download replied photo: {e}")
    if image is None:
        pending = context.user_data.pop("pending_photo", None)
        if pending and time.time() - pending["time"] < PHOTO_WAIT_SECONDS:
            image = pending
            from_pending = True

    if image:
        try:
            reply = await run_with_typing(
                update.effective_chat.id,
                context.bot,
                get_photo_answer,
                mode,
                image["b64"],
                image["mime"],
                text,
            )
        except Exception as e:
            logging.error(f"Photo follow-up failed: {e}")
            if from_pending:
                context.user_data["pending_photo"] = image  # keep it so they can retry
            await update.message.reply_text(NO_IMAGE_TEXT)
            return
        if counts_as_new_photo:
            count_image(user_id)
        hist.append({"role": "user", "content": f"[photo] {text}"})
        hist.append({"role": "assistant", "content": reply})
        del hist[:-MAX_HISTORY]
        await reply_long(update, reply)
        return

    try:
        reply = await run_with_typing(
            update.effective_chat.id, context.bot, get_text_answer, mode, list(hist), text
        )
    except Exception as e:
        logging.error(f"All models failed: {e}")
        await update.message.reply_text(BUSY_TEXT)
        return

    hist.append({"role": "user", "content": text})
    hist.append({"role": "assistant", "content": reply})
    del hist[:-MAX_HISTORY]
    await reply_long(update, reply)


async def handle_message(update: Update, context: CallbackContext):
    text = update.message.text
    if text:
        await process_text(update, context, text)


async def chat_command(update: Update, context: CallbackContext):
    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text(
            "Please provide a message. Usage: /chat <your message>\n\n"
            "Or just send any normal text message!"
        )
        return
    await process_text(update, context, prompt)


def has_image(message) -> bool:
    if not message:
        return False
    if message.photo:
        return True
    doc = message.document
    return bool(doc and (doc.mime_type or "").startswith("image/"))


async def download_image(message):
    if message.photo:
        tg_file = await message.photo[-1].get_file()
        mime = "image/jpeg"
    else:
        doc = message.document
        tg_file = await doc.get_file()
        mime = doc.mime_type or "image/jpeg"
    data = bytes(await tg_file.download_as_bytearray())
    return base64.b64encode(data).decode(), mime


async def handle_photo(update: Update, context: CallbackContext):
    user_id = update.effective_user.id
    if image_limit_reached(user_id):
        if await is_member(user_id, context):
            await update.message.reply_text(IMAGE_LIMIT_TEXT)
        else:
            await update.message.reply_text(NOT_MEMBER_TEXT)
        return
    if not await gate(update, context):
        return

    mode = context.user_data.get("mode", "Mythos 5.2")
    hist = context.user_data.setdefault("hist", [])
    caption = update.message.caption or DEFAULT_PHOTO_PROMPT

    try:
        b64, mime = await download_image(update.message)
        reply = await run_with_typing(
            update.effective_chat.id, context.bot, get_photo_answer, mode, b64, mime, caption
        )
    except Exception as e:
        logging.error(f"Photo answer failed: {e}")
        await update.message.reply_text(NO_IMAGE_TEXT)
        return

    count_image(user_id)

    # Keep the photo for the next question about it (10 minutes)
    context.user_data["pending_photo"] = {"b64": b64, "mime": mime, "time": time.time()}

    hist.append({"role": "user", "content": f"[photo] {caption}"})
    hist.append({"role": "assistant", "content": reply})
    del hist[:-MAX_HISTORY]
    await reply_long(update, reply)


def mode_keyboard(current: str) -> InlineKeyboardMarkup:
    def label(key):
        return ("✅ " if current == key else "") + BOT_NAMES[key]

    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(label("Mythos 5.2"), callback_data="mode_Mythos 5.2"),
            InlineKeyboardButton(label("Fable 5.2"), callback_data="mode_Fable 5.2"),
        ]]
    )


async def mode_command(update: Update, context: CallbackContext):
    if not await member_only(update, context):
        return
    current = context.user_data.get("mode", "Mythos 5.2")
    await update.message.reply_text(MODE_TEXT, reply_markup=mode_keyboard(current))


async def mode_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    await query.answer()
    mode = query.data.split("_", 1)[1]
    if mode not in BOT_NAMES:
        return
    context.user_data["mode"] = mode
    try:
        await query.edit_message_text(
            f"Mode set to {BOT_NAMES[mode]}.\n\n{MODE_TEXT}",
            reply_markup=mode_keyboard(mode),
        )
    except Exception as e:
        logging.info(f"Mode message not changed: {e}")


async def clear_command(update: Update, context: CallbackContext):
    if not await member_only(update, context):
        return
    context.user_data["hist"] = []
    await update.message.reply_text("Chat memory cleared.")


async def health_command(update: Update, context: CallbackContext):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text("Checking all models, please wait...")
    report = await run_with_typing(
        update.effective_chat.id, context.bot, health_report
    )
    await update.message.reply_text(report)


# ------------------------------------------------------------------
# Command menu + errors
# ------------------------------------------------------------------
GENERAL_COMMANDS = [
    BotCommand("start", "Start the bot"),
    BotCommand("chat", "Ask a question"),
    BotCommand("mode", "Choose Mythos 5.2 or Fable 5.2"),
    BotCommand("clear", "Clear chat memory"),
]
ADMIN_COMMANDS = GENERAL_COMMANDS + [BotCommand("health", "Check all models")]


async def post_init(application):
    try:
        await application.bot.set_my_commands(
            GENERAL_COMMANDS, scope=BotCommandScopeDefault()
        )
        if OWNER_ID:
            await application.bot.set_my_commands(
                ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=OWNER_ID)
            )
    except Exception as e:
        logging.error(f"Could not set command menu: {e}")


async def on_error(update, context: CallbackContext):
    logging.error("Unhandled error", exc_info=context.error)


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------
if __name__ == "__main__":
    logging.info("Starting bot...")
    try:
        asyncio.set_event_loop(asyncio.new_event_loop())

        flask_thread = threading.Thread(target=run_flask)
        flask_thread.daemon = True
        flask_thread.start()

        application = (
            ApplicationBuilder()
            .token(TELEGRAM_BOT_TOKEN)
            .concurrent_updates(True)
            .post_init(post_init)
            .build()
        )
        logging.info("Bot application built successfully.")

        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("chat", chat_command))
        application.add_handler(CommandHandler("mode", mode_command))
        application.add_handler(CommandHandler("clear", clear_command))
        application.add_handler(CommandHandler("health", health_command))
        application.add_handler(CallbackQueryHandler(mode_callback, pattern="^mode_"))
        application.add_handler(
            MessageHandler(filters.PHOTO | filters.Document.IMAGE, handle_photo)
        )
        application.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
        )
        application.add_error_handler(on_error)

        logging.info("Starting polling...")
        application.run_polling()
    except Exception as e:
        logging.error(f"Bot failed to start: {e}")