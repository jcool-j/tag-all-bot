#!/bin/sh
mkdir -p /data
chown -R bot:bot /data 2>/dev/null || true
exec su bot -c "python3 bot.py"
