FROM python:3.12-slim
WORKDIR /app
COPY bot.py entrypoint.sh ./
RUN mkdir -p /data && useradd -m bot && chown bot /data && chmod +x entrypoint.sh
ENV DB_PATH=/data/tag-all.db
CMD ["./entrypoint.sh"]
