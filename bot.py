import os, asyncio, sqlite3, datetime
import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web

BOT_TOKEN = os.environ["BOT_TOKEN"]
ELEVEN_KEY = os.environ["ELEVENLABS_API_KEY"]
MODEL = "eleven_v3"          # o'zbek tili shu modelda bor
DAILY_LIMIT = 500            # bitta odamga kuniga belgi (bepul tarifni asraydi)
MAX_TEXT = 1000              # bitta xabar uzunligi

# Ovozlar: bot ishga tushganda ID larni ElevenLabsdan o'zi topadi
VOICE_NAMES = {
    "davronbek": ("🎙 Davronbek (jurnalist)", "Davronbek"),
    "asilbek":   ("📣 Asilbek (reklama)",     "Asilbek"),
    "sarhad":    ("📖 Sarhad Siz (hikoyachi)","Sarhad Siz"),
    "mirjalol":  ("🌙 Mirjalol (tinch)",      "Mirjalol"),
    "mirzaev":   ("🗣 Mirzaev",               "Mirzaev"),
}
VOICES = {"davronbek": (VOICE_NAMES["davronbek"][0], "agoC45V78njTIxYzwmSb")}

async def load_voices():
    async with httpx.AsyncClient(timeout=60) as client:
        for key, (label, search) in VOICE_NAMES.items():
            try:
                r = await client.get("https://api.elevenlabs.io/v1/shared-voices",
                    headers={"xi-api-key": ELEVEN_KEY},
                    params={"search": search, "page_size": 10})
                for v in r.json().get("voices", []):
                    if search.lower() in v.get("name", "").lower():
                        VOICES[key] = (label, v["voice_id"]); break
            except Exception as e:
                print("ovoz topilmadi:", search, e)
    print("Topilgan ovozlar:", list(VOICES), flush=True)

db = sqlite3.connect("bot.db")
db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, voice TEXT DEFAULT 'davronbek', used INTEGER DEFAULT 0, day TEXT)")
db.commit()

def get_user(uid):
    row = db.execute("SELECT voice, used, day FROM users WHERE id=?", (uid,)).fetchone()
    today = str(datetime.date.today())
    if not row:
        db.execute("INSERT INTO users (id, day) VALUES (?,?)", (uid, today)); db.commit()
        return "davronbek", 0
    voice, used, day = row
    if day != today:
        db.execute("UPDATE users SET used=0, day=? WHERE id=?", (today, uid)); db.commit()
        used = 0
    return voice, used

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

def voice_kb(current):
    kb = InlineKeyboardBuilder()
    for key, (name, _) in VOICES.items():
        mark = "✅ " if key == current else ""
        kb.button(text=mark + name, callback_data=f"voice:{key}")
    kb.adjust(1)
    return kb.as_markup()

@dp.message(CommandStart())
async def start(m: Message):
    voice, used = get_user(m.from_user.id)
    await m.answer(
        "Salom! Matn yoz, men uni tabiiy o'zbek ovozida o'qib beraman.\n\n"
        f"Hozirgi ovoz: {VOICES[voice][0]}\n"
        f"Bugungi limit: {used}/{DAILY_LIMIT} belgi\n\n"
        "/ovozlar — ovoz tanlash",
        reply_markup=voice_kb(voice))

@dp.message(Command("ovozlar"))
async def voices(m: Message):
    voice, _ = get_user(m.from_user.id)
    await m.answer("Ovozni tanla:", reply_markup=voice_kb(voice))

@dp.callback_query(F.data.startswith("voice:"))
async def pick(c: CallbackQuery):
    key = c.data.split(":")[1]
    get_user(c.from_user.id)
    db.execute("UPDATE users SET voice=? WHERE id=?", (key, c.from_user.id)); db.commit()
    await c.message.edit_text(f"Tanlandi: {VOICES[key][0]}\nEndi matn yoz.", reply_markup=voice_kb(key))
    await c.answer()

async def tts(text, voice_id):
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            headers={"xi-api-key": ELEVEN_KEY},
            json={"text": text, "model_id": MODEL,
                  "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}})
        r.raise_for_status()
        return r.content

@dp.message(F.text)
async def speak(m: Message):
    text = m.text.strip()
    voice, used = get_user(m.from_user.id)
    if voice not in VOICES: voice = "davronbek"
    if len(text) > MAX_TEXT:
        return await m.answer(f"Matn juda uzun, {MAX_TEXT} belgigacha yoz.")
    if used + len(text) > DAILY_LIMIT:
        return await m.answer(f"Bugungi limiting tugadi ({used}/{DAILY_LIMIT}). Ertaga yana bo'ladi.")
    wait = await m.answer("🎧 Ovoz tayyorlanmoqda...")
    try:
        audio = await tts(text, VOICES[voice][1])
    except Exception as e:
        return await wait.edit_text(f"Xato chiqdi: {e}")
    db.execute("UPDATE users SET used=used+? WHERE id=?", (len(text), m.from_user.id)); db.commit()
    await wait.delete()
    await m.answer_voice(BufferedInputFile(audio, "ovoz.mp3"),
                         caption=f"{VOICES[voice][0]} · {used+len(text)}/{DAILY_LIMIT}")

async def main():
    # Render bepul Web Service uchun kichkina sayt (port ochiq turishi shart)
    async def home(request):
        return web.Response(text="Ovoz bot ishlayapti")
    app = web.Application()
    app.router.add_get("/", home)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 10000))).start()
    await load_voices()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
