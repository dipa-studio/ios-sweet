#!/usr/bin/env python3
"""Verify a matisse wireless image against its actual CLT installed kernel.

No manifest or caller-selected kernel path is accepted. The installed kernel
is always BUILD_ROOT/fakeroot/System/Library/Kernels/kernel.development.sweet.
The complete embedded payload must equal a fresh mkpayload.build() using that
kernel and the supplied ADT and exact command-line file. This does not verify
which instructions produced the UFS build marker: inspect those independently.
This tool is host-only and performs no device access or writes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adt
import mkpayload


REPO = Path(__file__).resolve().parents[1]
CANONICAL = REPO / 'xnu/wireless'
KERNEL_RELATIVE = Path('fakeroot/System/Library/Kernels/kernel.development.sweet')
SOURCE_RELATIVE = Path('xnu/bsd/dev')
WIRELESS_FILES = (
    'mt6983_conninfra_bringup.c', 'mt6983_conninfra_bringup.h', 'sweet_conninfra_bringup.c',
    'mt6983_conninfra.c', 'mt6983_conninfra.h',
    'mt6983_conninfra_power.c', 'mt6983_conninfra_power.h',
    'mt6983_pmif_read.c', 'mt6983_pmif_read.h',
    'mt6983_pmif_probe.c', 'mt6983_pmif_probe.h', 'sweet_pmif_probe.c',
    'mt6983_pmif_survey.c', 'mt6983_pmif_survey.h', 'sweet_pmif_survey.c',
    'mtk_bt_firmware.c', 'mtk_bt_firmware.h',
    'mtk_bt_h4.c', 'mtk_bt_h4.h',
    'mtk_btif_pio.c', 'mtk_btif_pio.h',
    'mtk_wifi_firmware.c', 'mtk_wifi_firmware.h', 'sweet_wireless.c',
)
PAGE = 4096
MAX_IMAGE_BYTES = 128 * 1024 * 1024
MAX_RAW_BYTES = 128 * 1024 * 1024


class VerificationError(ValueError):
    def __init__(self, message, evidence=None):
        super().__init__(message)
        self.evidence = evidence or {}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def padded(size):
    return (size + PAGE - 1) // PAGE * PAGE


def checked_file(path, root=None):
    """Reject missing files and build-root paths redirected outside that root."""
    path = Path(path)
    if not path.is_file():
        raise VerificationError(f'required file is absent: {path}')
    if root is not None:
        try:
            path.resolve().relative_to(Path(root).resolve())
        except ValueError as error:
            raise VerificationError(f'build file escapes build root: {path}') from error
    return path


def verify_sources(build_root, canonical_dir=CANONICAL):
    canonical_dir = Path(canonical_dir)
    names = {p.name for p in canonical_dir.iterdir() if p.suffix in ('.c', '.h')}
    if names != set(WIRELESS_FILES):
        raise VerificationError('canonical wireless C/H inventory differs from the fixed twenty-four files')
    result = []
    for name in WIRELESS_FILES:
        canonical = checked_file(canonical_dir / name).read_bytes()
        built_path = checked_file(Path(build_root) / SOURCE_RELATIVE / name, build_root)
        built = built_path.read_bytes()
        if built != canonical:
            raise VerificationError(f'build source differs from canonical: {name}', {
                'source': name, 'canonical_sha256': sha256(canonical),
                'build_source_sha256': sha256(built),
            })
        result.append({'name': name, 'bytes': len(built), 'sha256': sha256(built)})
    return result


def verify_build_id(build_root, build_id):
    if not 0 <= build_id <= 0xffffffff:
        raise VerificationError('build ID must fit u32')
    path = checked_file(Path(build_root) / SOURCE_RELATIVE / 'sweet_ufs.c', build_root)
    source = path.read_text(encoding='utf-8')
    # Ignore commented-out definitions; reject duplicate or non-literal ones.
    source = re.sub(r'/\*.*?\*/|//[^\n]*', '', source, flags=re.S)
    definitions = re.findall(r'^\s*#\s*define\s+SWEET_BUILD_ID\b([^\n]*)', source, re.M)
    if len(definitions) != 1:
        raise VerificationError('UFS source must have one explicit SWEET_BUILD_ID definition')
    literal = re.fullmatch(r'\s*(0[xX][0-9a-fA-F]+|[0-9]+)[uU]?\s*', definitions[0])
    if literal is None or int(literal[1], 0) != build_id:
        raise VerificationError('UFS source SWEET_BUILD_ID does not match --build-id')
    return {'source': str(path), 'source_sha256': sha256(path.read_bytes()),
            'value': hex(build_id), 'source_definition_verified': True,
            'linked_instruction_verified': False,
            'required_independent_check': 'Inspect the linked UFS sweet_mark(99, build_id, line) instruction sequence.'}


def read_cmdline(path):
    data = checked_file(path).read_bytes()
    if data.endswith(b'\r\n'):
        data = data[:-2]
    elif data.endswith(b'\n'):
        data = data[:-1]
    if not data or any(byte < 32 or byte > 126 for byte in data):
        raise VerificationError('cmdline file must contain one printable ASCII line')
    text = data.decode('ascii')
    if text != text.strip() or len(data) >= mkpayload.BOOT_LINE_LENGTH:
        raise VerificationError('cmdline must be exact, non-padded and shorter than the payload field')
    return text


def extract_payload(image):
    """Parse one bounded v4 kernel gzip and its unique aligned SWEETAPP tail."""
    if len(image) < PAGE or len(image) > MAX_IMAGE_BYTES or image[:8] != b'ANDROID!':
        raise VerificationError('not a bounded Android boot image')
    kernel_size, ramdisk_size, os_version, header_size = struct.unpack_from('<4I', image, 8)
    version = struct.unpack_from('<I', image, 40)[0]
    if version != 4 or header_size != 1584 or not kernel_size:
        raise VerificationError('expected an Android v4 image with a nonempty kernel')
    signature_size = struct.unpack_from('<I', image, 1580)[0]
    kernel_end = PAGE + kernel_size
    ramdisk_offset = PAGE + padded(kernel_size)
    signature_offset = ramdisk_offset + padded(ramdisk_size)
    signature_end = signature_offset + signature_size
    if kernel_end > len(image) or signature_end > len(image) or padded(signature_end) != len(image):
        raise VerificationError('boot image component bounds or final size are inconsistent')
    compressed = image[PAGE:kernel_end]
    try:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(compressed, MAX_RAW_BYTES + 1)
        if (len(raw) > MAX_RAW_BYTES or not decoder.eof or
                decoder.unused_data or decoder.unconsumed_tail):
            raise VerificationError('kernel must be one complete bounded gzip member')
    except zlib.error as error:
        raise VerificationError(f'invalid kernel gzip: {error}') from error
    if (len(raw) < 64 or raw[56:60] != b'ARM\x64' or
            struct.unpack_from('<Q', raw, 16)[0] != len(raw)):
        raise VerificationError('arm64 shim Image magic/size is inconsistent')
    candidates = []
    for offset in range(PAGE, len(raw) - 15, PAGE):
        if raw[offset:offset + 8] != b'SWEETAPP':
            continue
        length = struct.unpack_from('<Q', raw, offset + 8)[0]
        start = offset + 16
        if (length >= mkpayload.SEG_TABLE and start + length == len(raw) and
                raw[start:start + 8] == b'SWEETXNU'):
            candidates.append((offset, start, length))
    if len(candidates) != 1:
        raise VerificationError('expected one aligned SWEETAPP payload ending exactly at Image end')
    marker, start, length = candidates[0]
    return raw[start:], {
        'header_version': version, 'os_version': os_version,
        'compressed_kernel_bytes': kernel_size, 'raw_image_bytes': len(raw),
        'raw_image_sha256': sha256(raw), 'marker_offset': hex(marker),
        'payload_offset': hex(start), 'payload_bytes': length,
        'ramdisk_bytes': ramdisk_size,
        'ramdisk_sha256': sha256(image[ramdisk_offset:ramdisk_offset + ramdisk_size]),
        'signature_bytes': signature_size,
        'signature_sha256': sha256(image[signature_offset:signature_end]),
    }


def payload_segments(payload, names):
    if len(payload) < mkpayload.SEG_TABLE or payload[:8] != b'SWEETXNU':
        raise VerificationError('bad payload header')
    version, count = struct.unpack_from('<II', payload, 8)
    if version != 1 or count != len(names) or not 1 <= count <= 64:
        raise VerificationError('payload segment count/version mismatch')
    table_end = mkpayload.SEG_TABLE + 32 * count
    adt_offset, adt_size = struct.unpack_from('<QQ', payload, 0x20)
    if table_end > adt_offset or adt_offset + adt_size > len(payload):
        raise VerificationError('payload table/ADT bounds are inconsistent')
    segments = []
    for index, name in enumerate(names):
        va, size, offset, length = struct.unpack_from('<4Q', payload, mkpayload.SEG_TABLE + 32 * index)
        if not size or length > size or offset < table_end or offset + length > adt_offset:
            raise VerificationError('payload segment bounds are inconsistent')
        segments.append({'index': index, 'name': name, 'vmaddr': hex(va), 'vmsize': hex(size),
                         'payload_offset': hex(offset), 'file_bytes': length,
                         'sha256': sha256(payload[offset:offset + length])})
    return segments


def verify(build_root, image_path, adt_path, cmdline_path, build_id, *, canonical_dir=CANONICAL):
    root = Path(build_root).resolve()
    if not root.is_dir():
        raise VerificationError('build root is not a directory')
    # Do not add a --kernel argument or fall back to any research/reference copy.
    kernel_path = checked_file(root / KERNEL_RELATIVE, root)
    kernel = kernel_path.read_bytes()
    kernel_record = {'path': str(kernel_path), 'bytes': len(kernel), 'sha256': sha256(kernel)}
    evidence = {'build_root': str(root), 'build_kernel': kernel_record}
    try:
        sources = verify_sources(root, canonical_dir)
        identity = verify_build_id(root, build_id)
        command = read_cmdline(cmdline_path)
        adt_path = checked_file(adt_path)
        adt_blob = adt_path.read_bytes()
        tree, end = adt.parse(adt_blob)
        compatible = (tree.prop('compatible') or b'').split(b'\0')
        if end != len(adt_blob) or b'xiaomi,matisse' not in compatible or b'mediatek,mt6983' not in compatible:
            raise VerificationError('ADT must be one exact matisse/MT6983 tree')
        image_path = checked_file(image_path)
        image = image_path.read_bytes()
        embedded, layout = extract_payload(image)
        evidence.update({'image': {'path': str(image_path), 'bytes': len(image), 'sha256': sha256(image)},
                         'payload': {'bytes': len(embedded), 'sha256': sha256(embedded)},
                         'layout': layout, 'build_id': identity})
        expected, info = mkpayload.build(str(kernel_path), str(adt_path), command)
        evidence['expected_payload'] = {'bytes': len(expected), 'sha256': sha256(expected)}
        if info['cputype'] != '0x100000c' or info['cpusub'] != 0 or info['ramdisk'] is not None:
            raise VerificationError('expected a plain arm64 kernel payload without an appended ramdisk')
        if info['cmdline'] != command:
            raise VerificationError('cmdline file is not the exact effective payload command line')
        if embedded != expected:
            first = next((i for i, (a, b) in enumerate(zip(embedded, expected)) if a != b),
                         min(len(embedded), len(expected)))
            raise VerificationError(f'embedded payload differs from actual installed build kernel/ADT/cmdline at offset 0x{first:x}')
        # Re-read dependencies so concurrent rebuilds/edits cannot silently
        # label a comparison with hashes from a different version of its inputs.
        if kernel_path.read_bytes() != kernel or adt_path.read_bytes() != adt_blob or read_cmdline(cmdline_path) != command:
            raise VerificationError('verification input changed while being read')
        if verify_sources(root, canonical_dir) != sources or verify_build_id(root, build_id) != identity:
            raise VerificationError('build sources changed while being verified')
        evidence.update({'verified': True,
                         'scope': 'All eighteen source copies and complete embedded payload match actual installed kernel, ADT and cmdline.',
                         'canonical_sources': sources,
                         'adt': {'path': str(adt_path), 'bytes': len(adt_blob), 'sha256': sha256(adt_blob)},
                         'cmdline': command,
                         'segments': payload_segments(embedded, [entry[0] for entry in info['segs']]),
                         'limitations': ['Linked UFS build-ID instructions require independent disassembly.',
                                         'This does not establish hardware boot, PMIF access or radio readiness.']})
        return evidence
    except VerificationError as error:
        error.evidence = {**evidence, **error.evidence}
        raise
    except (AssertionError, IndexError, KeyError, OverflowError, RecursionError,
            StopIteration, struct.error, UnicodeError, ValueError) as error:
        raise VerificationError(f'invalid build/payload input: {error}', evidence) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-root', type=Path, required=True)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--adt', type=Path, required=True)
    parser.add_argument('--cmdline-file', type=Path, required=True)
    parser.add_argument('--build-id', type=lambda value: int(value, 0), required=True)
    args = parser.parse_args(argv)
    try:
        result = verify(args.build_root, args.image, args.adt, args.cmdline_file, args.build_id)
    except (VerificationError, OSError) as error:
        result = {**getattr(error, 'evidence', {}), 'verified': False, 'error': str(error)}
        print(json.dumps(result, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
