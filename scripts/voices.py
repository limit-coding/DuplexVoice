"""Render the same short sentence with each bundled Qwen speaker."""

import wave
from pathlib import Path

import mlx.core as mx
from mlx_audio.tts.utils import load_model

from backend.voice import ROOT, Voice

if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "examples" / "voices"
    out.mkdir(exist_ok=True, parents=True)
    model = Voice()
    model.tts = load_model(str(ROOT / "tts"))
    for speaker in model.tts.supported_speakers:
        mx.random.seed({"aiden": 42, "eric": 42, "uncle_fu": 6}.get(speaker, 19))
        path = out / (speaker + ".wav")
        data = b"".join(
            pcm
            for pcm, rate in model.speak("你好，我是小澜，今天想聊点什么？", speaker)
            if rate == 24000
        )
        assert len(data) > 24000
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            f.writeframes(data)
        print(speaker, len(data) / 48000, flush=True)
