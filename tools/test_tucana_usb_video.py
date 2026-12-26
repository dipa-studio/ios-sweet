#!/usr/bin/env python3
"""Regression tests for the Tucana USB video datagram protocol."""
import io
import queue
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tucana_usb_video import FrameAssembler, encode_frame, receive_loop, CHUNK_SIZE


class VideoProtocolTests(unittest.TestCase):
    def test_out_of_order_reassembly(self):
        original = bytes((i * 17) & 0xff for i in range(CHUNK_SIZE * 2 + 317))
        packets = encode_frame(0x12345678, original)
        assembler = FrameAssembler()
        result = None
        for packet in (packets[2], packets[0], packets[1]):
            got = assembler.add_datagram(packet)
            if got:
                result = got
        self.assertEqual(result, (0x12345678, original))
        self.assertEqual(assembler.completed, 1)
        self.assertEqual(assembler.dropped, 0)

    def test_duplicate_chunk_is_ignored(self):
        original = b"jpeg-data-" * 400
        packets = encode_frame(7, original)
        assembler = FrameAssembler()
        self.assertIsNone(assembler.add_datagram(packets[0]))
        self.assertIsNone(assembler.add_datagram(packets[0]))
        result = None
        for packet in packets[1:]:
            result = assembler.add_datagram(packet) or result
        self.assertEqual(result, (7, original))

    def test_bad_crc_is_rejected(self):
        original = b"x" * 2500
        packets = encode_frame(8, original)
        bad = bytearray(packets[-1])
        bad[-1] ^= 0x80
        assembler = FrameAssembler()
        result = None
        for packet in packets[:-1] + [bytes(bad)]:
            result = assembler.add_datagram(packet) or result
        self.assertIsNone(result)
        self.assertEqual(assembler.dropped, 1)

    def test_malformed_header_is_rejected(self):
        assembler = FrameAssembler()
        self.assertIsNone(assembler.add_datagram(b"not-a-video-frame"))
        self.assertEqual(assembler.dropped, 1)

    def test_valid_jpeg_survives_transport(self):
        from PIL import Image
        source = Image.new("RGB", (96, 64), (30, 120, 210))
        buf = io.BytesIO()
        source.save(buf, format="JPEG", quality=85)
        jpeg = buf.getvalue()
        assembler = FrameAssembler()
        result = None
        for packet in reversed(encode_frame(10, jpeg)):
            result = assembler.add_datagram(packet) or result
        self.assertIsNotNone(result)
        decoded = Image.open(io.BytesIO(result[1]))
        self.assertEqual(decoded.size, (96, 64))
        self.assertEqual(decoded.format, "JPEG")

    def test_local_udp_transport(self):
        payload = b"local-loopback-frame" * 500
        stop = threading.Event()
        stats = {}
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        q = queue.Queue(maxsize=2)
        worker = threading.Thread(target=receive_loop,
            args=(("127.0.0.1", port), q, stop, stats), daemon=True)
        worker.start()
        deadline = time.time() + 2
        while "bound" not in stats and time.time() < deadline:
            time.sleep(0.01)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for packet in reversed(encode_frame(99, payload)):
                sender.sendto(packet, ("127.0.0.1", port))
            item = q.get(timeout=2)
        finally:
            stop.set()
            worker.join(timeout=1)
            sender.close()
        self.assertEqual(item[0], 99)
        self.assertEqual(item[1], payload)


if __name__ == "__main__":
    unittest.main(verbosity=2)
