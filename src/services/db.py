from datetime import datetime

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
                CREATE TABLE IF NOT EXISTS user_limits (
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

    async def delete_expense(self, expense_id: int):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM expenses WHERE id = $1", expense_id)
            return True

    async def get_last_expenses(self, user_id: int, limit: int = 5):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            return await conn.fetch(
                "SELECT id, amount, category, timestamp FROM expenses WHERE user_id = $1 ORDER BY timestamp DESC LIMIT $2", 
                user_id, limit
            )
    
    async def get_statistics(self, user_id: int, period: str = "all") -> dict:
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
                INSERT INTO user_limits (user_id, monthly_limit) 
                VALUES ($1, $2)
                ON CONFLICT (user_id) DO UPDATE SET monthly_limit = $2
            """, user_id, limit)

    async def get_user_limit(self, user_id: int):
        pool = await self.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT monthly_limit FROM user_limits WHERE user_id = $1", user_id)
            return row["monthly_limit"] if row else None

db_service = DatabaseService()