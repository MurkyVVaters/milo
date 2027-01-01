#!/usr/bin/env python3
"""Stream a synthetic x86Sim frame through the real host, without a phone or GPU."""

import asyncio
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile

import websockets

HOST = Path(__file__).resolve().parents[1] / "host/.build/debug/milo"
UDID = "00000000-0000-0000-0000-000000000001"


def make_phone(root):
    phone = root / "var/device-a64-test"
    phone.mkdir(parents=True)
    width, height = 128, 256
    stride = width * 4
    size = stride * height
    ring = root / "frame.ring"
    header = bytearray(4096)
    struct.pack_into("<4s7IQI", header, 0, b"SFBR", 1, 1, size, width, height, stride, 0, 1, 0)
    struct.pack_into("<QQIII", header, 64, 1, 0, width, height, stride)
    ring.write_bytes(header + bytes([32, 96, 128, 255]) * (width * height))
    (phone / "sim.env").write_text(
        f"SIMULATOR_UDID={UDID}\nSIMFB_RING={ring}\nSIMULATOR_MAINSCREEN_WIDTH={width}\n"
        f"SIMULATOR_MAINSCREEN_HEIGHT={height}\nSIMULATOR_MAINSCREEN_SCALE=1\n"
    )


async def stream(port, fmt):
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws/{UDID}?format={fmt}&scale=1", compression=None) as ws:
        description = False
        async for msg in ws:
            if isinstance(msg, str):
                continue
            if fmt == "mjpeg" and msg.startswith(b"\xff\xd8") and msg.endswith(b"\xff\xd9"):
                return
            if msg[0] == 1 and len(msg) > 5:
                description = True
            if msg[0] == 2 and len(msg) > 5:
                assert description, "keyframe arrived without codec configuration"
                return
        raise AssertionError(f"{fmt} stream ended before sending a frame")


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_phone(root)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        env = dict(os.environ, X86SIM_DATA=tmp, MILO_HOME=tmp, MILO_PORT=str(port), MILO_VAAPI="0")
        proc = subprocess.Popen([HOST, "serve"], env=env)
        try:
            for _ in range(100):
                assert proc.poll() is None, "host stopped"
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        break
                except OSError:
                    await asyncio.sleep(0.05)
            for fmt in ("mjpeg", "avcc", "hevc"):
                await asyncio.wait_for(stream(port, fmt), timeout=12)
                print(f"PASS Linux stream: {fmt}", flush=True)
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    asyncio.run(main())
