import asyncio
import base64
import json
import os

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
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
  "date": "YYYY-MM-DD",
  "reply": "Твоя токсична відповідь" 
}
"""

async def process_and_save_expense(user_id: int, llm_answer: str) -> str:
    try:
        clean_json = llm_answer.replace("```json", "").replace("```", "").strip()
        data = json.loads(clean_json)
        bot_reply = data.get("reply", "Не зрозумів.")
        
        if data.get("is_expense") and data.get("amount"):
            await db_service.add_expense(
                user_id=user_id,
                amount=float(data["amount"]),
                category=data.get("category", "Інше"),
                description=data.get("description", ""),
                date=data.get("date")
            )
        return bot_reply
    except Exception as e:
        logger.error(f"JSON Parse Error: {e}")
        return llm_answer

stats_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 Статистика (Графік)"), KeyboardButton(text="⚠️ Встановити ліміт")],
        [KeyboardButton(text="📊 Витрати за місяць"), KeyboardButton(text="🗑 Видалити останнє")]
    ],
    resize_keyboard=True
)

@dp.message(CommandStart())
async def command_start_handler(message: types.Message):
    if not message.from_user:
        return
    await message.answer(
        f"О, ще один живий... Привіт, <b>{message.from_user.first_name}</b>.",
        reply_markup=stats_keyboard
    )

@dp.message(F.text == "⚠️ Встановити ліміт")
async def ask_for_limit(message: types.Message):
    await message.answer("Напиши суму ліміту на місяць (цифрами, наприклад: 15000):")

@dp.message(lambda m: m.text and m.text.replace('.', '', 1).isdigit())
async def process_limit_setting(message: types.Message):
    if not message.from_user or not message.text:
        return
    limit = float(message.text)
    await db_service.set_user_limit(message.from_user.id, limit)
    await message.answer(f"✅ Ліміт {limit} UAH встановлено. Спробуй тільки його перевищити... 😈")

@dp.message(F.text == "📊 Статистика (Графік)")
async def send_chart_stats(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    stats = await db_service.get_statistics(user_id, "month")
    
    if stats["total"] == 0:
        await message.answer("Немає даних для графіка.")
        return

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

@dp.message(F.text.in_(["📊 Витрати за день", "📊 Витрати за тиждень", "📊 Витрати за місяць"]))
async def button_stats_handler(message: types.Message):
    if not message.from_user or not message.text:
        return
    user_id = message.from_user.id
    period = "all"
    period_name = "за весь час"
    
    if "день" in message.text:
        period = "day"
        period_name = "за останні 24 години"
    elif "тиждень" in message.text:
        period = "week"
        period_name = "за останні 7 днів"
    elif "місяць" in message.text:
        period = "month"
        period_name = "за останній місяць"
        
    stats = await db_service.get_statistics(user_id, period)
    if stats["total"] == 0:
        await message.answer(f"За період ({period_name}) витрат немає.")
        return
        
    text = f"💸 <b>Твої фінансові втрати {period_name}:</b>\n\n<b>Всього:</b> {stats['total']} UAH\n"
    for cat, amount in stats["categories"].items():
        text += f"• <i>{cat}</i>: {amount} UAH\n"
    await message.answer(text)

@dp.message(F.text == "🗑 Видалити останнє")
async def btn_delete_proxy(message: types.Message):
    await cmd_delete(message)
    
@dp.message(Command("delete"))
async def cmd_delete(message: types.Message):
    if not message.from_user:
        return
    expenses = await db_service.get_last_expenses(message.from_user.id)
    if not expenses:
        await message.answer("Витрат не знайдено.")
        return

    builder = InlineKeyboardBuilder()
    for exp in expenses:
        builder.button(text=f"❌ {exp['amount']} - {exp['category']}", callback_data=f"del_{exp['id']}")
    builder.adjust(1)
    await message.answer("🗑 <b>Вибери запис для видалення:</b>", reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("del_"))
async def process_delete_callback(callback: types.CallbackQuery):
    if not callback.data:
        return
        
    # Захист Pylance: явно вказуємо, що це рядок
    cb_data_str = str(callback.data)
    expense_id = int(cb_data_str.split("_")[1])
    await db_service.delete_expense(expense_id)
    
    await callback.answer("Видалено!")
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("✅ Запис видалено з бази!")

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