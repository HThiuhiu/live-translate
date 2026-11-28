"""Silero VAD (ONNX) chạy từng khung 32 ms @16 kHz. Trả về xác suất có tiếng nói."""
from __future__ import annotations

import numpy as np

FRAME = 512      # mẫu / khung @16 kHz
CONTEXT = 64     # mẫu ngữ cảnh ghép trước mỗi khung (Silero v5)
SR = 16000


class SileroVad:
    def __init__(self):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        try:                                   # đã tải rồi thì không hỏi mạng nữa (mạng quốc tế chậm)
            path = hf_hub_download("istupakov/silero-vad-onnx", "silero_vad.onnx", local_files_only=True)
        except Exception:
            path = hf_hub_download("istupakov/silero-vad-onnx", "silero_vad.onnx")
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])
        self._sr = np.array([SR], dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), np.float32)
        self._ctx = np.zeros(CONTEXT, np.float32)

    def prob(self, frame: np.ndarray) -> float:
        x = np.concatenate([self._ctx, frame]).astype(np.float32)[None, :]
        out, self._state = self.sess.run(["output", "stateN"], {"input": x, "state": self._state, "sr": self._sr})
        self._ctx = frame[-CONTEXT:].copy()
        return float(out[0, 0])


class EnergyVad:
    """Dự phòng / dùng trong test: coi là có tiếng khi RMS vượt ngưỡng dBFS."""

    def __init__(self, thr_db: float = -45.0):
        self.thr = thr_db

    def reset(self) -> None:
        pass

    def prob(self, frame: np.ndarray) -> float:
        db = 20.0 * np.log10(float(np.sqrt(np.mean(frame * frame))) + 1e-9)
        return 1.0 if db > self.thr else 0.0
