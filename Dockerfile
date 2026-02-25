# 1. Base Image
FROM python:3.11-slim

# 2. Environment variables
ENV PYTHONDONTWRITEBYTECODE=1 
ENV PYTHONUNBUFFERED=1

# 3. Working directory
WORKDIR /app

# 4. Cache advantage (копіюємо ТІЛЬКИ requirements спочатку)
COPY requirements.txt .

# 5. Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# 6. Copy code
COPY src/ ./src/

# 7. Create logs dir
RUN mkdir -p /app/logs

# 8. Run command
CMD ["python", "-m", "src.main"]