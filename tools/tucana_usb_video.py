#!/usr/bin/env python3
"""Receive framed JPEG video over a point-to-point USB Ethernet link.

Wire format (network byte order):
  magic[4]="TUCV", version:u8, flags:u8, frame_id:u32,
  chunk_index:u16, chunk_count:u16, frame_size:u32,
  chunk_offset:u32, frame_crc32:u32, payload...
Each UDP datagram carries one 1200-byte-or-smaller JPEG chunk.
This module is host-side only; it does not initialize Tucana USB hardware.
"""
from __future__ import annotations

import argparse
import io
import queue
import socket
import struct
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"TUCV"
VERSION = 1
HEADER = struct.Struct("!4sBBIHHIII")
HEADER_SIZE = HEADER.size
CHUNK_SIZE = 1200
MAX_FRAME_SIZE = 16 * 1024 * 1024
MAX_CHUNKS = (MAX_FRAME_SIZE + CHUNK_SIZE - 1) // CHUNK_SIZE
MAX_INFLIGHT = 4
FRAME_TTL = 2.0


@dataclass
class PendingFrame:
    frame_id: int
    frame_size: int
    chunk_count: int
    crc32: int
    created: float = field(default_factory=time.monotonic)
    chunks: dict[int, bytes] = field(default_factory=dict)
    received_bytes: int = 0


class FrameAssembler:
    """Bounded, out-of-order-safe UDP frame reassembler."""
    def __init__(self) -> None:
        self.pending: dict[int, PendingFrame] = {}
        self.dropped = 0
        self.completed = 0

    def add_datagram(self, packet: bytes) -> tuple[int, bytes] | None:
        if len(packet) < HEADER_SIZE:
            self.dropped += 1
            return None
        magic, version, flags, fid, index, count, size, offset, crc = HEADER.unpack_from(packet)
        payload = packet[HEADER_SIZE:]
        if (magic != MAGIC or version != VERSION or flags != 0 or not payload
                or size == 0 or size > MAX_FRAME_SIZE or count == 0
                or count > MAX_CHUNKS or index >= count
                or count != (size + CHUNK_SIZE - 1) // CHUNK_SIZE
                or offset != index * CHUNK_SIZE
                or len(payload) != min(CHUNK_SIZE, size - offset)):
            self.dropped += 1
            return None

        now = time.monotonic()
        for old_id, old in list(self.pending.items()):
            if now - old.created > FRAME_TTL:
                del self.pending[old_id]
                self.dropped += 1
        frame = self.pending.get(fid)
        if frame is None:
            if len(self.pending) >= MAX_INFLIGHT:
                oldest = min(self.pending, key=lambda k: self.pending[k].created)
                del self.pending[oldest]
                self.dropped += 1
            frame = PendingFrame(fid, size, count, crc)
            self.pending[fid] = frame
        elif (frame.frame_size, frame.chunk_count, frame.crc32) != (size, count, crc):
            del self.pending[fid]
            self.dropped += 1
            return None

        previous = frame.chunks.get(index)
        if previous is not None:
            if previous != payload:
                del self.pending[fid]
                self.dropped += 1
            return None
        frame.chunks[index] = payload
        frame.received_bytes += len(payload)
        if len(frame.chunks) != count:
            return None

        data = b"".join(frame.chunks[i] for i in range(count))
        del self.pending[fid]
        if len(data) != size or (zlib.crc32(data) & 0xffffffff) != crc:
            self.dropped += 1
            return None
        self.completed += 1
        return fid, data


def encode_frame(frame_id: int, jpeg: bytes) -> list[bytes]:
    if not jpeg or len(jpeg) > MAX_FRAME_SIZE:
        raise ValueError("JPEG frame must be between 1 byte and 16 MiB")
    count = (len(jpeg) + CHUNK_SIZE - 1) // CHUNK_SIZE
    crc = zlib.crc32(jpeg) & 0xffffffff
    packets = []
    for index in range(count):
        offset = index * CHUNK_SIZE
        payload = jpeg[offset:offset + CHUNK_SIZE]
        packets.append(HEADER.pack(MAGIC, VERSION, 0, frame_id & 0xffffffff,
                                   index, count, len(jpeg), offset, crc) + payload)
    return packets


def receive_loop(bind: tuple[str, int], frames: queue.Queue, stop: threading.Event,
                 stats: dict) -> None:
    assembler = FrameAssembler()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    sock.bind(bind)
    sock.settimeout(0.25)
    stats["bound"] = sock.getsockname()
    try:
        while not stop.is_set():
            try:
                packet, peer = sock.recvfrom(65535)
            except socket.timeout:
                continue
            result = assembler.add_datagram(packet)
            stats["dropped"] = assembler.dropped
            stats["completed"] = assembler.completed
            if result:
                fid, jpeg = result
                try:
                    frames.put_nowait((fid, jpeg, peer))
                except queue.Full:
                    try:
                        frames.get_nowait()
                    except queue.Empty:
                        pass
                    frames.put_nowait((fid, jpeg, peer))
    finally:
        sock.close()


def run_headless(bind: tuple[str, int], output: Path) -> None:
    frames: queue.Queue = queue.Queue(maxsize=2)
    stop = threading.Event()
    stats: dict = {}
    worker = threading.Thread(target=receive_loop, args=(bind, frames, stop, stats), daemon=True)
    worker.start()
    print(f"Listening on UDP {bind[0]}:{bind[1]}; saving newest frame to {output}", flush=True)
    try:
        while True:
            fid, jpeg, peer = frames.get()
            tmp = output.with_suffix(output.suffix + ".tmp")
            tmp.write_bytes(jpeg)
            tmp.replace(output)
            print(f"frame {fid} from {peer[0]}:{peer[1]} — {len(jpeg)} bytes", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        worker.join(timeout=1)


def run_gui(bind: tuple[str, int]) -> None:
    try:
        import tkinter as tk
        from PIL import Image, ImageTk
    except ImportError as exc:
        raise SystemExit(f"GUI requires Tkinter and Pillow: {exc}")

    frames: queue.Queue = queue.Queue(maxsize=2)
    stop = threading.Event()
    stats: dict = {}
    worker = threading.Thread(target=receive_loop, args=(bind, frames, stop, stats), daemon=True)
    worker.start()

    root = tk.Tk()
    root.title("Tucana — USB video")
    root.configure(bg="#101010")
    image_label = tk.Label(root, bg="#101010")
    image_label.pack(fill="both", expand=True)
    status = tk.StringVar(value=f"Listening on {bind[0]}:{bind[1]} …")
    tk.Label(root, textvariable=status, anchor="w", bg="#202020", fg="#eeeeee").pack(fill="x")
    root.geometry("900x700")
    root._photo = None

    def poll() -> None:
        latest = None
        while True:
            try:
                latest = frames.get_nowait()
            except queue.Empty:
                break
        if latest:
            fid, jpeg, peer = latest
            try:
                with Image.open(io.BytesIO(jpeg)) as im:
                    im.load()
                    im.thumbnail((1600, 1200))
                    photo = ImageTk.PhotoImage(im.copy())
                image_label.configure(image=photo)
                root._photo = photo
                status.set(f"Frame {fid}  |  {im.width}×{im.height}  |  {len(jpeg):,} bytes  |  {peer[0]}")
            except Exception as exc:
                status.set(f"Rejected image frame: {exc}")
        if not stop.is_set():
            root.after(15, poll)

    def close() -> None:
        stop.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    poll()
    try:
        root.mainloop()
    finally:
        stop.set()
        worker.join(timeout=1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bind", default="0.0.0.0", help="listen address (default: all interfaces)")
    ap.add_argument("--port", type=int, default=5150)
    ap.add_argument("--headless", action="store_true", help="save the newest JPEG instead of opening a window")
    ap.add_argument("--output", type=Path, default=Path("tucana-latest.jpg"))
    args = ap.parse_args()
    if not 1 <= args.port <= 65535:
        ap.error("port must be 1..65535")
    if args.headless:
        run_headless((args.bind, args.port), args.output)
    else:
        run_gui((args.bind, args.port))


if __name__ == "__main__":
    main()
