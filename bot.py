import os, asyncio, sqlite3, datetime, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = os.environ["BOT_TOKEN"]
ELEVEN_KEY = os.environ["ELEVENLABS_API_KEY"]
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))  # Render Environment ga yoziladi
MODEL = "eleven_v3"          # o'zbek tili shu modelda bor
DAILY_LIMIT = 500            # bitta odamga kuniga belgi (bepul tarifni asraydi)
MAX_TEXT = 1000              # bitta xabar uzunligi

# Ovozlar: nom -> voice_id (ElevenLabs saytidan ko'chiriladi)
VOICES = {
    "davronbek": ("🎙 Davronbek (jurnalist)", "agoC45V78njTIxYzwmSb"),
    "asilbek":   ("📣 Asilbek (reklama)",     "fytsqG6MLzC2aCSw7MLa"),
    "sarhad":    ("📖 Sarhad Siz (hikoyachi)","rwtcHtZgYU6HN2zLNBlf"),
    "mirjalol":  ("🌙 Mirjalol (tinch)",      "cfWx14ZbaEUT4BjIA5tH"),
    "mirzaev":   ("🗣 Mirzaev",               "RaNVfTYq3HYeFPLng6XN"),
}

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
        "/ovozlar — ovoz tanlash\n\nVersiya: v4",
        reply_markup=voice_kb(voice))


def is_admin(uid):
    return ADMIN_ID != 0 and uid == ADMIN_ID

@dp.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Sening ID ing: `{m.from_user.id}`", parse_mode="Markdown")

@dp.message(Command("statistika"))
async def stats(m: Message):
    if not is_admin(m.from_user.id):
        return await m.answer("Bu buyruq faqat admin uchun.")
    today = str(datetime.date.today())
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    used_today = db.execute("SELECT COALESCE(SUM(used),0) FROM users WHERE day=?", (today,)).fetchone()[0]
    text = f"📊 Statistika\n\n👥 Foydalanuvchilar: {users}\n📝 Bugun ishlatilgan: {used_today} belgi\n"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get("https://api.elevenlabs.io/v1/user/subscription",
                                 headers={"xi-api-key": ELEVEN_KEY})
            s = r.json()
        used_c = s.get("character_count", 0)
        limit_c = s.get("character_limit", 0)
        reset = s.get("next_character_count_reset_unix")
        reset_txt = datetime.datetime.fromtimestamp(reset).strftime("%d.%m.%Y") if reset else "?"
        text += (f"\n🎙 ElevenLabs ({s.get('tier','?')})\n"
                 f"Kredit: {used_c} / {limit_c}\n"
                 f"Qoldi: {limit_c - used_c} belgi\n"
                 f"Yangilanadi: {reset_txt}")
    except Exception as e:
        text += f"\nElevenLabs ma'lumoti olinmadi: {e}"
    await m.answer(text)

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
            json={"text": text, "model_id": "eleven_v3",
                  "voice_settings": {"stability": 0.5}})
        if r.status_code != 200:
            raise Exception(f"{r.status_code}: {r.text[:300]}")
        return r.content

@dp.message(F.text)
async def speak(m: Message):
    text = m.text.strip()
    voice, used = get_user(m.from_user.id)
    if len(text) > MAX_TEXT:
        return await m.answer(f"Matn juda uzun, {MAX_TEXT} belgigacha yoz.")
    if not is_admin(m.from_user.id) and used + len(text) > DAILY_LIMIT:
        return await m.answer(f"Bugungi limiting tugadi ({used}/{DAILY_LIMIT}). Ertaga yana bo'ladi.")
    wait = await m.answer("🎧 Ovoz tayyorlanmoqda...")
    try:
        audio = await tts(text, VOICES[voice][1])
    except Exception as e:
        return await wait.edit_text(f"Xato chiqdi: {e}")
    db.execute("UPDATE users SET used=used+? WHERE id=?", (len(text), m.from_user.id)); db.commit()
    await wait.delete()
    await m.answer_voice(BufferedInputFile(audio, "ovoz.mp3"),
                         caption=f"{VOICES[voice][0]} · " + ("admin, cheksiz" if is_admin(m.from_user.id) else f"{used+len(text)}/{DAILY_LIMIT}"))


class _H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"Ovozchi bot ishlayapti")
    def log_message(self, *a): pass

def run_web():
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), _H).serve_forever()

async def main():
    threading.Thread(target=run_web, daemon=True).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
