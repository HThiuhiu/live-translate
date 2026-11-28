#!/usr/bin/env bash
# Cài máy chủ dịch + đọc vào ~/live_translate trên máy GPU. Không cần sudo. Chạy lại bao nhiêu lần cũng được.
# Gỡ sạch: ~/live_translate/stop.sh; rm -rf ~/live_translate   (model nằm trong ~/.cache/huggingface)
set -euo pipefail
mkdir -p ~/live_translate/models
cd ~/live_translate

echo "[1/5] mã nguồn VieNeu-TTS (lấy ứng dụng API đọc)"
[ -d VieNeu-TTS ] || git clone --depth 1 https://github.com/pnnbao97/VieNeu-TTS.git

echo "[2/5] môi trường Python 3.12"
[ -x env/bin/python ] || ~/miniconda3/bin/conda create -y -q -p ~/live_translate/env python=3.12

echo "[3/5] thư viện"
env/bin/python -m pip install -q --upgrade pip
env/bin/python -m pip install -q "vieneu[cuda]" "transformers==4.57.6" ctranslate2 sentencepiece protobuf

echo "[4/5] model dịch Anh -> Việt (chuyển sang CTranslate2, float16)"
env/bin/python - <<'PY'
import os
out = os.path.expanduser("~/live_translate/models/en2vi-ct2")
name = "vinai/vinai-translate-en2vi-v2"
if not os.path.exists(os.path.join(out, "model.bin")):
    from ctranslate2.converters import TransformersConverter
    TransformersConverter(name).convert(out, quantization="float16", force=True)
from transformers import AutoTokenizer
AutoTokenizer.from_pretrained(name, src_lang="en_XX").save_pretrained(out)
print("model dịch:", out)
PY
env/bin/python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"

echo "[5/5] môi trường nhận giọng (onnxruntime-gpu, tách riêng để không đụng thư viện của bộ đọc)"
[ -x env_asr/bin/python ] || ~/miniconda3/bin/conda create -y -q -p ~/live_translate/env_asr python=3.12
env_asr/bin/python -m pip install -q --upgrade pip
env_asr/bin/python -m pip install -q "onnxruntime-gpu[cuda,cudnn]" "onnx-asr[hub]" fastapi uvicorn numpy
env_asr/bin/python -c "import onnxruntime as o; o.preload_dlls(); print('onnxruntime', o.__version__, o.get_available_providers())"
echo SETUP_DONE
