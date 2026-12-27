FROM python:3.12-slim
WORKDIR /app
COPY bot.py .
RUN mkdir -p /data && useradd -m bot && chown bot /data
USER bot
ENV DB_PATH=/data/tag-all.db
CMD ["python3", "bot.py"]
