import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from backend.cloud import CloudError, stream_reply


class Chunks(httpx.AsyncByteStream):
    def __init__(self, parts, block=False):
        self.parts = parts
        self.block = block
        self.waiting = asyncio.Event()
        self.closed = False

    async def __aiter__(self):
        for part in self.parts:
            yield part
        if self.block:
            self.waiting.set()
            await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


class CloudTests(unittest.IsolatedAsyncioTestCase):
    key = "dummy-secret"

    def setUp(self):
        self.messages = [{"role": "user", "content": "私密原文"}]

    def mock_client(self, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return patch("backend.cloud.httpx.AsyncClient", return_value=client)

    async def collect(self):
        return [s async for s in stream_reply(self.key, self.messages)]

    async def test_post_and_incremental_content(self):
        raw = (
            ': keep-alive\r\n\r\ndata: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            'data: {"choices":[{"delta":{"reasoning_content":"不要朗读"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"你好"}}]}\n\n'
            'data:{"choices":[{"delta":{"content":"！"}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{}}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        chunks = Chunks([raw[i : i + 2] for i in range(0, len(raw), 2)], block=True)

        def handle(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(
                str(request.url), "https://api.deepseek.com/chat/completions"
            )
            self.assertEqual(request.headers["Authorization"], f"Bearer {self.key}")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "deepseek-flash")
            self.assertEqual(body["thinking"], {"type": "disabled"})
            self.assertIs(body["stream"], True)
            self.assertEqual(body["messages"][0]["role"], "system")
            self.assertEqual(body["messages"][1:], self.messages)
            return httpx.Response(200, stream=chunks)

        with self.mock_client(handle):
            self.assertEqual(await asyncio.wait_for(self.collect(), 2), ["你好", "！"])
        self.assertTrue(chunks.closed)

    async def test_cancel_closes_response_while_waiting(self):
        chunks = Chunks(
            [b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n'], block=True
        )
        with self.mock_client(lambda _: httpx.Response(200, stream=chunks)):
            reply = stream_reply(self.key, self.messages)
            self.assertEqual(await asyncio.wait_for(anext(reply), 2), "Hi")
            task = asyncio.create_task(anext(reply))
            await asyncio.wait_for(chunks.waiting.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(chunks.closed)

    async def test_safe_errors(self):
        sensitive = f"{self.key} 私密原文"

        def timeout(_):
            raise httpx.ReadTimeout(sensitive)

        for handler in (
            timeout,
            lambda _: httpx.Response(401, text=sensitive),
            lambda _: httpx.Response(200, text=f"data: {sensitive}\n\n"),
            lambda _: httpx.Response(
                200, text='data: {"error":"' + sensitive + '"}\n\n'
            ),
            lambda _: httpx.Response(200, text='data: {"choices":[{"delta":{}}]}\n\n'),
        ):
            with self.subTest(handler=handler), self.mock_client(handler):
                with self.assertRaises(CloudError) as error:
                    await self.collect()
                self.assertNotIn(self.key, str(error.exception))
                self.assertNotIn("私密原文", str(error.exception))
