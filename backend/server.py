"""Newline-delimited JSON over app-owned pipes. No listening socket or audio files."""

import asyncio
import base64
import concurrent.futures
import contextlib
import json
import re
import sys
import time
import traceback

from .cloud import CloudError, stream_reply
from .credentials import terminal_key
from .turns import Segmenter, is_ack, is_stop
from .voice import Voice


def split_phrase(buffer, final=False):
    # First complete breath group. Don't split a decimal or a short modifier.
    for i, c in enumerate(buffer):
        if c in "。？！!?；;\n" or (i >= 9 and c in "，,：:、") or i >= 51:
            return buffer[: i + 1], buffer[i + 1 :]
    return (buffer, "") if final else ("", buffer)


def send(event, **data):
    print(
        json.dumps(dict(event=event, **data), ensure_ascii=False),
        file=sys.__stdout__,
        flush=True,
    )


class Session:
    def __init__(self, model, emit=send):
        self.model, self.output = model, emit
        self.revision = 0
        self.producer = None
        self.partial = None
        self.next_draft = 0
        self.worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.vad = Segmenter()
        self.key = ""
        self.speaker = "vivian"
        self.history = []
        self.listening = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.turn = 0
        self.current = self.recognition = None
        self.carry = b""
        self.sequence = self.played = 0
        self.checkpoints = []
        self.progress = asyncio.Event()
        self.confirmed = ""
        self.remote = False
        self.speaking = False

    def emit(self, event, **fields):
        if self.revision:
            fields["revision"] = self.revision
        self.output(event, **fields)

    async def infer(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.worker, fn, *args)

    def state(self, text):
        self.emit("state", text=text)

    def idle(self):
        self.state("正在听" if self.listening else "准备就绪")

    def release(self):
        self.gate.set()
        self.emit("resume")
        if self.current:
            self.state("正在说话" if self.speaking else "正在思考")
        else:
            self.idle()

    def commit(self, interrupted):
        if self.remote and self.confirmed:
            self.history.append(
                {
                    "role": "assistant",
                    "content": self.confirmed + ("（被打断）" if interrupted else ""),
                }
            )
        self.confirmed = ""
        self.remote = False

    def cut(self):
        if self.producer:
            self.producer.cancel()
            self.producer = None
        if self.current:
            self.current.cancel()
            self.emit("interrupted", id=self.turn, heard=self.confirmed)
            self.current = None
        self.commit(True)
        self.turn += 1
        self.speaking = False
        self.emit("clear", id=self.turn)
        self.gate.set()

    def clear_draft(self):
        if self.partial:
            self.partial.cancel()
            self.partial = None
        self.emit("draft", text="")

    async def transcribe_draft(self, pcm):
        try:
            text = await self.infer(self.model.transcribe, pcm)
            self.emit("draft", text=text)
        except Exception:  # noqa: BLE001 - MLX plugins expose backend-specific errors
            # An interim caption failure must not drop the final utterance.
            self.emit("draft", text="")

    def reset(self):
        self.clear_draft()
        if self.recognition:
            self.recognition.cancel()
            self.recognition = None
        self.vad.reset()
        self.carry = b""
        self.cut()
        self.idle()

    def answer(self, text, preview=False):
        self.cut()
        self.sequence = self.played = 0
        self.checkpoints = []
        self.remote = bool(self.key) and not preview
        if not preview:
            self.emit("user", text=text, id=self.turn)
            if self.remote:
                self.history.append({"role": "user", "content": text})
                self.history = self.history[-16:]
        self.current = asyncio.create_task(self.reply(text, preview, self.speaker))

    async def phrases(self, text, preview, queue, epoch):
        if epoch != self.turn:
            return
        buffer = ""
        if not self.remote:
            if preview:
                await queue.put("试听")
                await queue.put(None)
                return
            answer = "我听到你说，" + text
            self.emit("delta", text=answer, id=epoch)
            buffer = answer
        else:
            async with contextlib.aclosing(
                stream_reply(self.key, self.history.copy())
            ) as stream:
                async for word in stream:
                    if epoch != self.turn:
                        return
                    self.emit("delta", text=word, id=epoch)
                    buffer += word
                    while True:
                        phrase, buffer = split_phrase(buffer)
                        if not phrase:
                            break
                        if phrase.strip():
                            await queue.put(phrase)
        while buffer:
            phrase, buffer = split_phrase(buffer, True)
            if phrase.strip():
                await queue.put(phrase)
        await queue.put(None)

    async def wait_for_audio(self, target):
        while self.played < target:
            self.progress.clear()
            await self.progress.wait()

    async def reply(self, text, preview, speaker):
        epoch = self.turn
        began = time.monotonic()
        self.state("正在思考" if self.remote else "正在合成")
        pending = asyncio.Queue()

        async def producer():
            try:
                await self.phrases(text, preview, pending, epoch)
            except Exception as error:  # noqa: BLE001 - isolate inference and network tasks
                await pending.put(error)

        source = self.producer = asyncio.create_task(producer())
        try:
            checkpoints = []
            while True:
                phrase = await pending.get()
                if isinstance(phrase, Exception):
                    raise phrase
                if phrase is None:
                    break
                readable = re.sub(r"[*`#_]", "", phrase).strip()
                if not readable:
                    continue
                gen = (
                    self.model.preview(speaker)
                    if preview
                    else self.model.speak(readable, speaker)
                )
                previous = self.sequence
                while True:
                    await self.gate.wait()
                    await self.wait_for_audio(self.sequence - 4)
                    chunk = await self.infer(next, gen, None)
                    if chunk is None:
                        break
                    await self.gate.wait()
                    pcm, rate = chunk
                    if not self.speaking:
                        self.speaking = True
                        if not preview:
                            self.emit(
                                "latency", ms=int((time.monotonic() - began) * 1000)
                            )
                        self.state("正在试听" if preview else "正在说话")
                    self.sequence += 1
                    self.emit(
                        "audio",
                        id=epoch,
                        seq=self.sequence,
                        rate=rate,
                        pcm=base64.b64encode(pcm).decode(),
                    )
                if self.sequence > previous:
                    checkpoints.append((self.sequence, phrase))
                    self.checkpoints = checkpoints
                    self.update_heard()
            if not self.sequence:
                raise CloudError("没有可播放的回复，请再试一次。")
            await self.wait_for_audio(self.sequence)
            self.commit(False)
        except Exception as error:  # noqa: BLE001 - isolate inference and network tasks
            if not isinstance(error, CloudError):
                traceback.print_exc(file=sys.stderr)
            self.emit(
                "error",
                text=str(error)
                if isinstance(error, CloudError)
                else "语音生成失败，请重新尝试。",
            )
            self.commit(True)
            self.emit("clear", id=epoch)
        finally:
            source.cancel()
            if self.turn == epoch:
                self.producer = None
                self.current = None
                self.speaking = False
                if self.gate.is_set():
                    self.idle()

    def update_heard(self):
        while self.checkpoints and self.checkpoints[0][0] <= self.played:
            self.confirmed += self.checkpoints.pop(0)[1]

    def receive(self, data):
        if not self.listening:
            return
        for event, pcm in self.vad.feed(data):
            if event == "start":
                self.clear_draft()
                self.next_draft = 48000
                if self.recognition:
                    self.recognition.cancel()
                    self.recognition = None
                self.gate.clear()
                self.emit("pause")
                self.state("听你说")
            elif event == "end":
                if self.partial:
                    self.partial.cancel()
                    self.partial = None
                self.carry += pcm
                if len(self.carry) > 90 * 32000:
                    self.reset()
                    self.emit("error", text="这段话超过 90 秒，请分几次说。")
                    continue
                self.recognition = asyncio.create_task(
                    self.recognize(self.carry, len(pcm) >= 468 * 1024)
                )

        # Re-decode a growing utterance for provisional captions only. Never
        # commit speculative text to the cloud or queue multiple draft jobs.
        if (
            self.vad.voiced_bytes >= self.next_draft > 0
            and (not self.partial or self.partial.done())
            and not self.carry
        ):
            self.next_draft = self.vad.voiced_bytes + 64000
            self.partial = asyncio.create_task(
                self.transcribe_draft(self.vad.snapshot())
            )

    async def recognize(self, pcm, forced=False):
        # A segmenter's size limit is not itself evidence of a conversational pause.
        if forced:
            await asyncio.sleep(0.32)
        started = time.monotonic()
        self.state("正在识别")
        try:
            text, prob = await self.infer(self.model.recognize, pcm)
            self.clear_draft()
            self.emit(
                "decision", ms=int((time.monotonic() - started) * 1000), score=prob
            )
            if not text or (self.current and is_ack(text)):
                self.release()
            elif is_stop(text, replying=self.current is not None):
                self.cut()
                self.idle()
            else:
                if prob < 0.48 and len(pcm) < 14 * 32000:
                    self.state("等你说完")
                    await asyncio.sleep(max(0, 0.8 - (time.monotonic() - started)))
                self.answer(text)
            self.carry = b""
        except Exception:  # noqa: BLE001 - MLX plugins expose backend-specific errors
            traceback.print_exc(file=sys.stderr)
            self.carry = b""
            self.release()
            self.clear_draft()
            self.emit("error", text="识别失败，请再说一遍。")

    def handle(self, msg):
        event = msg["event"]
        if event == "speaker":
            if msg.get("speaker") in self.model.tts.supported_speakers:
                self.speaker = msg["speaker"]
            else:
                self.emit("error", text="当前模型不支持这个音色。")
            return
        if event not in ("pcm", "played"):
            self.revision = msg.get("revision", self.revision)
        if event == "pcm":
            self.receive(base64.b64decode(msg["pcm"]))
        elif event == "played" and msg["id"] == self.turn:
            self.played = max(self.played, msg["seq"])
            self.update_heard()
            self.progress.set()
        elif event == "listen":
            self.listening = msg["enabled"]
            self.reset()
        elif event == "terminal_key":
            self.reset()
            value = terminal_key()
            if value:
                self.history.clear()
                self.key = value
            self.emit("mode", cloud=bool(self.key), terminal=bool(value))
            if not value:
                self.emit(
                    "error",
                    text="未能读取终端的 DEEPSEEK_API_KEY，请在设置中手动填写。",
                )
        elif event in ("reset", "key", "stop"):
            self.reset()
            if event != "stop":
                self.history.clear()
            if event == "key":
                self.key = msg["key"].strip()
                self.emit("mode", cloud=bool(self.key), terminal=False)
        elif event in ("preview", "text"):
            self.reset()
            self.answer(msg.get("text", "")[:500], preview=event == "preview")


async def main():
    session = Session(Voice())
    session.state("正在加载本地模型")
    try:
        await session.infer(session.model.load)
        session.state("正在预热语音引擎")
        await session.infer(session.model.warmup)
    except Exception:  # noqa: BLE001 - MLX plugins expose backend-specific errors
        traceback.print_exc(file=sys.stderr)
        send("fatal", text="本地模型加载失败，请检查模型文件和运行环境。")
        return
    send("ready", vad=session.vad.backend)
    session.idle()
    reader = asyncio.StreamReader(limit=1024 * 1024)
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin
    )
    while line := await reader.readline():
        try:
            session.handle(json.loads(line))
        except (KeyError, ValueError, TypeError):
            send("error", text="收到无效的音频消息。")
    session.reset()
    session.worker.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    sys.stdout = sys.stderr
    asyncio.run(main())
