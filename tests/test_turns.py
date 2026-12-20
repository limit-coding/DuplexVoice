import struct
import unittest
from unittest.mock import patch

from backend import turns


def tone(level=1500):
    # A 500 Hz square wave for deterministic energy-detector tests.
    return struct.pack("<32h", *([level] * 16 + [-level] * 16)) * 16


VOICE = tone()
QUIET = bytes(1024)


class SegmenterTests(unittest.TestCase):
    def setUp(self):
        with patch.object(turns, "SileroVAD", None):
            self.seg = turns.Segmenter()

    def test_boundaries_and_padding(self):
        self.assertEqual(self.seg.feed(QUIET * 25 + VOICE * 2), [])
        self.assertEqual(self.seg.feed(VOICE), [("start", b"")])
        self.assertEqual(self.seg.feed(VOICE * 10), [])
        self.assertEqual(self.seg.feed(VOICE), [("sustained", b"")])
        self.assertEqual(self.seg.feed(QUIET * 11), [])
        self.assertEqual(
            self.seg.feed(QUIET), [("end", QUIET * 6 + VOICE * 14 + QUIET * 3)]
        )

    def test_odd_chunks_and_multiple_turns(self):
        audio = VOICE * 4 + QUIET * 12 + VOICE * 16 + QUIET * 12
        expected = self.seg.feed(audio)
        self.assertEqual(
            [e for e, _ in expected], ["start", "end", "start", "sustained", "end"]
        )
        self.seg.reset()
        actual = []
        for start in range(0, len(audio), 317):
            actual.extend(self.seg.feed(audio[start : start + 317]))
        self.assertEqual(actual, expected)

    def test_short_gap_does_not_count_as_speech(self):
        self.assertEqual(self.seg.feed(VOICE * 7 + QUIET * 11), [("start", b"")])
        self.assertEqual(self.seg.feed(VOICE * 7), [("sustained", b"")])
        self.assertEqual(
            self.seg.feed(QUIET * 12),
            [("end", VOICE * 7 + QUIET * 11 + VOICE * 7 + QUIET * 3)],
        )

    def test_noise_reset_and_incomplete_frame(self):
        self.assertEqual(self.seg.backend, "energy")
        self.assertEqual(self.seg.feed(tone(80) * 80 + tone(180) * 8), [])
        self.assertEqual(self.seg.feed(VOICE * 4 + b"\xaa"), [("start", b"")])
        self.seg.reset()
        self.assertEqual(self.seg.feed(QUIET * 15), [])
        self.assertEqual(self.seg.feed(VOICE * 2 + QUIET * 15), [])
        self.assertEqual(self.seg.feed(b""), [])

    def test_continuous_voice_splits_without_losing_samples(self):
        audio = VOICE * 500
        events = self.seg.feed(audio + QUIET * 12)
        clips = [pcm for e, pcm in events if e == "end"]
        self.assertEqual(len(clips), 2)
        self.assertLessEqual(len(clips[0]), 15 * 32000)
        self.assertGreater(len(clips[0]), 14.9 * 32000)
        self.assertEqual(b"".join(clips), audio + QUIET * 3)

    def test_silero_format_and_fallback_on_failure(self):
        with patch.object(turns, "SileroVAD") as factory:
            vad = factory.return_value
            vad.process.return_value = 0.98
            seg = turns.Segmenter()
            self.assertEqual(seg.backend, "silero")
            self.assertEqual(seg.feed(VOICE * 3), [("start", b"")])
            frame = vad.process.call_args.args[0]
            self.assertEqual(len(frame), 512 * 4)
            self.assertAlmostEqual(struct.unpack_from("f", frame)[0], 1500 / 32768)
            seg.reset()
            vad.reset.assert_called()
            vad.process.side_effect = RuntimeError("unavailable")
            self.assertEqual(seg.feed(VOICE * 3), [("start", b"")])
            self.assertEqual(seg.backend, "energy")

    @unittest.skipUnless(turns.SileroVAD, "optional Silero package not installed")
    def test_installed_silero_accepts_silence(self):
        seg = turns.Segmenter()
        for _ in range(2):
            self.assertEqual(seg.feed(QUIET * 40), [])
            self.assertEqual(seg.backend, "silero")
            seg.reset()


class PhraseTests(unittest.TestCase):
    def test_backchannels(self):
        for text in ("嗯，嗯。", "对对对！", "哦。", "好的", "OK!", "Uh-huh"):
            self.assertTrue(turns.is_ack(text), text)
        for text in (
            "",
            "嗯，换个话题",
            "对吗",
            "好好说",
            "嗯，我不同意",
            "okay, what next?",
        ):
            self.assertFalse(turns.is_ack(text), text)

    def test_stop_homophone_requires_active_reply(self):
        self.assertFalse(turns.is_stop("听一下。"))
        self.assertTrue(turns.is_stop("听一下。", replying=True))
        self.assertFalse(turns.is_stop("听一下这段音乐。", replying=True))

    def test_standalone_stops(self):
        for text in (
            "停！",
            "停停停",
            "别说了。",
            "请暂停一下",
            "等一下",
            "Stop, please.",
        ):
            self.assertTrue(turns.is_stop(text), text)
            self.assertFalse(turns.is_ack(text), text)
        for text in (
            "",
            "别停",
            "请不要停止",
            "停车场在哪？",
            "等一下再说原因",
            "don't stop",
        ):
            self.assertFalse(turns.is_stop(text), text)


if __name__ == "__main__":
    unittest.main()
