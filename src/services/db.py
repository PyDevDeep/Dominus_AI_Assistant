import zoneinfo
from datetime import datetime, timedelta

import asyncpg

from src.core.config import settings
from src.core.logger import logger


class DatabaseService:
    def __init__(self):
        self._pool: asyncpg.Pool | None = None

    async def get_pool(self) -> asyncpg.Pool:
        if not self._pool:
            self._pool = await asyncpg.create_pool(settings.DATABASE_URL.get_secret_value())
        if not self._pool:
            raise RuntimeError("Failed to connect to Supabase!")
        return self._pool

    async def create_tables(self):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS expenses (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id BIGINT PRIMARY KEY,
                    monthly_limit REAL DEFAULT 0, 
                    timezone TEXT DEFAULT 'Europe/Kyiv'
                );
                CREATE TABLE IF NOT EXISTS incomes (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    amount REAL NOT NULL,
                    source TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );               
            """)
            
            # Конвертуємо старі NULL у 0 для існуючих марнотратників
            await conn.execute("UPDATE user_settings SET monthly_limit = 0 WHERE monthly_limit IS NULL;")
            
            logger.info("PostgreSQL tables checked/created!")
            
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS expenses (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id BIGINT PRIMARY KEY,
                    monthly_limit REAL NOT NULL
                );
            """)
            logger.info("PostgreSQL tables checked/created!")

    async def add_message(self, user_id: int, role: str, content: str):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO messages (user_id, role, content) VALUES ($1, $2, $3)", 
                user_id, role, content
            )

    async def get_chat_history(self, user_id: int, limit: int = 20):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT role, content FROM messages WHERE user_id = $1 ORDER BY timestamp DESC LIMIT $2", 
                user_id, limit
            )
            return [{"role": r["role"], "content": r["content"]} for r in rows][::-1]

    async def add_expense(self, user_id: int, amount: float, category: str, description: str, date: str | None = None):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            if date:
                parsed_date = datetime.strptime(f"{date} 12:00:00", "%Y-%m-%d %H:%M:%S")
                await conn.execute(
                    "INSERT INTO expenses (user_id, amount, category, description, timestamp) VALUES ($1, $2, $3, $4, $5)", 
                    user_id, amount, category, description, parsed_date
                )
            else:
                await conn.execute(
                    "INSERT INTO expenses (user_id, amount, category, description) VALUES ($1, $2, $3, $4)", 
                    user_id, amount, category, description
                )

    async def add_income(self, user_id: int, amount: float, source: str = "Різне"):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO incomes (user_id, amount, source) VALUES ($1, $2, $3)", 
                user_id, amount, source
            )

    async def delete_expense(self, expense_id: int):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM expenses WHERE id = $1", expense_id)
            return True

    async def delete_income(self, income_id: int):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM incomes WHERE id = $1", income_id)
            return True

    async def get_last_transactions(self, user_id: int, limit: int = 5, offset: int = 0):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            # Об'єднуємо витрати та доходи в одну таблицю на льоту
            query = """
                SELECT id, amount, category as title, timestamp, 'exp' as type 
                FROM expenses WHERE user_id = $1
                UNION ALL
                SELECT id, amount, source as title, timestamp, 'inc' as type 
                FROM incomes WHERE user_id = $1
                ORDER BY timestamp DESC
                LIMIT $2 OFFSET $3
            """
            return await conn.fetch(query, user_id, limit, offset)

    async def get_transactions_count(self, user_id: int) -> int:
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT SUM(c) as count FROM (
                    SELECT COUNT(*) as c FROM expenses WHERE user_id = $1
                    UNION ALL
                    SELECT COUNT(*) as c FROM incomes WHERE user_id = $1
                ) as t
            """, user_id)
            return row["count"] if row and row["count"] else 0
    
    async def get_statistics(self, user_id: int, period: str = "all") -> dict:
        pool = await self.get_pool()
        
        # Отримуємо часовий пояс користувача (або дефолтний Київ)
        tz_str = await self.get_user_timezone(user_id)
        try:
            user_tz = zoneinfo.ZoneInfo(tz_str)
        except Exception:
            user_tz = zoneinfo.ZoneInfo("Europe/Kyiv")
            
        # Поточний час у зоні користувача
        now_local = datetime.now(user_tz)
        start_utc_naive = None
        
        # Визначаємо початок періоду локально, потім переводимо в UTC для бази
        if period == "day":
            start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)
        elif period == "week":
            start_local = now_local - timedelta(days=7)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)
        elif period == "month":
            start_local = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)

        # === ОСЬ ТОЙ ШМАТОК КОДУ, ПРО ЯКИЙ ТИ ПИТАВ ===
        async with pool.acquire() as conn:
            if start_utc_naive:
                query_total = "SELECT SUM(amount) as total FROM expenses WHERE user_id = $1 AND timestamp >= $2"
                query_cats = "SELECT category, SUM(amount) as cat_total FROM expenses WHERE user_id = $1 AND timestamp >= $2 GROUP BY category"
                query_income = "SELECT SUM(amount) as total_inc FROM incomes WHERE user_id = $1 AND timestamp >= $2"
                
                total_row = await conn.fetchrow(query_total, user_id, start_utc_naive)
                rows = await conn.fetch(query_cats, user_id, start_utc_naive)
                inc_row = await conn.fetchrow(query_income, user_id, start_utc_naive)
            else:
                query_total = "SELECT SUM(amount) as total FROM expenses WHERE user_id = $1"
                query_cats = "SELECT category, SUM(amount) as cat_total FROM expenses WHERE user_id = $1 GROUP BY category"
                query_income = "SELECT SUM(amount) as total_inc FROM incomes WHERE user_id = $1"
                
                total_row = await conn.fetchrow(query_total, user_id)
                rows = await conn.fetch(query_cats, user_id)
                inc_row = await conn.fetchrow(query_income, user_id)
                
            total = total_row["total"] if total_row and total_row["total"] else 0.0
            total_inc = inc_row["total_inc"] if inc_row and inc_row["total_inc"] else 0.0
            
            return {
                "total": total, 
                "total_income": total_inc,
                "categories": {r["category"]: r["cat_total"] for r in rows}
            }
        pool = await self.get_pool()
        
        # Отримуємо часовий пояс користувача (або дефолтний Київ)
        tz_str = await self.get_user_timezone(user_id)
        try:
            user_tz = zoneinfo.ZoneInfo(tz_str)
        except Exception:
            user_tz = zoneinfo.ZoneInfo("Europe/Kyiv")
            
        # Поточний час у зоні користувача
        now_local = datetime.now(user_tz)
        start_utc_naive = None
        
        # Визначаємо початок періоду локально, потім переводимо в UTC для бази
        if period == "day":
            # Початок сьогоднішнього дня (00:00) за локальним часом
            start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)
        elif period == "week":
            # Останні 7 днів за локальним часом
            start_local = now_local - timedelta(days=7)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)
        elif period == "month":
            # Початок поточного місяця (1-ше число, 00:00) за локальним часом
            start_local = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            start_utc_naive = start_local.astimezone(zoneinfo.ZoneInfo("UTC")).replace(tzinfo=None)

        async with pool.acquire() as conn:
            if start_utc_naive:
                query_total = "SELECT SUM(amount) as total FROM expenses WHERE user_id = $1 AND timestamp >= $2"
                query_cats = "SELECT category, SUM(amount) as cat_total FROM expenses WHERE user_id = $1 AND timestamp >= $2 GROUP BY category"
                
                total_row = await conn.fetchrow(query_total, user_id, start_utc_naive)
                rows = await conn.fetch(query_cats, user_id, start_utc_naive)
            else:
                query_total = "SELECT SUM(amount) as total FROM expenses WHERE user_id = $1"
                query_cats = "SELECT category, SUM(amount) as cat_total FROM expenses WHERE user_id = $1 GROUP BY category"
                
                total_row = await conn.fetchrow(query_total, user_id)
                rows = await conn.fetch(query_cats, user_id)
                
            total = total_row["total"] if total_row and total_row["total"] else 0.0
            return {"total": total, "categories": {r["category"]: r["cat_total"] for r in rows}}
        
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            time_filter = ""
            if period == "day":
                time_filter = " AND timestamp >= NOW() - INTERVAL '1 day'"
            elif period == "week":
                time_filter = " AND timestamp >= NOW() - INTERVAL '7 days'"
            elif period == "month":
                time_filter = " AND timestamp >= NOW() - INTERVAL '1 month'"
                
            total_row = await conn.fetchrow(
                f"SELECT SUM(amount) as total FROM expenses WHERE user_id = $1{time_filter}", 
                user_id
            )
            total = total_row["total"] if total_row and total_row["total"] else 0.0
            
            rows = await conn.fetch(
                f"SELECT category, SUM(amount) as cat_total FROM expenses WHERE user_id = $1{time_filter} GROUP BY category", 
                user_id
            )
            return {"total": total, "categories": {r["category"]: r["cat_total"] for r in rows}}

    async def set_user_limit(self, user_id: int, limit: float):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO user_settings (user_id, monthly_limit) 
                VALUES ($1, $2)
                ON CONFLICT (user_id) DO UPDATE SET monthly_limit = $2
            """, user_id, limit)

    async def get_user_limit(self, user_id: int) -> float:
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT monthly_limit FROM user_settings WHERE user_id = $1", user_id)
            # Повертаємо гарантований float (0.0), щоб уникнути помилок Pylance
            return row["monthly_limit"] if row and row["monthly_limit"] is not None else 0.0

    async def set_user_timezone(self, user_id: int, timezone: str):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            # Тепер ми завжди вставляємо 0 як базовий ліміт для нових користувачів
            await conn.execute("""
                INSERT INTO user_settings (user_id, timezone, monthly_limit) 
                VALUES ($1, $2, 0)
                ON CONFLICT (user_id) DO UPDATE SET timezone = $2
            """, user_id, timezone)

    async def get_user_timezone(self, user_id: int) -> str:
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT timezone FROM user_settings WHERE user_id = $1", user_id)
            # Повертаємо Київ за замовчуванням, якщо налаштувань ще немає
            return row["timezone"] if row and row["timezone"] else "Europe/Kyiv"    

db_service = DatabaseService()