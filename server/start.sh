#!/usr/bin/env bash
# Bật máy chủ trên máy GPU (nếu chưa chạy): nhận giọng (cổng 8018, nội bộ) + dịch/đọc/cửa vào (cổng 8017).
# Cả hai chỉ nghe ở 127.0.0.1.
cd ~/live_translate || exit 1
PORT="${PORT:-8017}"
export TOKENIZERS_PARALLELISM=false
if [ -x env_asr/bin/python ] && ! pgrep -u "$USER" -f "asr_server.py" > /dev/null; then
  setsid nohup env_asr/bin/python asr_server.py > asr.log 2>&1 < /dev/null &
  echo "ASR STARTED"
fi
if pgrep -u "$USER" -f "lt_engine.py" > /dev/null; then
  echo "RUNNING"
  exit 0
fi
NV=""
for d in "$PWD"/env/lib/python3.12/site-packages/nvidia/*/lib; do NV="$NV:$d"; done
export LD_LIBRARY_PATH="${NV#:}:${LD_LIBRARY_PATH:-}"
export HOST=127.0.0.1 PORT VIENEU_MAX_STREAMS=2 VIENEU_WATERMARK=0
setsid nohup env/bin/python lt_engine.py > engine.log 2>&1 < /dev/null &
echo "STARTED"
