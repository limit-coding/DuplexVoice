import asyncio
import unittest
from unittest.mock import patch

from backend.server import Session, split_phrase


class Fake:
    text = "嗯嗯。"
    prob = 0.95

    def recognize(self, pcm):
        return self.text, self.prob

    def preview(self, speaker):
        return self.speak("试听", speaker)

    def speak(self, text, speaker="vivian"):
        for i in range(3):
            yield b"\x00\x01" * 160, 24000


async def two_sentences(key, messages):
    yield "第一句。第二句。"


class Conversation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.s = Session(Fake(), lambda event, **kw: self.events.append((event, kw)))
        self.s.listening = True
        self.mock = patch("backend.server.stream_reply", two_sentences)
        self.mock.start()

    async def asyncTearDown(self):
        self.s.reset()
        await asyncio.sleep(0)
        self.s.worker.shutdown()
        self.mock.stop()

    async def until(self, test):
        async with asyncio.timeout(2):
            while not test():
                await asyncio.sleep(0.001)

    def ack(self, n, epoch=None):
        self.s.handle(
            {"event": "played", "id": self.s.turn if epoch is None else epoch, "seq": n}
        )

    async def test_history_only_heard_clauses(self):
        self.s.key = "fake"
        self.s.answer("你说")
        await self.until(lambda: self.s.sequence >= 4)
        self.ack(3)
        old = self.s.turn
        self.s.cut()
        self.assertEqual(self.s.history[-1]["content"], "第一句。（被打断）")
        self.s.answer("继续")
        self.ack(5, old)
        self.assertEqual(self.s.played, 0)
        await self.until(lambda: self.s.sequence >= 4)
        self.ack(4)
        await self.until(lambda: self.s.sequence == 6)
        self.ack(6)
        await self.until(lambda: self.s.current is None)
        self.assertEqual(self.s.history[-1]["content"], "第一句。第二句。")

    async def test_paused_ack_then_stop(self):
        self.s.answer("复述")
        await self.until(lambda: self.s.sequence >= 2)
        epoch = self.s.turn
        self.s.gate.clear()
        await self.s.recognize(b"x")
        self.assertTrue(self.s.gate.is_set())
        self.assertEqual(self.s.turn, epoch)
        self.s.model.text = "停一下！"
        await self.s.recognize(b"x")
        self.assertIsNone(self.s.current)
        self.assertGreater(self.s.turn, epoch)
        before = len(self.events)
        await asyncio.sleep(0.03)
        self.assertFalse(any(e == "audio" for e, _ in self.events[before:]))

    async def test_no_spill_from_preview_or_key_change(self):
        self.s.handle({"event": "text", "text": "本地秘密"})
        await self.until(lambda: self.s.sequence >= 1)
        self.s.handle({"event": "key", "key": "temp"})
        self.assertEqual(self.s.history, [])
        self.s.handle({"event": "preview"})
        await self.until(lambda: self.s.sequence >= 1)
        self.s.handle({"event": "stop"})
        self.assertEqual(self.s.history, [])
        self.s.answer("云端")
        self.assertEqual(self.s.history, [{"role": "user", "content": "云端"}])
        self.s.handle({"event": "key", "key": ""})
        self.assertEqual(self.s.history, [])

    async def test_spoken_continuation(self):
        self.s.model.prob = 0.12
        self.s.model.text = "明天"
        with patch.object(
            self.s.vad, "feed", return_value=[("start", b""), ("end", b"first")]
        ):
            self.s.receive(b"a")
        await self.until(lambda: ("state", {"text": "等你说完"}) in self.events)
        self.s.model.prob = 0.95
        self.s.model.text = "明天的气温"
        with patch.object(
            self.s.vad, "feed", return_value=[("start", b""), ("end", b"second")]
        ):
            self.s.receive(b"b")
        self.assertEqual(self.s.carry, b"firstsecond")
        await self.until(lambda: self.s.current is not None)
        self.assertEqual(
            [m["text"] for e, m in self.events if e == "user"], ["明天的气温"]
        )

    async def test_cancel_pending_cloud_stream(self):
        closed = asyncio.Event()

        async def pending(key, messages):
            try:
                yield "开头"
                await asyncio.Event().wait()
            finally:
                closed.set()

        with patch("backend.server.stream_reply", pending):
            self.s.key = "temp"
            self.s.answer("云端")
            await self.until(lambda: any(e == "delta" for e, _ in self.events))
            self.s.cut()
            await asyncio.wait_for(closed.wait(), 1)
        self.assertFalse(any(e == "audio" for e, _ in self.events))

    def test_split(self):
        self.assertEqual(split_phrase("三点是3.0。下一句"), ("三点是3.0。", "下一句"))
        self.assertEqual(split_phrase("你好，"), ("", "你好，"))

    async def test_old_producer_cannot_write_after_reset(self):
        for why in ("stop", "reset", "key", "text"):
            self.s.handle({"event": "text", "text": "保密的试音"})
            await asyncio.sleep(0)
            self.events.clear()
            self.s.handle({"event": why, "key": "", "text": "新一轮", "revision": 7})
            await asyncio.sleep(0.02)
            self.assertFalse(
                any("保密的试音" in x.get("text", "") for e, x in self.events)
            )
            self.assertTrue(all(x.get("revision") == 7 for _, x in self.events))

    async def test_full_long_utterance(self):
        frames = [bytes([i]) * 468 * 1024 for i in range(1, 3)] + [bytes(65000)]
        events = [ev for block in frames for ev in [("start", b""), ("end", block)]]
        with patch.object(self.s.vad, "feed", return_value=events):
            self.s.receive(b"x")
        self.assertEqual(self.s.carry, b"".join(frames))

    async def test_recognition_error_keeps_controls_active(self):
        self.s.answer("继续")
        await self.until(lambda: self.s.speaking)
        with (
            patch.object(self.s.model, "recognize", side_effect=ValueError),
            patch("traceback.print_exc"),
        ):
            await self.s.recognize(b"x")
        self.assertEqual(
            [m["text"] for e, m in self.events if e == "state"][-1], "正在说话"
        )

    async def test_quick_cloud_submissions(self):
        calls = []

        async def record(key, messages):
            calls.append(messages)
            yield "回答。"

        with patch("backend.server.stream_reply", record):
            self.s.key = "dummy"
            self.s.handle({"event": "text", "text": "one"})
            await asyncio.sleep(0)
            self.s.handle({"event": "text", "text": "two"})
            await self.until(lambda: self.s.sequence >= 1)
            self.assertEqual(len(calls), 1)
