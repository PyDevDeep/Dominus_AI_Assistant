from datetime import datetime
from typing import Any

from openai import AsyncOpenAI

from src.core.config import settings
from src.core.logger import logger


class LLMService:
    def __init__(self):
        self.client = AsyncOpenAI(
            api_key=settings.OPENAI_API_KEY.get_secret_value(),
            timeout=30.0
        )
        self.model = "gpt-4o-mini" 

    # 1. Виправляємо першу помилку, додаючи list | None
    async def generate_response(self, prompt: str, system_prompt: str = "Ти корисний AI-асистент.", chat_history: list | None = None, image_base64: str | None = None) -> str:
        if chat_history is None:
            chat_history = []
            
        try:
            logger.debug(f"Sending request to OpenAI. Prompt length: {len(prompt)}")
            
            # 2. Виправляємо другу помилку, додаючи тип list[Any]
            # Додаємо ШІ розуміння поточного часу
            current_date = datetime.now().strftime("%Y-%m-%d")
            dynamic_system_prompt = f"{system_prompt}\n\n[СИСТЕМНА ІНФОРМАЦІЯ] Сьогодні: {current_date}."
            
            messages: list[Any] = [{"role": "system", "content": dynamic_system_prompt}]
            messages.extend(chat_history)
           # Якщо є картинка, формуємо спеціальний масив
            if image_base64:
                user_message = {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image_base64}"
                            }
                        }
                    ]
                }
            else:
                # Звичайне текстове повідомлення
                user_message = {"role": "user", "content": prompt}
                
            messages.append(user_message)
           
            
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.5, # Зменшуємо креативність
                max_tokens=200,
                response_format={"type": "json_object"} # Додали жорсткий JSON
            )
            
            result = response.choices[0].message.content
            
            if not result:
                logger.warning("OpenAI returned empty content (None).")
                return "Вибачте, я не зміг згенерувати відповідь."
                
            logger.info("Successfully generated AI response.")
            return result
            
        except Exception as e:
            logger.error(f"OpenAI API Error: {e}")
            return "Вибачте, сталася технічна помилка при зв'язку з AI."
        
        # НОВИЙ МЕТОД: Розшифровка аудіо (Whisper)
    async def transcribe_audio(self, audio_file_path: str) -> str:
        try:
            logger.debug("Sending audio to OpenAI Whisper...")
            
            # Відкриваємо збережений аудіофайл для читання в бінарному режимі
            with open(audio_file_path, "rb") as audio_file:
                # Викликаємо модель whisper-1
                transcript = await self.client.audio.transcriptions.create(
                    model="whisper-1", 
                    file=audio_file,
                    response_format="text" # Просимо повернути просто текст
                )
            
            logger.info(f"Successfully transcribed audio: {transcript}")
            return transcript
            
        except Exception as e:
            logger.error(f"OpenAI Audio Error: {e}")
            return "Вибачте, я не зміг розібрати це голосове повідомлення."

    async def get_timezone_from_location(self, location: str) -> str:
        # Унікальна назва змінної, щоб не плутати з головним промптом бота
        geo_system_prompt = (
            "Ти точний географічний API. Твоя єдина задача — перетворити "
            "назву міста та країни на стандартний формат часового поясу IANA (наприклад, Europe/Kyiv). "
            "Відповідай ТІЛЬКИ назвою часового поясу. Жодних крапок, пояснень чи інших слів."
        )
        
        try:
            logger.debug(f"Requesting timezone for location: {location}")
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": geo_system_prompt},
                    {"role": "user", "content": location}
                ],
                temperature=0.0,
                max_tokens=20
            )
            
            result = response.choices[0].message.content
            return result.strip() if result else "Europe/Kyiv" 
            
        except Exception as e:
            logger.error(f"Timezone API Error: {e}")
            return "Europe/Kyiv"
        
llm_service = LLMService()