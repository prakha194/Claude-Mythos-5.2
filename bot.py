import logging
import asyncio
import requests
import json
from telegram import Update, ChatMember
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
    CallbackContext,
)
from telegram.constants import ChatAction  # <--- NEW IMPORT
import os
from flask import Flask
import threading

# Flask app to keep web service alive
app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 Bot is running successfully!"

def run_flask():
    app.run(host='0.0.0.0', port=10000)

# Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)

# Load environment variables
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHANNEL_USERNAME = "@premiumlinkers"
HF_API_URL = os.getenv("HF_API_URL", "").strip().rstrip("/")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")

# ---- NEW: Background loop to keep "typing..." alive ----
async def keep_typing(chat_id: int, bot, stop_event: asyncio.Event):
    while not stop_event.is_set():
        try:
            # Telegram clears the typing indicator after ~5 seconds, so we refresh every 4s
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            await asyncio.sleep(4)
        except Exception as e:
            logging.error(f"Error sending chat action: {e}")
            await asyncio.sleep(1)

# ---- Hugging Face HTTP Request ----
def call_mahi_bot(prompt: str) -> str:
    endpoint = "/chat"
    post_url = f"{HF_API_URL}/gradio_api/call{endpoint}"
    
    payload = {"data": [prompt, APP_PASSWORD]}
    try:
        post_res = requests.post(post_url, json=payload, timeout=30)
        post_res.raise_for_status()
        event_id = post_res.json().get("event_id")
        if not event_id:
            return "Error: No event ID returned from Hugging Face."
    except Exception as e:
        logging.error(f"HF POST error: {e}")
        return f"Error connecting to AI: {e}"

    get_url = f"{HF_API_URL}/gradio_api/call{endpoint}/{event_id}"
    try:
        get_res = requests.get(get_url, timeout=120) 
        get_res.raise_for_status()
        text = get_res.text
        
        lines = text.split("\n")
        reply = "No response generated."
        for i, line in enumerate(lines):
            if line.startswith("event: complete"):
                data_line = lines[i + 1]
                if data_line.startswith("data: "):
                    parsed = json.loads(data_line[6:])
                    reply = parsed[0] if isinstance(parsed, list) else parsed
                    break
            elif line.startswith("event: error"):
                data_line = lines[i + 1]
                if data_line.startswith("data: "):
                    parsed = json.loads(data_line[6:])
                    return f"AI Error: {parsed}"
        return reply
    except Exception as e:
        logging.error(f"HF GET error: {e}")
        return f"Error waiting for AI: {e}"

# Function to check channel membership
async def is_member(user_id: int, context: CallbackContext) -> bool:
    try:
        chat_member = await context.bot.get_chat_member(chat_id=CHANNEL_USERNAME, user_id=user_id)
        return chat_member.status in ['member', 'administrator', 'creator']
    except Exception as e:
        logging.error(f"Error checking channel membership: {e}")
        return False

# Start command
async def start(update: Update, context: CallbackContext):
    user_id = update.message.from_user.id
    user_name = update.message.from_user.first_name

    if await is_member(user_id, context):
        await update.message.reply_text(
            f"👋 Hello {user_name}!\n\n"
            f"✅ You are a member of {CHANNEL_USERNAME}\n"
            f"🎉 You can now start using the AI bot!\n\n"
            f"**Just send any message to chat with AI!**"
        )
    else:
        await update.message.reply_text(
            f"❌ Access Denied!\n\n"
            f"Hello {user_name}, to use this AI bot you need to join our channel first.\n\n"
            f"📢 **Please join:** {CHANNEL_USERNAME}\n"
            f"🔗 Join here: https://t.me/premiumlinkers\n\n"
            f"**After joining:**\n"
            f"1. Wait a few seconds\n"
            f"2. Send /start again\n"
            f"3. Start chatting with AI!"
        )

# Handle messages
async def handle_message(update: Update, context: CallbackContext):
    user_id = update.message.from_user.id
    chat_id = update.message.chat_id

    if not await is_member(user_id, context):
        await update.message.reply_text(
            f"❌ Please join {CHANNEL_USERNAME} to use this bot.\n\n"
            f"Join here: https://t.me/premiumlinkers\n\n"
            f"After joining, send /start again."
        )
        return

    user_input = update.message.text
    logging.info("Calling Hugging Face via HTTP requests...")
    
    # --- TYPING INDICATOR START ---
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(keep_typing(chat_id, context.bot, stop_typing))
    
    try:
        reply = await asyncio.to_thread(call_mahi_bot, user_input)
    finally:
        # --- TYPING INDICATOR STOP ---
        stop_typing.set()
        await typing_task 
        
    await update.message.reply_text(reply)

# Chat command
async def chat_command(update: Update, context: CallbackContext):
    user_id = update.message.from_user.id
    chat_id = update.message.chat_id

    if not await is_member(user_id, context):
        await update.message.reply_text(
            f"❌ Please join {CHANNEL_USERNAME} to use this bot.\n\n"
            f"Join here: https://t.me/premiumlinkers"
        )
        return

    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text("Please provide a message. Usage: /chat <your message>\n\nOr just send any normal text message!")
        return

    logging.info("Calling Hugging Face from /chat command...")
    
    # --- TYPING INDICATOR START ---
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(keep_typing(chat_id, context.bot, stop_typing))
    
    try:
        reply = await asyncio.to_thread(call_mahi_bot, prompt)
    finally:
        # --- TYPING INDICATOR STOP ---
        stop_typing.set()
        await typing_task
        
    await update.message.reply_text(reply)

# Main function
if __name__ == "__main__":
    logging.info("Starting bot...")
    try:
        asyncio.set_event_loop(asyncio.new_event_loop())

        flask_thread = threading.Thread(target=run_flask)
        flask_thread.daemon = True
        flask_thread.start()

        application = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
        logging.info("Bot application built successfully.")

        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("chat", chat_command)) 
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

        logging.info("Starting polling...")
        application.run_polling()
    except Exception as e:
        logging.error(f"Bot failed to start: {e}")