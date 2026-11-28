#!/usr/bin/env bash
# Tắt máy chủ, trả lại GPU.
pkill -u "$USER" -f "lt_engine.py" && echo "ENGINE STOPPED" || echo "ENGINE NOT RUNNING"
pkill -u "$USER" -f "asr_server.py" && echo "ASR STOPPED" || echo "ASR NOT RUNNING"
