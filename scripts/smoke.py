"""Offline end-to-end test with generated Mandarin input and silent playback ACKs."""

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def fixture(text):
    with tempfile.TemporaryDirectory() as td:
        aiff = f"{td}/speech.aiff"
        subprocess.run(["/usr/bin/say", "-v", "Tingting", "-o", aiff, text], check=True)
        return subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-i",
                aiff,
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ]
        )


async def smoke():
    sample = fixture("请帮我看一下明天北京的天气。")
    ack = fixture("嗯嗯。")
    stop = fixture("停一下。")
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("HOME", "PATH", "TMPDIR", "USER", "LANG")
    }
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
        PYTHONUTF8="1",
    )
    worker = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        "-m",
        "backend.server",
        cwd=ROOT,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=1024 * 1024,
    )
    start = time.monotonic()

    async def post(event, **data):
        worker.stdin.write((json.dumps(dict(event=event, **data)) + "\n").encode())
        await worker.stdin.drain()

    async def listen_until(target):
        while True:
            line = await asyncio.wait_for(worker.stdout.readline(), timeout=90)
            if not line:
                raise RuntimeError("worker quit unexpectedly")
            msg = json.loads(line)
            event = msg["event"]
            if event not in ("audio", "clear", "draft", "resume"):
                print(round(time.monotonic() - start, 3), msg, flush=True)
            if event in ("error", "fatal"):
                raise RuntimeError(msg["text"])
            if event == target:
                return msg

    async def feed(pcm):
        pcm += bytes(24000)
        for i in range(0, len(pcm), 1024):
            await post("pcm", pcm=base64.b64encode(pcm[i : i + 1024]).decode())
            await asyncio.sleep(0.032)

    try:
        await listen_until("ready")
        await post("listen", enabled=True, revision=1)
        await feed(sample)
        user = await listen_until("user")
        assert "北京" in user["text"] and "天气" in user["text"]
        first = await listen_until("audio")
        assert first["rate"] == 24000 and len(base64.b64decode(first["pcm"])) > 100
        await feed(ack)
        await listen_until("pause")
        await listen_until("resume")
        await feed(stop)
        await listen_until("pause")
        assert (await listen_until("interrupted"))["id"] == first["id"]
        assert (await listen_until("state"))["text"] == "正在听"
        await post("text", text="再见。", revision=2)
        count = 0
        while True:
            line = json.loads(
                await asyncio.wait_for(worker.stdout.readline(), timeout=15)
            )
            if line.get("revision") != 2:
                continue
            if line["event"] == "audio":
                assert line["id"] > first["id"]
                count += 1
                await post("played", id=line["id"], seq=line["seq"])
            if line["event"] == "error":
                raise RuntimeError(line)
            if count and line["event"] == "state" and line["text"] == "正在听":
                break
        print("PASS", count, "post-interruption packets acknowledged", flush=True)
    finally:
        worker.stdin.close()
        try:
            await asyncio.wait_for(worker.wait(), timeout=5)
        except TimeoutError:
            worker.kill()
            await worker.wait()


if __name__ == "__main__":
    asyncio.run(smoke())
