import logging
import asyncio
from gradio_client import Client
from telegram import Update, ChatMember
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    filters,
    CallbackContext,
)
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

# ---- Hugging Face Space Variables ----
HF_API_URL = os.getenv("HF_API_URL")
APP_PASSWORD = os.getenv("APP_PASSWORD")  # <--- Changed here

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

    if not await is_member(user_id, context):
        await update.message.reply_text(
            f"❌ Please join {CHANNEL_USERNAME} to use this bot.\n\n"
            f"Join here: https://t.me/premiumlinkers\n\n"
            f"After joining, send /start again."
        )
        return

    user_input = update.message.text

    try:
        logging.info("Calling Hugging Face Space...")
        client = Client(HF_API_URL)
        reply = await asyncio.to_thread(
            client.predict, user_input, APP_PASSWORD, api_name="/chat" # <--- Changed here
        )
        logging.info(f"HF API response: {reply}")
    except Exception as e:
        logging.error(f"HF API error: {e}") 
        reply = "Sorry, I couldn't generate a response. Please try again."

    await update.message.reply_text(reply)

# Chat command
async def chat_command(update: Update, context: CallbackContext):
    user_id = update.message.from_user.id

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

    try:
        logging.info("Calling Hugging Face Space from /chat command...")
        client = Client(HF_API_URL)
        reply = await asyncio.to_thread(
            client.predict, prompt, APP_PASSWORD, api_name="/chat" # <--- Changed here
        )
    except Exception as e:
        logging.error(f"HF API error (Command): {e}")
        reply = "Sorry, I couldn't generate a response. Please try again."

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