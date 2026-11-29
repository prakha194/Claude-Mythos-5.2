# Claude-Mythos-5.2

# 🤖 Telegram AI Chatbot with Channel Gatekeeper

A fully functional, asynchronous Telegram bot that uses a Hugging Face Space backend to generate AI responses. It requires users to join a specific Telegram channel before they can chat, features a live "typing..." indicator, and includes a Flask keep-alive server for free hosting platforms like Render.

## ✨ Features

- **🔒 Channel Membership Gatekeeper:** Automatically checks if a user is a member of your Telegram channel before granting access.
- **🤖 Hugging Face Integration:** Connects to a custom Hugging Face Gradio Space using raw HTTP requests (bypasses `gradio_client` timeout bugs).
- **💬 Live Typing Indicator:** Refreshes the `TYPING` status every 4 seconds, so the user knows the AI is working, even if the Hugging Face Space is waking up from sleep.
- **🛡️ ZeroGPU Quota Bypass:** Uses your personal Hugging Face Token (`HF_TOKEN`) to prevent anonymous rate-limits and ensure high availability.
- **🌐 Flask Keep-Alive:** Runs a lightweight Flask server in a background thread to prevent free hosting tiers (like Render) from putting the bot to sleep.

## 🛠️ Tech Stack

- **Python 3.11+**
- **python-telegram-bot** (v21.11.1+)
- **Flask** (Keep-alive server)
- **Requests** (Hugging Face API communication)

## 📂 Project Structure

- `bot.py` - The main bot code (handlers, AI logic, Flask server).
- `requirements.txt` - Python dependencies.
- `Procfile` - Process definition for hosting (e.g., Render/Heroku).
- `runtime.txt` - Python version specification for the host.

## ⚙️ Environment Variables

You must set the following environment variables on your hosting platform (e.g., Render) or locally in a `.env` file.

| Variable | Description | Example |
| :--- | :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Your bot's API token from [@BotFather](https://t.me/BotFather). | `123456:ABC-DEF...` |
| `CHANNEL_USERNAME` | The Telegram channel users must join. | `@premiumlinkers` |
| `HF_API_URL` | The URL of your Hugging Face Space. | `https://your-space.hf.space` |
| `APP_PASSWORD` | The password required by your Space's `/chat` API. | `mypassword123` |
| `HF_TOKEN` | Your Hugging Face Access Token (to bypass ZeroGPU limits). | `hf_abcdefghijklmnop...` |

## 🚀 Deployment on Render

1. **Push to GitHub:** Upload these files to a GitHub repository.
2. **Create a Web Service on Render:** Connect your GitHub repo.
3. **Configure Render:**
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python bot.py`
4. **Add Environment Variables:** Go to the "Environment" tab in Render and add all the variables listed above.
5. **Deploy:** Click "Manual Deploy" and wait for it to go Live.

*(Note: It is highly recommended to set `PYTHON_VERSION` to `3.11.9` in Render's environment variables to avoid compatibility issues with newer Python releases).*

## 🤖 Bot Commands

Once deployed, you can set these commands in [@BotFather](https://t.me/BotFather) using `/setcommands`:

```text
start - Start the bot and verify channel membership
chat - Chat with the AI