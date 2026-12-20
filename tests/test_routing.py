"""Check what a spoken question actually sends to speech synthesis."""

import asyncio
import unittest
from unittest.mock import patch

from backend.cloud import CloudError
from backend.server import Session


class CheckVoice:
    def __init__(self):
        self.spoken = []

    def recognize(self, pcm):
        return "二加三等于几？", 0.99

    def speak(self, phrase, speaker="vivian"):
        self.spoken.append(phrase)
        yield b"\0\0" * 512, 24000


class RouteTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.voice = CheckVoice()
        self.events = []
        self.session = Session(self.voice, self.emit)

    def emit(self, event, **msg):
        self.events.append((event, msg))
        if event == "audio":
            self.session.handle({"event": "played", "seq": msg["seq"], "id": msg["id"]})

    async def asyncTearDown(self):
        self.session.reset()
        self.session.worker.shutdown()

    async def ask(self):
        await self.session.recognize(b"test")
        await asyncio.wait_for(self.session.current, timeout=3)

    async def test_spoken_question_to_cloud_then_speech(self):
        async def reply(key, messages):
            self.assertEqual(key, "dummy")
            self.assertEqual(messages, [{"role": "user", "content": "二加三等于几？"}])
            yield "等于"
            yield "五。"

        with patch("backend.server.stream_reply", reply):
            self.session.handle({"event": "key", "key": "dummy"})
            await self.ask()
        self.assertEqual(self.voice.spoken, ["等于五。"])

    async def test_cloud_failure_does_not_echo(self):
        async def fail(key, messages):
            raise CloudError("连接失败")
            yield

        with patch("backend.server.stream_reply", fail):
            self.session.handle({"event": "key", "key": "dummy"})
            await self.ask()
        self.assertIn(("error", {"text": "连接失败"}), self.events)
        self.assertEqual(self.voice.spoken, [])

    async def test_terminal_mode_and_forgetting(self):
        with patch("backend.server.terminal_key", return_value="dummy"):
            self.session.handle({"event": "terminal_key"})
        self.assertIn(("mode", {"cloud": True, "terminal": True}), self.events)
        self.assertNotIn("dummy", str(self.events))
        self.session.handle({"event": "key", "key": ""})
        self.assertFalse(self.session.key)
        self.assertIn(("mode", {"cloud": False, "terminal": False}), self.events)

    async def test_missing_terminal_key_warns(self):
        with patch("backend.server.terminal_key", return_value=""):
            self.session.handle({"event": "terminal_key"})
        self.assertIn(("mode", {"cloud": False, "terminal": False}), self.events)
        self.assertEqual(self.events[-1][0], "error")

    async def test_speaker_selection_and_private_preview(self):
        from types import SimpleNamespace

        from backend.voice import Voice

        self.voice.tts = SimpleNamespace(supported_speakers=["vivian", "serena"])
        self.voice.preview = lambda speaker: Voice.preview(self.voice, speaker)
        self.session.handle({"event": "key", "key": "fake"})
        self.session.handle({"event": "speaker", "speaker": "serena"})
        self.assertEqual(self.session.speaker, "serena")
        self.session.handle({"event": "speaker", "speaker": "../../anything"})
        self.assertEqual(self.session.speaker, "serena")
        with patch("backend.server.stream_reply") as call:
            self.session.handle({"event": "preview"})
            await asyncio.wait_for(self.session.current, timeout=1)
            call.assert_not_called()
        self.assertTrue(any(e == "audio" for e, _ in self.events))
        self.assertFalse(any(e in ("user", "delta", "latency") for e, _ in self.events))
        self.assertEqual(self.session.history, [])
        self.session.handle({"event": "key", "key": ""})
        with patch.object(self.voice, "speak", wraps=self.voice.speak) as speak:
            await self.ask()
            self.assertEqual(speak.call_args.args[1], "serena")
