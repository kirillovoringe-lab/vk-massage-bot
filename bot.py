import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Dict, List, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor

from vkbottle.bot import Bot, Message
from vkbottle import Keyboard, KeyboardButtonColor, Text

# ============================================================
# ОБЯЗАТЕЛЬНЫЕ НАСТРОЙКИ (Render → Environment Variables)
# ============================================================
# VK токен сообщества (секрет)
VK_GROUP_TOKEN = os.getenv("VK_GROUP_TOKEN", "").strip()

# Куда слать уведомления о новой записи (числовой id в ВК)
ADMIN_VK_ID = int(os.getenv("ADMIN_VK_ID", "0").strip() or 0)

# Строка подключения PostgreSQL (Render Postgres → Internal Database URL)
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# ============================================================
# НАСТРАИВАЕМЫЕ ПАРАМЕТРЫ (можно тоже вынести в env при желании)
# ============================================================
SERVICE_NAME = os.getenv("SERVICE_NAME", "Массаж").strip() or "Массаж"
DAYS_AHEAD = int(os.getenv("DAYS_AHEAD", "14"))

# Слоты времени (по умолчанию одинаковые каждый день)
# Можно переопределить env-переменной TIME_SLOTS="10:00,11:30,13:00"
TIME_SLOTS_ENV = os.getenv("TIME_SLOTS", "").strip()
TIME_SLOTS = [t.strip() for t in TIME_SLOTS_ENV.split(",") if t.strip()] if TIME_SLOTS_ENV else [
    "10:00", "11:30", "13:00", "14:30", "16:00", "17:30", "19:00"
]

# ============================================================
# ПРОВЕРКИ
# ============================================================
if not VK_GROUP_TOKEN:
    raise RuntimeError("ENV VK_GROUP_TOKEN is not set")
if not DATABASE_URL:
    raise RuntimeError("ENV DATABASE_URL is not set")
if ADMIN_VK_ID <= 0:
    print("⚠️ ADMIN_VK_ID is not set — admin notifications are disabled")

# ============================================================
# DB HELPERS (PostgreSQL)
# ============================================================
def get_conn():
    # psycopg2 понимает строку вида postgres://... и postgresql://...
    return psycopg2.connect(DATABASE_URL, sslmode="require")

def init_db():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
            CREATE TABLE IF NOT EXISTS appointments (
                id BIGSERIAL PRIMARY KEY,
                vk_user_id BIGINT NOT NULL,
                service TEXT NOT NULL,
                appt_date DATE NOT NULL,
                appt_time TEXT NOT NULL,         -- 'HH:MM'
                client_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                status TEXT NOT NULL DEFAULT 'booked' -- booked/cancelled
            );
            """)
            # Частичный уникальный индекс: один активный слот на услугу/дату/время
            cur.execute("""
            DO $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM pg_indexes
                WHERE schemaname = 'public' AND indexname = 'uniq_active_slot'
              ) THEN
                CREATE UNIQUE INDEX uniq_active_slot
                ON appointments(service, appt_date, appt_time)
                WHERE status = 'booked';
              END IF;
            END $$;
            """)
        conn.commit()

def slot_free(service: str, appt_date_iso: str, appt_time: str) -> bool:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT 1
                FROM appointments
                WHERE service=%s AND appt_date=%s::date AND appt_time=%s AND status='booked'
                LIMIT 1
            """, (service, appt_date_iso, appt_time))
            return cur.fetchone() is None

def save_booking(vk_user_id: int, service: str, appt_date_iso: str, appt_time: str, name: str, phone: str) -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO appointments (vk_user_id, service, appt_date, appt_time, client_name, phone, status)
                VALUES (%s, %s, %s::date, %s, %s, %s, 'booked')
                RETURNING id
            """, (vk_user_id, service, appt_date_iso, appt_time, name, phone))
            appt_id = cur.fetchone()[0]
        conn.commit()
    return int(appt_id)

# ============================================================
# SIMPLE IN-MEMORY STATE (для одного инстанса — ок)
# ============================================================
@dataclass
class State:
    step: str
    appt_date: Optional[str] = None
    appt_time: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = None

states: Dict[int, State] = {}

def reset(uid: int):
    states.pop(uid, None)

# ============================================================
# KEYBOARDS
# ============================================================
def main_kb():
    kb = Keyboard(inline=True)
    kb.add(Text("Записаться на массаж"), KeyboardButtonColor.POSITIVE)
    kb.row()
    kb.add(Text("Отмена"), KeyboardButtonColor.NEGATIVE)
    return kb

def dates_kb():
    kb = Keyboard(inline=True)
    today = datetime.utcnow().date()
    # показываем 6 ближайших дат
    for i in range(6):
        d = today + timedelta(days=i)
        kb.add(Text(f"Дата {d.isoformat()}"), KeyboardButtonColor.PRIMARY)
        if i % 2 == 1:
            kb.row()
    kb.row()
    kb.add(Text("Отмена"), KeyboardButtonColor.NEGATIVE)
    return kb

def times_kb(appt_date: str):
    kb = Keyboard(inline=True)
    added = 0
    for t in TIME_SLOTS:
        if slot_free(SERVICE_NAME, appt_date, t):
            kb.add(Text(f"Время {t}"), KeyboardButtonColor.PRIMARY)
            added += 1
            if added % 3 == 0:
                kb.row()
    if added == 0:
        kb.add(Text("Нет свободного времени"), KeyboardButtonColor.SECONDARY)
        kb.row()
    kb.add(Text("Отмена"), KeyboardButtonColor.NEGATIVE)
    return kb

def confirm_kb():
    kb = Keyboard(inline=True)
    kb.add(Text("Подтвердить"), KeyboardButtonColor.POSITIVE)
    kb.row()
    kb.add(Text("Отмена"), KeyboardButtonColor.NEGATIVE)
    return kb

PHONE_RE = re.compile(r"^\+?\d[\d\s\-()]{8,}$")

# ============================================================
# BOT
# ============================================================
init_db()
bot = Bot(token=VK_GROUP_TOKEN)

async def notify_admin(text: str):
    if ADMIN_VK_ID <= 0:
        return
    try:
        await bot.api.messages.send(user_id=ADMIN_VK_ID, random_id=0, message=text)
    except Exception:
        # не роняем бот из-за уведомления
        pass

@bot.on.message(text=["привет", "старт", "/start", "меню"])
async def start(msg: Message):
    reset(msg.from_id)
    await msg.answer(f"Привет! Я помогу записаться на {SERVICE_NAME} 💆", keyboard=main_kb())

@bot.on.message(text="Отмена")
async def cancel(msg: Message):
    reset(msg.from_id)
    await msg.answer("Ок, отменил. Возвращаю в меню.", keyboard=main_kb())

@bot.on.message(text="Записаться на массаж")
async def book(msg: Message):
    states[msg.from_id] = State(step="date")
    await msg.answer("Выберите дату:", keyboard=dates_kb())

@bot.on.message(text=r"Дата <d>")
async def choose_date(msg: Message, d: str):
    st = states.get(msg.from_id)
    if not st:
        return
    # простая валидация диапазона
    try:
        chosen = datetime.fromisoformat(d).date()
    except ValueError:
        await msg.answer("Не понял дату. Нажмите кнопку ещё раз.", keyboard=dates_kb())
        return

    today = datetime.utcnow().date()
    if chosen < today or chosen > (today + timedelta(days=DAYS_AHEAD)):
        await msg.answer("Эта дата недоступна. Выберите другую:", keyboard=dates_kb())
        return

    st.appt_date = chosen.isoformat()
    st.step = "time"
    await msg.answer("Выберите время (показываю только свободные):", keyboard=times_kb(st.appt_date))

@bot.on.message(text=r"Время <t>")
async def choose_time(msg: Message, t: str):
    st = states.get(msg.from_id)
    if not st or not st.appt_date:
        await msg.answer("Начните запись заново: «Записаться на массаж».", keyboard=main_kb())
        return
    if t not in TIME_SLOTS:
        await msg.answer("Такого времени нет. Выберите кнопкой:", keyboard=times_kb(st.appt_date))
        return
    if not slot_free(SERVICE_NAME, st.appt_date, t):
        await msg.answer("Это время уже занято. Выберите другое:", keyboard=times_kb(st.appt_date))
        return

    st.appt_time = t
    st.step = "name"
    await msg.answer("Как вас зовут? (Например: Анна)")

@bot.on.message()
async def flow(msg: Message):
    st = states.get(msg.from_id)
    if not st:
        return

    text = (msg.text or "").strip()

    if st.step == "name":
        if len(text) < 2 or len(text) > 40:
            await msg.answer("Имя выглядит странно 🙃 Напишите имя (2–40 символов).")
            return
        st.name = text
        st.step = "phone"
        await msg.answer("Введите номер телефона (например: +7 999 123-45-67):")
        return

    if st.step == "phone":
        if not PHONE_RE.match(text):
            await msg.answer("Номер не похож на корректный. Попробуйте ещё раз.")
            return
        st.phone = text
        st.step = "confirm"
        await msg.answer(
            "Подтвердите запись:\n\n"
            f"🗓 {st.appt_date}\n"
            f"⏰ {st.appt_time}\n"
            f"💆 {SERVICE_NAME}\n"
            f"👤 {st.name}\n"
            f"📞 {st.phone}",
            keyboard=confirm_kb()
        )
        return

    if st.step == "confirm":
        if text != "Подтвердить":
            await msg.answer("Нажмите «Подтвердить» или «Отмена».", keyboard=confirm_kb())
            return

        # финальная проверка и запись
        if not (st.appt_date and st.appt_time and st.name and st.phone):
            reset(msg.from_id)
            await msg.answer("Что-то пошло не так. Начните заново.", keyboard=main_kb())
            return

        if not slot_free(SERVICE_NAME, st.appt_date, st.appt_time):
            st.step = "time"
            await msg.answer("Упс, это время только что заняли 😅 Выберите другое:", keyboard=times_kb(st.appt_date))
            return

        appt_id = save_booking(msg.from_id, SERVICE_NAME, st.appt_date, st.appt_time, st.name, st.phone)

        await notify_admin(
            "🆕 Новая запись\n"
            f"ID: #{appt_id}\n"
            f"Услуга: {SERVICE_NAME}\n"
            f"Дата: {st.appt_date}\n"
            f"Время: {st.appt_time}\n"
            f"Имя: {st.name}\n"
            f"Телефон: {st.phone}\n"
            f"VK user_id: {msg.from_id}"
        )

        reset(msg.from_id)
        await msg.answer("✅ Запись подтверждена! Спасибо 🙌", keyboard=main_kb())

print("Bot started (Render worker).")
bot.run_forever()
