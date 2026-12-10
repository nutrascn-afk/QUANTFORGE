FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY frontend ./frontend
COPY telegram_bot ./telegram_bot
ENV PAPER_MODE=true LIVE_TRADING_ENABLED=false DATABASE_PATH=/data/quantforge.db
RUN mkdir -p /data
EXPOSE 8000
CMD ["uvicorn","backend.main:app","--host","0.0.0.0","--port","8000"]
