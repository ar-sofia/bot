FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --create-home --uid 10001 bot && mkdir /app/.runtime && chown bot:bot /app/.runtime
COPY voterbot /app/voterbot
COPY knowledge /app/knowledge
COPY bot.py /app/bot.py
USER bot
CMD ["python", "bot.py"]
