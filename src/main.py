import asyncio
import base64
import json
import os

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiohttp import web

from src.core.config import settings
from src.core.logger import logger
from src.services.db import db_service
from src.services.llm import llm_service

bot = Bot(
    token=settings.TELEGRAM_BOT_TOKEN.get_secret_value(),
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()

SYSTEM_PROMPT = """
Ти токсичний, але дуже точний фінансовий асистент. 
Твоя задача — витягувати витрати ТІЛЬКИ З ОСТАННЬОГО повідомлення користувача (не з історії).

Ти ПОВИНЕН завжди відповідати виключно у форматі JSON. Повертай РІВНО ОДИН об'єкт JSON, без жодних додаткових блоків. Жодних вітань чи зайвого тексту.

Формат JSON:
{
  "is_expense": true, 
  "amount": 0.0, 
  "category": "Категорія", 
  "description": "Короткий опис", 
  "date": "YYYY-MM-DD", // Якщо витрата була в минулому, вирахуй дату. Якщо сьогодні - null.
  "reply": "Твоя токсична відповідь" 
}
"""

async def process_and_save_expense(user_id: int, llm_answer: str) -> str:
    try:
        # Очищуємо від маркдауну, якщо ШІ його додав
        clean_json = llm_answer.replace("```json", "").replace("```", "").strip()
        data = json.loads(clean_json)
        
        bot_reply = data.get("reply", "Не зрозумів.")
        
        # Якщо це витрата - записуємо в БД!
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
        return llm_answer # Якщо сталася помилка, просто повертаємо як текст
    
# Створюємо постійну клавіатуру з кнопками
stats_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 Витрати за день")],
        [KeyboardButton(text="📊 Витрати за тиждень"), KeyboardButton(text="📊 Витрати за місяць")]
    ],
    resize_keyboard=True
)

@dp.message(CommandStart())
async def command_start_handler(message: types.Message):
    if not message.from_user:
        return
    user_name = message.from_user.first_name
    user_id = message.from_user.id
    logger.info(f"User {user_id} started the bot.")
    
    # Відправляємо привітання і ВІДРАЗУ чіпляємо клавіатуру (reply_markup)
    await message.answer(
        f"О, ще один живий... Привіт, <b>{user_name}</b>. Пиши вже, що хотів, або тицяй кнопки внизу.",
        reply_markup=stats_keyboard
    )
# НОВИЙ ОБРОБНИК: Ловимо натискання на кнопки статистики
@dp.message(F.text.in_(["📊 Витрати за день", "📊 Витрати за тиждень", "📊 Витрати за місяць"]))
async def button_stats_handler(message: types.Message):
    if not message.from_user or not message.text:
        return
    user_id = message.from_user.id
    
    # Визначаємо, яку саме кнопку натиснули
    period = "all"
    period_name = ""
    if message.text == "📊 Витрати за день":
        period = "day"
        period_name = "за останні 24 години"
    elif message.text == "📊 Витрати за тиждень":
        period = "week"
        period_name = "за останні 7 днів"
    elif message.text == "📊 Витрати за місяць":
        period = "month"
        period_name = "за останній місяць"
        
    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    
    # Дістаємо цифри з бази даних ЗА ПЕВНИЙ ПЕРІОД
    stats = await db_service.get_statistics(user_id, period)
    
    if stats["total"] == 0:
        await message.answer(f"За цей період ({period_name}) ти нічого не витратив. Неймовірна сила волі!")
        return
        
    # Формуємо токсичний звіт
    text = f"💸 <b>Твої фінансові втрати {period_name}:</b>\n\n"
    text += f"<b>Всього злито:</b> {stats['total']} UAH\n\n"
    text += "<b>Деталізація:</b>\n"
    
    for cat, amount in stats["categories"].items():
        text += f"• <i>{cat}</i>: {amount} UAH\n"
        
    text += "\nПродовжуй в тому ж дусі, і скоро будеш просити милостиню в переходах. 📉"
    
    await message.answer(text)
# НОВИЙ ОБРОБНИК: Ловимо фотографії (F.photo)
@dp.message(F.photo)
async def handle_photo(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id

    # БЕЗПЕКА 1: Заспокоюємо Pylance щодо message.photo
    if not message.photo:
        return
    

    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    
    # Telegram створює кілька розмірів фото. Беремо останнє (найбільше)
    photo = message.photo[-1]
    
    # Завантажуємо файл у пам'ять (BytesIO)
    file_info = await bot.get_file(photo.file_id)

    # БЕЗПЕКА 2: Заспокоюємо Pylance щодо file_path
    if not file_info.file_path:
        await message.answer("Не зміг прочитати файл. Спробуй ще раз.")
        return
    
    downloaded_file = await bot.download_file(file_info.file_path)


    # БЕЗПЕКА 3: Заспокоюємо Pylance щодо downloaded_file (read)
    if not downloaded_file:
        await message.answer("Не вдалося завантажити фото з серверів Telegram.")
        return
    
    # Конвертуємо байти у текст (Base64)
    image_base64 = base64.b64encode(downloaded_file.read()).decode('utf-8')
    
    # Беремо підпис до фото, або ставимо дефолтне питання
    prompt = message.caption if message.caption else "Прокоментуй це фото у своєму стилі."
    
    logger.info(f"Received photo from {user_id} with prompt: {prompt}")
    # ДОДАТИ:
    chat_history = await db_service.get_chat_history(user_id)

    answer = await llm_service.generate_response(
        prompt=prompt,
        system_prompt=SYSTEM_PROMPT,
        chat_history=chat_history,
        image_base64=image_base64
    )
    
    # ПРО-ФІШКА: Ми зберігаємо в пам'ять лише ТЕКСТ. 
    # Якщо зберігатиBase64, ми витратимо всі токени за 2 повідомлення!
    await db_service.add_message(user_id, "user", f"[Надіслав фотографію]: {prompt}")
    # Обробляємо JSON
    bot_reply = await process_and_save_expense(user_id, answer)
    
    await db_service.add_message(user_id, "assistant", answer)
    await message.answer(bot_reply)
# НОВИЙ ОБРОБНИК: Ловимо голосові та кружечки
@dp.message(F.voice | F.video_note)
async def handle_audio(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    
    # БЕЗПЕКА: Визначаємо, це голос чи кружечок, щоб Pylance не сварився
    if message.voice:
        file_id = message.voice.file_id
    elif message.video_note:
        file_id = message.video_note.file_id
    else:
        return

    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    
    file_info = await bot.get_file(file_id)
    if not file_info.file_path:
        await message.answer("Не зміг прочитати аудіофайл.")
        return
        
    # Створюємо тимчасовий файл на жорсткому диску
    temp_file_path = f"temp_voice_{user_id}.ogg"
    
    # Завантажуємо файл з Telegram (використовуємо destination)
    await bot.download_file(file_info.file_path, destination=temp_file_path)
    
    # 1. Розшифровуємо звук у текст (Whisper)
    transcribed_text = await llm_service.transcribe_audio(temp_file_path)
    
    # Одразу видаляємо тимчасовий файл з диска
    if os.path.exists(temp_file_path):
        os.remove(temp_file_path)
        
    if not transcribed_text or "Вибачте" in transcribed_text:
        await message.answer("Щось зі зв'язком, не розчув. Напиши текстом!")
        return
        
    logger.info(f"User {user_id} said: {transcribed_text}")
    
    # ДОДАТИ: Дістаємо історію з БД перед генерацією відповіді
    chat_history = await db_service.get_chat_history(user_id)
    
    # 2. Відправляємо розшифрований текст нашому AI-асистенту
    answer = await llm_service.generate_response(
        prompt=transcribed_text,
        system_prompt=SYSTEM_PROMPT,
        chat_history=chat_history
    )
    
    # Зберігаємо в пам'ять (з позначкою, що це було сказано голосом)
    await db_service.add_message(user_id, "user", f"[Сказав голосом]: {transcribed_text}")
   # Обробляємо JSON
    bot_reply = await process_and_save_expense(user_id, answer)
    
    await db_service.add_message(user_id, "assistant", answer)
    await message.answer(f"<i>🎙 Ти сказав: {transcribed_text}</i>\n\n{bot_reply}")
    
# Обробник тексту залишається таким самим
@dp.message(F.text)
async def handle_text(message: types.Message):
    if not message.from_user:
        return
    user_id = message.from_user.id

    # БЕЗПЕКА 4: Заспокоюємо Pylance щодо message.text
    if not message.text:
        return


    await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    # ДОДАТИ:
    chat_history = await db_service.get_chat_history(user_id)

    answer = await llm_service.generate_response(
        prompt=message.text,
        system_prompt=SYSTEM_PROMPT,
        chat_history=chat_history
    )
    
   # НОВЕ: Обробляємо JSON і витягуємо текст для користувача
    bot_reply = await process_and_save_expense(user_id, answer)
    
    await db_service.add_message(user_id, "user", message.text)
    await db_service.add_message(user_id, "assistant", answer)
    
    await message.answer(bot_reply)

# Відловлюємо все інше (стікери, гіфки, кружечки), щоб бот не мовчав
@dp.message()
async def handle_other_types(message: types.Message):
    await message.answer("Я розумію тільки текст і картинки. Сховай це неподобство!")

async def handle_health_check(request):
    return web.Response(text="OK")

async def start_health_server():
    app = web.Application()
    app.router.add_get('/', handle_health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', 8000)
    await site.start()

async def main():
    await start_health_server()
    logger.info("Starting Telegram Bot with Vision & Voice & DB...")
    
    # ДОДАТИ: Створюємо таблицю перед запуском бота
    await db_service.create_tables()
    
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())