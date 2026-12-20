"""Streaming speech boundaries for a single 16 kHz mono signed-PCM stream."""

import math
import re
import sys
import unicodedata
from array import array
from collections import deque

try:
    from silero_vad_lite import SileroVAD
except (ImportError, OSError):
    SileroVAD = None


_FRAME_BYTES = 512 * 2  # Silero consumes exactly 32 ms per call.
_ONSET = 3
_SUSTAINED = 14
_QUIET = 12
_PRE_ROLL = 6
_POST_ROLL = 3
_MAX_BYTES = (15_000 // 32) * _FRAME_BYTES


class Segmenter:
    """Return ordered start, sustained and end events, even across odd byte splits."""

    def __init__(self):
        try:
            self._vad = SileroVAD(16000) if SileroVAD else None
        except (RuntimeError, OSError, ValueError):
            self._vad = None
        self.reset()

    @property
    def backend(self) -> str:
        return "silero" if self._vad is not None else "energy"

    def reset(self) -> None:
        """Discard partial input, speaker history and any in-progress utterance."""
        if self._vad is not None:
            if hasattr(self._vad, "reset"):
                self._vad.reset()
            else:  # Older silero-vad-lite versions lack reset().
                self._vad = SileroVAD(16000)
        self._pending = bytearray()
        self._history = deque(maxlen=_PRE_ROLL + _ONSET)
        self._audio = bytearray()
        self._noise = 35.0
        self._voiced = self._quiet = 0

    def _speech(self, frame: bytes) -> bool:
        samples = array("h", frame)
        if sys.byteorder != "little":
            samples.byteswap()
        active = bool(self._audio)
        if self._vad is not None:
            normalized = array("f", (s / 32768.0 for s in samples))
            try:
                return self._vad.process(normalized.tobytes()) >= (
                    0.35 if active else 0.5
                )
            except (RuntimeError, OSError, ValueError):
                self._vad = None

        # The fallback tracks the ambient RMS only during quiet frames. Exclude
        # DC offset so a biased microphone cannot keep an utterance open.
        mean = sum(samples) / len(samples)
        rms = math.sqrt(
            max(0, sum(s * s for s in samples) / len(samples) - mean * mean)
        )
        threshold = max(90, 1.8 * self._noise) if active else max(130, 3 * self._noise)
        if rms >= threshold:
            return True
        self._noise += 0.05 * (rms - self._noise)
        return False

    @property
    def voiced_bytes(self):
        return len(self._audio) if self._quiet == 0 else 0

    def snapshot(self):
        return bytes(self._audio)

    def feed(self, pcm: bytes) -> list[tuple[str, bytes]]:
        events = []
        self._pending.extend(pcm)
        full = len(self._pending) // _FRAME_BYTES * _FRAME_BYTES
        for offset in range(0, full, _FRAME_BYTES):
            frame = bytes(self._pending[offset : offset + _FRAME_BYTES])
            speech = self._speech(frame)
            if not self._audio:
                self._history.append(frame)
                self._voiced = self._voiced + 1 if speech else 0
                if self._voiced == _ONSET:
                    self._audio.extend(b"".join(self._history))
                    self._history.clear()
                    events.append(("start", b""))
                continue

            self._audio.extend(frame)
            if speech:
                self._quiet = 0
                self._voiced += 1
                if self._voiced == _SUSTAINED:
                    events.append(("sustained", b""))
            else:
                self._quiet += 1

            if self._quiet >= _QUIET or len(self._audio) >= _MAX_BYTES:
                trim = max(0, self._quiet - _POST_ROLL) * _FRAME_BYTES
                events.append(("end", bytes(self._audio[: len(self._audio) - trim])))
                self._audio.clear()
                self._voiced = self._quiet = 0
        del self._pending[:full]
        return events


def _phrase(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", text)


_ACK = re.compile(
    r"(?:嗯|恩|唔|哦|噢|啊|对|好){1,5}|好的|好啊|对的|是的|是啊|没错|明白了?|知道了|"
    r"ok(?:ay)?|uhhuh|m+h+m+|yeah|yep|right|gotit"
)
_STOP = re.compile(
    r"(?:请|麻烦你)?(?:停{1,3}|停下|停一下|暂停|暂停一下|停止|停止播放|停止说话|"
    r"别说了|别讲了|不要说了|打住|等一下|等一等|等等|安静)(?:吧|了)?|"
    r"(?:please)?(?:stop|pause|stoptalking|holdon|wait)(?:please)?"
)


def is_ack(text: str) -> bool:
    """Recognize short standalone backchannels without swallowing a new request."""
    return _ACK.fullmatch(_phrase(text)) is not None


def is_stop(text: str, *, replying: bool = False) -> bool:
    """Only a standalone interruption command should cancel the assistant."""
    phrase = _phrase(text)
    # A short isolated 停一下 can be decoded as 听一下. Preserve genuine
    # requests like 听一下这段音乐 and only resolve ambiguity during a reply.
    return (replying and phrase == "听一下") or _STOP.fullmatch(phrase) is not None
