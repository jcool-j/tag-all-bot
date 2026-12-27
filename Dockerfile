FROM python:3.12-slim
WORKDIR /app
COPY bot.py .
ENV DB_PATH=/data/tag-all.db
CMD ["python3", "bot.py"]
