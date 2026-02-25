import asyncio

import httpx

from src.core.logger import logger


async def fetch_joke_with_retry():
    # Безкоштовне публічне API для програмістських жартів
    url = "https://official-joke-api.appspot.com/jokes/programming/random"
    max_retries = 3
    timeout = 5.0 # Обмеження часу (Timeout)

    # Відкриваємо асинхронну сесію (як браузер без інтерфейсу)
    async with httpx.AsyncClient() as client:
        # Retry логіка: пробуємо кілька разів
        for attempt in range(max_retries):
            try:
                logger.info(f"Спроба {attempt + 1}: Відправляємо GET запит...")
                
                # Робимо GET-запит
                response = await client.get(url, timeout=timeout)
                
                # Перевіряємо HTTP статус (якщо не 200, викине помилку)
                response.raise_for_status() 
                
                # Парсимо відповідь із JSON у Python-список/словник
                data = response.json()
                
                # Витягуємо дані (API повертає список з одним об'єктом)
                setup = data[0]['setup']
                punchline = data[0]['punchline']
                
                print("\n" + "="*40)
                print(f"🟢 Статус код: {response.status_code}")
                print(f"❓ {setup}")
                print(f"❗️ {punchline}")
                print("="*40 + "\n")
                
                return data # Успіх - виходимо з функції
                
            except httpx.HTTPStatusError as e:
                # Обробка статусів (наприклад 404 або 500)
                logger.error(f"Сервер повернув помилку: {e.response.status_code}")
                break # Якщо помилка логічна, повторювати немає сенсу
                
            except httpx.RequestError as e:
                # Обробка проблем з інтернетом або таймаутів
                logger.error(f"Помилка мережі: {e}")
                if attempt == max_retries - 1:
                    logger.error("❌ Всі спроби вичерпано. Зв'язок втрачено.")
                else:
                    logger.warning("⏳ Чекаємо 2 секунди перед повтором...")
                    await asyncio.sleep(2)

if __name__ == "__main__":
    asyncio.run(fetch_joke_with_retry())