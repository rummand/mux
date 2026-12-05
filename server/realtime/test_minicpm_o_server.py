"""The MiniCPM-o wrapper against a fake Comni worker: the prepare message (prompt modes, reference voice), the counts of
LISTEN and SPEAK it sends mux, and its audio. No model, no llama.cpp-omni.

    python server/realtime/test_minicpm_o_server.py      (needs numpy and websockets)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import socket
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minicpm_o_server as mo  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def args(**kw):
    d = dict(host="127.0.0.1", port=0, demo="/nonexistent-demo", worker_port=0, need_gb=14.0, load_timeout=5, idle_exit=900,
             prompt_mode="prefix+instructions", prefix=mo.DEFAULT_PREFIX, ref_audio="none", bloom_voice="/nonexistent.wav", external_worker=True)
    d.update(kw)
    return argparse.Namespace(**d)


class Prepare(unittest.TestCase):
    def test_prompt_modes(self):
        start = {"instructions": "You are Bloom."}
        m, c = mo.prepare_message(start, args())
        self.assertEqual(m["system_prompt"], "Streaming Omni Conversation.\nYou are Bloom.")
        self.assertEqual(c["prompt"], "prefix+instructions")
        m, _ = mo.prepare_message({**start, "options": {"prompt": "prefix"}}, args())
        self.assertEqual(m["system_prompt"], "Streaming Omni Conversation.")
        m, _ = mo.prepare_message({**start, "options": {"prompt": "instructions"}}, args())
        self.assertEqual(m["system_prompt"], "You are Bloom.")  # what ran on 27 November
        self.assertEqual(m["config"], {})
        self.assertNotIn("ref_audio_path", m)  # "none": the worker picks its own clip
        with self.assertRaises(ValueError):
            mo.prepare_message({**start, "options": {"prompt": "shout"}}, args())

    def test_reference_voice(self):
        with tempfile.TemporaryDirectory() as d:
            clip = os.path.join(d, "bloom.wav")
            with open(clip, "wb") as f:
                f.write(b"RIFF")
            m, c = mo.prepare_message({}, args(ref_audio="bloom", bloom_voice=clip))
            self.assertEqual(m["ref_audio_path"], clip)
            self.assertEqual(c["ref_audio"], "bloom")
            os.makedirs(os.path.join(d, "assets", "ref_audio"))
            demo_clip = os.path.join(d, "assets", "ref_audio", "ref_en_dlc_1.wav")
            with open(demo_clip, "wb") as f:
                f.write(b"RIFF")
            m, _ = mo.prepare_message({"options": {"ref_audio": "demo"}}, args(demo=d))
            self.assertEqual(m["ref_audio_path"], demo_clip)
            m, _ = mo.prepare_message({"options": {"ref_audio": clip, "config": {"length_penalty": 1.3}}}, args())
            self.assertEqual((m["ref_audio_path"], m["config"]), (clip, {"length_penalty": 1.3}))
        # The default clip missing is not fatal (left to the worker); one asked for by name is
        m, c = mo.prepare_message({}, args(ref_audio="bloom"))
        self.assertNotIn("ref_audio_path", m)
        self.assertEqual(c["ref_audio"], "none")
        with self.assertRaises(FileNotFoundError):
            mo.prepare_message({"options": {"ref_audio": "/no/such.wav"}}, args())


class FakeWorker:
    """The Comni worker's /health and /ws/duplex: LISTEN for every chunk, or SPEAK with audio when `speak` is set."""

    def __init__(self, speak: bool):
        self.speak = speak
        self.prepared: dict | None = None
        self.chunks = 0

    async def serve(self, port: int):
        from websockets.asyncio.server import serve

        def http(conn, req):
            if req.path == "/health":
                return conn.respond(200, "ok\n")
            return None

        async def handler(ws):
            async for raw in ws:
                m = json.loads(raw)
                if m["type"] == "prepare":
                    self.prepared = m
                    await ws.send(json.dumps({"type": "prepared", "prompt_length": 10}))
                elif m["type"] == "audio_chunk":
                    self.chunks += 1
                    if self.speak and self.chunks == 2:
                        audio = base64.b64encode((np.ones(2400, np.float32) * 0.2).tobytes()).decode()
                        await ws.send(json.dumps({"type": "result", "is_listen": False, "text": "Hello.", "audio_data": audio}))
                    else:
                        await ws.send(json.dumps({"type": "result", "is_listen": True, "text": "", "audio_data": None}))
                elif m["type"] == "stop":
                    return

        return await serve(handler, "127.0.0.1", port, process_request=http)


async def run_session(speak: bool, options: dict | None = None):
    from websockets.asyncio.client import connect

    wport, port = free_port(), free_port()
    fake = FakeWorker(speak)
    wsrv = await fake.serve(wport)
    task = asyncio.create_task(mo.main_async(args(worker_port=wport, port=port)))
    import urllib.request
    for _ in range(100):  # until the wrapper answers its health check
        try:
            await asyncio.to_thread(urllib.request.urlopen, f"http://127.0.0.1:{port}/health", None, 0.2)
            break
        except OSError:
            await asyncio.sleep(0.05)
    out = {"ready": None, "stats": [], "text": [], "audio": 0}
    async with connect(f"ws://127.0.0.1:{port}/duplex") as ws:
        await ws.send(json.dumps({"type": "start", "instructions": "You are Bloom.", "input_sample_rate": 16000, **({"options": options} if options else {})}))
        out["ready"] = json.loads(await ws.recv())
        await ws.send((np.zeros(16000 * 3, "<i2")).tobytes())  # 3 s: three 1 s chunks
        try:
            while True:
                msg = await asyncio.wait_for(ws.recv(), 1.0)
                if isinstance(msg, bytes):
                    out["audio"] += len(msg)
                    continue
                m = json.loads(msg)
                if m["type"] == "stats":
                    out["stats"].append(m)
                elif m["type"] == "text":
                    out["text"].append(m["text"])
                if len(out["stats"]) >= 3:
                    break
        except asyncio.TimeoutError:
            pass
        await ws.send(json.dumps({"type": "end"}))
    task.cancel()
    wsrv.close()
    return fake, out


class Bridge(unittest.TestCase):
    def test_silent_model_counts_listen(self):
        fake, out = asyncio.run(run_session(False, {"prompt": "prefix"}))
        self.assertEqual(out["ready"]["type"], "ready")
        self.assertEqual(out["ready"]["options"]["prompt"], "prefix")
        self.assertEqual(fake.prepared["system_prompt"], "Streaming Omni Conversation.")
        self.assertEqual(out["stats"][-1], {"type": "stats", "listen": 3, "speak": 0, "speak_audio": 0, "audio_chunks": 0})
        self.assertEqual(out["audio"], 0)

    def test_speaking_model_counts_speak_with_audio(self):
        fake, out = asyncio.run(run_session(True))
        self.assertEqual(fake.prepared["system_prompt"], "Streaming Omni Conversation.\nYou are Bloom.")
        self.assertEqual(out["stats"][-1]["speak"], 1)
        self.assertEqual(out["stats"][-1]["speak_audio"], 1)
        self.assertEqual(out["text"], ["Hello."])
        self.assertEqual(out["audio"], 2400 * 2)  # float32 → pcm16


if __name__ == "__main__":
    unittest.main()
