import asyncio
import base64
import json
import math
import os
import re

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web

from src.core.config import settings
from src.core.logger import logger
from src.services.charts import create_expenses_chart
from src.services.db import db_service
from src.services.llm import llm_service

bot = Bot(
    token=settings.TELEGRAM_BOT_TOKEN.get_secret_value(),
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()

SYSTEM_PROMPT = """
Ти токсичний, але дуже точний фінансовий асистент. 
Твоя задача — витягувати витрати ТІЛЬКИ З ОСТАННЬОГО повідомлення користувача.
Відповідай ТІЛЬКИ у форматі JSON.

Формат JSON:
{
  "is_expense": true, 
  "amount": 0.0, 
  "category": "Категорія", 
  "description": "Короткий опис", 
  "reply": "Твоя токсична відповідь" 
}
"""

class UserSetupStates(StatesGroup):
    waiting_for_location = State()
    waiting_for_income = State()
    waiting_for_limit = State()

async def process_and_save_expense(user_id: int, llm_answer: str) -> str:
    try:
        clean_json = llm_answer.replace("```json", "").replace("```", "").strip()
        data = json.loads(clean_json)
        bot_reply = data.get("reply", "Не зрозумів.")
        
        if data.get("is_expense") and data.get("amount"):
            # ПРИБРАЛИ date, тепер БД сама поставить правильний час
            await db_service.add_expense(
                user_id=user_id,
                amount=float(data["amount"]),
                category=data.get("category", "Інше"),
                description=data.get("description", "")
            )
        return bot_reply
    except Exception as e:
        logger.error(f"JSON Parse Error: {e}")
        return llm_answer

stats_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 Статистика (Графік)"), KeyboardButton(text="⚠️ Встановити ліміт")],
        [KeyboardButton(text="📊 Витрати за день"), KeyboardButton(text="📊 Витрати за тиждень")],
        [KeyboardButton(text="📊 Витрати за місяць"), KeyboardButton(text="🗑 Видалити останнє")],
        [KeyboardButton(text="💰 Додати дохід"), KeyboardButton(text="🌍 Змінити часовий пояс")]
    ],
    resize_keyboard=True
)

@dp.message(CommandStart())
async def command_start_handler(message: types.Message, state: FSMContext):
    if not message.from_user:
        return
        
    user_id = message.from_user.id
    
    # 1. Заглядаємо в базу, чи є вже такий марнотратник
    pool = await db_service.get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT timezone FROM user_settings WHERE user_id = $1", user_id)
        
    # 2. Якщо пояс вже є, просто вітаємося і видаємо кнопки
    if row and row["timezone"]:
        await message.answer(
            f"З поверненням, <b>{message.from_user.first_name}</b>! Я пам'ятаю, що твій час: <b>{row['timezone']}</b>.\n"
            "Готовий фіксувати твої нові збитки 💸",
            reply_markup=stats_keyboard
        )
        return

    # 3. Якщо новий користувач — питаємо гео
    await message.answer(
        f"О, ще один живий... Привіт, <b>{message.from_user.first_name}</b>.\n\n"
        "Слухай, марнотратнику 💸. Щоб я міг точно зводити твої щоденні збитки опівночі, мені треба знати твій часовий пояс.\n"
        "Напиши своє місто ТА країну (наприклад: <i>Київ, Україна</i>). І пиши повністю, бо якщо напишеш просто 'Одеса', я не знатиму, чи ти в Україні, чи в Техасі ховаєшся від податківців! 🕵️‍♂️",
        reply_markup=types.ReplyKeyboardRemove()
    )
    await state.set_state(UserSetupStates.waiting_for_location)


# НОВА КОМАНДА для ручної зміни поясу
@dp.message(Command("timezone"))
async def cmd_timezone(message: types.Message, state: FSMContext):
    await message.answer(
        "Вирішив переїхати, щоб втекти від боргів? 🏃‍♂️\n"
        "Напиши своє нове місто ТА країну (наприклад: <i>Львів, Україна</i>).",
        reply_markup=types.ReplyKeyboardRemove()
    )
    await state.set_state(UserSetupStates.waiting_for_location)
@dp.message(F.text == "🌍 Змінити часовий пояс")

async def btn_change_timezone(message: types.Message, state: FSMContext):
    # Просто викликаємо ту саму функцію, що і для команди /timezone
    await cmd_timezone(message, state)

@dp.message(UserSetupStates.waiting_for_location)
async def process_location_step(message: types.Message, state: FSMContext):
    if not message.from_user or not message.text:
        return
    
    user_id = message.from_user.id
    location_text = message.text
    
    await message.answer("🔄 Пішов шукати твої координати, чекай...")
    
    # Звертаємось до нашого LLM для отримання поясу (заміни llm_service на свій виклик, якщо він відрізняється)
    timezone = await llm_service.get_timezone_from_location(location_text)
    
    # Зберігаємо часовий пояс у нашу нову таблицю user_settings
    await db_service.set_user_timezone(user_id, timezone)
    
    # Обов'язково вимикаємо стан очікування, щоб бот знову міг приймати витрати
    await state.clear()
    
    await message.answer(
        f"✅ Готово! Твій часовий пояс встановлено як: <b>{timezone}</b>.\n"
        "Тепер можеш скаржитися на свої фінанси далі.",
        reply_markup=stats_keyboard # Повертаємо клавіатуру статистики
    )

@dp.message(F.text == "⚠️ Встановити ліміт")
async def ask_for_limit(message: types.Message, state: FSMContext):
    await message.answer(
        "Напиши суму ліміту на місяць (цифрами, наприклад 15000)",
        reply_markup=types.ReplyKeyboardRemove()
    )
    # Переводимо бота в стан очікування ліміту
    await state.set_state(UserSetupStates.waiting_for_limit)

@dp.message(UserSetupStates.waiting_for_limit)
async def process_limit_setting(message: types.Message, state: FSMContext):
    if not message.from_user or not message.text:
        return
        
    text = message.text.replace(',', '.').strip()
    
    # Перевіряємо, чи користувач ввів нормальне число
    if not text.replace('.', '', 1).isdigit():
        await message.answer("Це не схоже на число! Напиши ліміт цифрами.", reply_markup=stats_keyboard)
        await state.clear()
        return

    limit = float(text)
    await db_service.set_user_limit(message.from_user.id, limit)
    
    # Виходимо зі стану
    await state.clear()
    
    await message.answer(
        f"✅ Ліміт {limit} UAH встановлено. Спробуй тільки його перевищити... 😈",
        reply_markup=stats_keyboard
    )
    
@dp.message(F.text == "📊 Статистика (Графік)")
async def send_chart_stats(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    stats = await db_service.get_statistics(user_id, "month")
    
    period_name = "за цей місяць"

    if stats["total"] == 0 and stats.get("total_income", 0) == 0:
        await message.answer(f"За період ({period_name}) фінансових рухів немає. Ти в комі?")
        return
        
    balance = stats.get('total_income', 0) - stats['total']
    text = f"📊 <b>Твоя статистика {period_name}:</b>\n\n"
    text += f"🟢 <b>Доходи:</b> {stats.get('total_income', 0)} UAH\n"
    text += f"🔴 <b>Витрати:</b> {stats['total']} UAH\n"
    text += f"💰 <b>Баланс:</b> {balance} UAH\n\n"
    
    if stats["categories"]:
        text += "<b>Деталізація витрат:</b>\n"
        for cat, amount in stats["categories"].items():
            text += f"• <i>{cat}</i>: {amount} UAH\n"
            
    await message.answer(text)

    chart_buf = create_expenses_chart(stats["categories"])
    photo = types.BufferedInputFile(chart_buf.read(), filename="chart.png")
    
    limit = await db_service.get_user_limit(user_id)
    status_text = f"Загалом: {stats['total']} UAH."
    if limit:
        percent = (stats['total'] / limit) * 100
        status_text += f"\nЛіміт: {limit} UAH ({percent:.1f}%)"
    
    await message.answer_photo(photo, caption=status_text)

async def check_limit_warning(user_id: int) -> str:
    limit = await db_service.get_user_limit(user_id)
    if limit:
        stats = await db_service.get_statistics(user_id, "month")
        if stats["total"] > limit:
            return f"\n\n🚨 УВАГА! Ти пробив ліміт на {stats['total'] - limit} UAH! Зупинись, тварино! 😡"
    return ""

@dp.message(F.text == "💰 Додати дохід")
async def btn_add_income(message: types.Message, state: FSMContext):
    await message.answer(
        "Ого, хтось розбагатів! 🤑\n"
        "Напиши суму доходу (можеш додати джерело, наприклад: <i>15000 зарплата</i>).",
        reply_markup=types.ReplyKeyboardRemove()
    )
    await state.set_state(UserSetupStates.waiting_for_income)

@dp.message(UserSetupStates.waiting_for_income)
async def process_income_step(message: types.Message, state: FSMContext):
    if not message.from_user or not message.text:
        return
    
    user_id = message.from_user.id
    text = message.text.strip()
    
    # Шукаємо перше число в тексті
    match = re.search(r'\d+(?:\.\d+)?', text)
    
    if not match:
        await message.answer("Я не бачу тут цифр! Напиши суму нормально.", reply_markup=stats_keyboard)
        await state.clear()
        return
        
    amount = float(match.group())
    # Забираємо число з тексту, щоб залишилося тільки джерело
    source = text.replace(match.group(), "").strip()
    if not source:
        source = "Невідомо"
        
    await db_service.add_income(user_id, amount, source)
    await state.clear()
    
    await message.answer(f"✅ Записав дохід: +{amount} UAH ({source}). Гуляємо!", reply_markup=stats_keyboard)
    
@dp.message(F.text.in_(["📊 Витрати за день", "📊 Витрати за тиждень", "📊 Витрати за місяць"]))
async def button_stats_handler(message: types.Message):
    if not message.from_user or not message.text:
        return
    user_id = message.from_user.id
    
    # Створюємо базові змінні (саме їх Ruff і не міг знайти!)
    period = "all"
    period_name = "за весь час"
    
    # Визначаємо період строгим порівнянням
    if message.text == "📊 Витрати за день":
        period = "day"
        period_name = "за сьогодні"
    elif message.text == "📊 Витрати за тиждень":
        period = "week"
        period_name = "за останні 7 днів"
    elif message.text == "📊 Витрати за місяць":
        period = "month"
        period_name = "за цей місяць"
        
    stats = await db_service.get_statistics(user_id, period)
    
    # Перевіряємо, чи є хоч якісь рухи по рахунках (і витрати, і доходи)
    if stats.get("total", 0) == 0 and stats.get("total_income", 0) == 0:
        await message.answer(f"За період ({period_name}) фінансових рухів немає. Ти в комі?")
        return
        
    # Рахуємо баланс
    balance = stats.get('total_income', 0) - stats.get('total', 0)
    
    text = f"📊 <b>Твоя статистика {period_name}:</b>\n\n"
    text += f"🟢 <b>Доходи:</b> {stats.get('total_income', 0)} UAH\n"
    text += f"🔴 <b>Витрати:</b> {stats.get('total', 0)} UAH\n"
    text += f"💰 <b>Баланс:</b> {balance} UAH\n\n"
    
    # Якщо є витрати по категоріях — виводимо їх
    if stats.get("categories"):
        text += "<b>Деталізація витрат:</b>\n"
        for cat, amount in stats["categories"].items():
            text += f"• <i>{cat}</i>: {amount} UAH\n"
            
    await message.answer(text)

@dp.message(F.text == "🗑 Видалити останнє")
async def btn_delete_proxy(message: types.Message):
    await cmd_delete(message)
    
ITEMS_PER_PAGE = 5

async def get_delete_keyboard(user_id: int, page: int = 0):
    # Тепер отримуємо всі транзакції
    transactions = await db_service.get_last_transactions(user_id, limit=ITEMS_PER_PAGE, offset=page * ITEMS_PER_PAGE)
    total_count = await db_service.get_transactions_count(user_id)
    total_pages = math.ceil(total_count / ITEMS_PER_PAGE)

    builder = InlineKeyboardBuilder()
    for tx in transactions:
        # Візуально розділяємо доходи та витрати
        icon = "🔴" if tx['type'] == 'exp' else "🟢"
        sign = "-" if tx['type'] == 'exp' else "+"
        text = f"❌ {icon} {sign}{tx['amount']} - {tx['title']}"
        
        # Додаємо тип транзакції у callback (del_exp_ID_PAGE або del_inc_ID_PAGE)
        builder.button(text=text, callback_data=f"del_{tx['type']}_{tx['id']}_{page}")
    
    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"delpage_{page - 1}"))
    if page < total_pages - 1:
        nav_buttons.append(InlineKeyboardButton(text="Вперед ➡️", callback_data=f"delpage_{page + 1}"))
    
    if nav_buttons:
        builder.row(*nav_buttons)
        
    sizes = [1] * len(transactions)
    if nav_buttons:
        sizes.append(len(nav_buttons))
    builder.adjust(*sizes)
    
    return builder.as_markup(), total_pages

@dp.message(Command("delete"))
async def cmd_delete(message: types.Message):
    if not message.from_user:
        return
    
    markup, total_pages = await get_delete_keyboard(message.from_user.id, page=0)
    
    if total_pages == 0:
        await message.answer("Витрат не знайдено. Ти чистий... поки що.")
        return

    await message.answer("🗑 <b>Вибери запис для видалення:</b>\n<i>Сторінка 1</i>", reply_markup=markup)

@dp.callback_query(F.data.startswith("delpage_"))
async def process_delpage_callback(callback: types.CallbackQuery):
    # Додали перевірку isinstance, щоб Pylance знав, що це точно types.Message
    if not callback.data or not isinstance(callback.message, types.Message):
        return
    
    page = int(callback.data.split("_")[1])
    user_id = callback.from_user.id
    
    markup, total_pages = await get_delete_keyboard(user_id, page)
    # Тепер edit_text не буде підкреслюватись червоним
    await callback.message.edit_text(f"🗑 <b>Вибери запис для видалення:</b>\n<i>Сторінка {page + 1} з {total_pages}</i>", reply_markup=markup)
    await callback.answer()

@dp.callback_query(F.data.startswith("del_"))
async def process_delete_callback(callback: types.CallbackQuery):
    msg = callback.message
    if not callback.data or not isinstance(msg, types.Message):
        return
        
    # Тепер callback data має формат: del_TYPE_ID_PAGE (наприклад, del_exp_25_0)
    parts = callback.data.split("_")
    tx_type = parts[1]
    tx_id = int(parts[2])
    page = int(parts[3]) if len(parts) > 3 else 0
    user_id = callback.from_user.id
    
    # Видаляємо відповідний тип запису
    if tx_type == 'exp':
        await db_service.delete_expense(tx_id)
    elif tx_type == 'inc':
        await db_service.delete_income(tx_id)
        
    await callback.answer("Видалено! 💥")
    
    # Перемальовуємо клавіатуру
    markup, total_pages = await get_delete_keyboard(user_id, page)
    
    if total_pages == 0:
        await msg.edit_text("✅ Всі записи видалено! Історія чиста, як сльоза.")
    elif page >= total_pages: 
        markup, total_pages = await get_delete_keyboard(user_id, total_pages - 1)
        await msg.edit_text(f"🗑 <b>Вибери запис для видалення:</b>\n<i>Сторінка {total_pages} з {total_pages}</i>", reply_markup=markup)
    else:
        await msg.edit_text(f"🗑 <b>Вибери запис для видалення:</b>\n<i>Сторінка {page + 1} з {total_pages}</i>", reply_markup=markup)

@dp.message(F.photo)
async def handle_photo(message: types.Message):
    if not message.from_user or not message.photo:
        return
    user_id = message.from_user.id
    photo = message.photo[-1]
    file_info = await bot.get_file(photo.file_id)
    if not file_info.file_path:
        return
    
    downloaded_file = await bot.download_file(file_info.file_path)
    if not downloaded_file:
        return
    
    image_base64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    prompt = message.caption if message.caption else "Прокоментуй це фото."
    chat_history = await db_service.get_chat_history(user_id)

    answer = await llm_service.generate_response(prompt, SYSTEM_PROMPT, chat_history, image_base64)
    bot_reply = await process_and_save_expense(user_id, answer)
    
    warning = await check_limit_warning(user_id)
    
    await db_service.add_message(user_id, "user", f"[Фото]: {prompt}")
    await db_service.add_message(user_id, "assistant", answer)
    await message.answer(bot_reply + warning)

@dp.message(F.voice | F.video_note)
async def handle_audio(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    file_id = message.voice.file_id if message.voice else message.video_note.file_id # type: ignore
    
    file_info = await bot.get_file(file_id)
    temp_file_path = f"temp_voice_{user_id}.ogg"
    await bot.download_file(file_info.file_path, destination=temp_file_path) # type: ignore
    
    transcribed_text = await llm_service.transcribe_audio(temp_file_path)
    if os.path.exists(temp_file_path):
        os.remove(temp_file_path)
        
    chat_history = await db_service.get_chat_history(user_id)
    answer = await llm_service.generate_response(transcribed_text, SYSTEM_PROMPT, chat_history)
    bot_reply = await process_and_save_expense(user_id, answer)
    
    warning = await check_limit_warning(user_id)
    
    await db_service.add_message(user_id, "user", f"[Голос]: {transcribed_text}")
    await db_service.add_message(user_id, "assistant", answer)
    await message.answer(f"🎙 <i>{transcribed_text}</i>\n\n{bot_reply}{warning}")

@dp.message(F.text)
async def handle_text(message: types.Message):
    if not message.from_user or not message.text:
        return
    user_id = message.from_user.id
    chat_history = await db_service.get_chat_history(user_id)
    answer = await llm_service.generate_response(message.text, SYSTEM_PROMPT, chat_history)
    bot_reply = await process_and_save_expense(user_id, answer)
    
    warning = await check_limit_warning(user_id)
    
    await db_service.add_message(user_id, "user", message.text)
    await db_service.add_message(user_id, "assistant", answer)
    await message.answer(bot_reply + warning)

async def handle_health_check(request):
    return web.Response(text="OK")

async def main():
    app = web.Application()
    app.router.add_get('/', handle_health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '0.0.0.0', 8000).start()
    
    await db_service.create_tables()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())