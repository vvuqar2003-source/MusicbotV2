import os
import logging
import asyncio
import json

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)
import yt_dlp

# Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Downloads folder
os.makedirs("downloads", exist_ok=True)

BOT_TOKEN = os.environ.get("BOT_TOKEN")

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
COOKIES_FILE = os.path.join(BASE_DIR, "cookies.txt")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _format_duration(seconds):
    if seconds is None:
        return "?:??"
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def _search_youtube(query: str) -> list[dict]:
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "default_search": "ytsearch5",
        "cookiefile": COOKIES_FILE,
        "js_runtimes": {"node": {}},
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"ytsearch5:{query}", download=False)
    results = []
    for entry in info.get("entries", []):
        results.append(
            {
                "title": entry.get("title", "Bilinmiyor"),
                "url": entry.get("url", ""),
                "duration": entry.get("duration"),
                "uploader": entry.get("uploader", "Bilinmiyor"),
            }
        )
    return results


def _download_audio(url: str) -> dict:
    ydl_opts = {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "outtmpl": "downloads/%(id)s.%(ext)s",
        "quiet": True,
        "cookiefile": COOKIES_FILE,
        "js_runtimes": {"node": {}},
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
    video_id = info.get("id", "unknown")
    filepath = f"downloads/{video_id}.mp3"
    return {
        "filepath": filepath,
        "title": info.get("title", "Bilinmiyor"),
        "performer": info.get("uploader", "Bilinmiyor"),
    }


# ── Download flow (shared) ──────────────────────────────────────────────────

async def _handle_download(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    # Determine where to send messages
    if update.callback_query:
        chat_id = update.callback_query.message.chat_id
        send_message = context.bot.send_message
    else:
        chat_id = update.effective_chat.id
        send_message = context.bot.send_message

    status_msg = await send_message(chat_id=chat_id, text="İndiriliyor...")

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, _download_audio, url)
        filepath = result["filepath"]

        # Check file size
        if os.path.getsize(filepath) > MAX_FILE_SIZE:
            os.remove(filepath)
            await status_msg.edit_text("Bu şarkı çok büyük (50MB üzeri), indirilemedi.")
            return

        # Send audio
        with open(filepath, "rb") as audio_file:
            await context.bot.send_audio(
                chat_id=chat_id,
                audio=audio_file,
                title=result["title"],
                performer=result["performer"],
            )

        await status_msg.edit_text(f"✓ {result['title']}")

    except Exception as e:
        logger.error("Download failed: %s", e)
        await status_msg.edit_text("İndirme başarısız oldu, lütfen tekrar deneyin.")
    finally:
        # Clean up local file
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
        except Exception:
            pass


# ── Handlers ─────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🎵 Müzik İndirme Botu\n\n"
        "Kullanım:\n"
        "/ara <şarkı adı> — YouTube'da arama yapar, sonuçlardan seçim yaparsınız.\n"
        "/indir <youtube linki> — Doğrudan link ile indirir.\n"
    )
    await update.message.reply_text(text)


async def ara(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Kullanım: /ara <şarkı adı>")
        return

    query = " ".join(context.args)
    await update.message.reply_text(f"🔍 Aranıyor: {query}")

    try:
        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(None, _search_youtube, query)
    except Exception as e:
        logger.error("Search failed: %s", e)
        await update.message.reply_text("Arama başarısız oldu, lütfen tekrar deneyin.")
        return

    if not results:
        await update.message.reply_text("Sonuç bulunamadı.")
        return

    keyboard = []
    for i, r in enumerate(results, 1):
        title = r["title"]
        if len(title) > 40:
            title = title[:37] + "..."
        duration = _format_duration(r["duration"])
        label = f"{i}. {title} [{duration}]"
        callback_data = json.dumps({"url": r["url"]})
        keyboard.append([InlineKeyboardButton(label, callback_data=callback_data)])

    await update.message.reply_text(
        "Bir şarkı seçin:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def indir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Kullanım: /indir <youtube linki>")
        return

    url = context.args[0]
    await _handle_download(update, context, url)


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    try:
        data = json.loads(query.data)
        url = data["url"]
    except (json.JSONDecodeError, KeyError):
        await query.edit_message_text("Geçersiz seçim.")
        return

    await _handle_download(update, context, url)


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN environment variable is not set!")
        return

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ara", ara))
    app.add_handler(CommandHandler("indir", indir))
    app.add_handler(CallbackQueryHandler(button_callback))

    logger.info("Bot is starting...")
    app.run_polling()


if __name__ == "__main__":
    main()
