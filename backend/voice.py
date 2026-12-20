"""Single-worker MLX inference. The audio loop never waits for an MLX call."""

import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1] / "models"
QUESTION = {
    "turn_completion": {
        "type": "noul",
        "instructions": "Has the speaker finished their current conversational turn by the end of this audio?",
        "criteria": {
            "true": "The speaker has finished their turn.",
            "false": "The speaker has not finished their turn.",
        },
    }
}


class Voice:
    def load(self):
        import mlx.core as mx
        from mlx_audio.stt.utils import load_model as load_asr
        from mlx_audio.tts.utils import load_model as load_tts
        from mlx_vlm import load, predict

        mx.set_cache_limit(512 * 1024**2)
        self.asr = load_asr(str(ROOT / "asr"))
        self.tts = load_tts(str(ROOT / "tts"))
        self.jev = load(str(ROOT / "jev"))
        self.predict = predict

    def warmup(self):
        # Exercise decoder and recognizers with private, in-memory synthetic PCM.
        # No microphone, network request or audio output during startup.
        samples = bytearray()
        for pcm, rate in self.speak("你好。"):
            samples.extend(pcm)
            if len(samples) >= rate * 2:
                break
        data = np.frombuffer(samples, "<i2")
        indices = np.arange(0, len(data), rate / 16000).astype(int)
        self.recognize(data[indices].tobytes())

    def transcribe(self, pcm):
        waveform = np.frombuffer(pcm, "<i2").astype("float32") / 32768
        return self.asr.generate(
            waveform, max_tokens=160, language="Chinese"
        ).text.strip()

    def recognize(self, pcm):
        waveform = np.frombuffer(pcm, "<i2").astype("float32") / 32768
        block = 468 * 1024
        text = "".join(
            self.transcribe(pcm[i : i + block]) for i in range(0, len(pcm), block)
        )
        decision = self.predict(
            *self.jev, None, QUESTION, audio=[waveform[-128000:]], audio_roles=["input"]
        )
        return text, float(decision["answers"]["turn_completion"]["probability"])

    def preview(self, speaker):
        if speaker not in self.tts.supported_speakers:
            raise ValueError("Unknown speaker")
        sample = ROOT.parent / "examples" / "voices" / (speaker + ".wav")
        if not sample.is_file():
            yield from self.speak("你好，我是小澜，今天想聊点什么？", speaker)
            return
        with wave.open(str(sample), "rb") as src:
            while block := src.readframes(7680):
                yield block, src.getframerate()

    def speak(self, text, speaker="vivian"):
        for item in self.tts.generate_custom_voice(
            text=text,
            speaker=speaker,
            language="chinese",
            stream=True,
            streaming_interval=0.32,
            max_tokens=min(420, 36 + 7 * len(text)),
        ):
            audio = np.asarray(item.audio, dtype=np.float32).reshape(-1)
            if audio.size:
                yield (
                    (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(),
                    int(item.sample_rate),
                )
