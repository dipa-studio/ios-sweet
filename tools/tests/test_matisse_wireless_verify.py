"""Host-only packaging guard tests built from synthetic Mach-O/ADT images."""
import contextlib
import gzip
import importlib.util
import io
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
import warnings

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import adt
import embed_payload
import mkbootimg
import mkpayload

SPEC = importlib.util.spec_from_file_location('wireless_verify', TOOLS / 'matisse-wireless-verify.py')
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def node(name, properties=(), children=()):
    result = adt.Node()
    result.props = [('name', 0, name.encode() + b'\0')]
    result.props.extend((key, 0, value) for key, value in properties)
    result.children = list(children)
    return result


def kernel(marker=0x31):
    """Two valid loadable segments plus LC_UNIXTHREAD; no Apple artifacts."""
    base = 0xfffffe0007000000
    commands = bytearray()
    for name, address, file_offset in [('__TEXT', base, 0), ('__DATA', base + 0x4000, 0x4000)]:
        commands += struct.pack('<II16s4Q4I', 0x19, 72, name.encode(), address, 0x4000,
                                file_offset, 0x4000, 7, 5, 0, 0)
    thread = bytearray(288)
    struct.pack_into('<4I', thread, 0, 5, 288, 6, 68)
    struct.pack_into('<Q', thread, 16 + 32 * 8, base + 0x400)
    commands += thread
    result = bytearray([marker] * 0x8000)
    struct.pack_into('<8I', result, 0, 0xfeedfacf, 0x100000c, 0, 2, 3, len(commands), 0, 0)
    result[32:32 + len(commands)] = commands
    return bytes(result)


class PackagingGuardTests(unittest.TestCase):
    def setUp(self):
        self.warning_filter = warnings.catch_warnings()
        self.warning_filter.__enter__()
        self.addCleanup(self.warning_filter.__exit__, None, None, None)
        # Existing packers use open(...).read()/write(); keep their known file
        # ResourceWarnings out of this guard's validation results.
        warnings.filterwarnings('ignore', category=ResourceWarning, module='mkpayload|mkbootimg')
        self.temp = tempfile.TemporaryDirectory(prefix='wireless-verify-')
        self.directory = Path(self.temp.name)
        self.root = self.directory / 'actual-clt-work'
        self.canonical = self.directory / 'canonical'
        self.canonical.mkdir()
        dev = self.root / guard.SOURCE_RELATIVE
        dev.mkdir(parents=True)
        for name in guard.WIRELESS_FILES:
            data = f'/* independent fixture for {name} */\n'.encode()
            (self.canonical / name).write_bytes(data)
            (dev / name).write_bytes(data)
        (dev / 'sweet_ufs.c').write_text('#define SWEET_BUILD_ID 0x2607u\n')
        self.kernel = self.root / guard.KERNEL_RELATIVE
        self.kernel.parent.mkdir(parents=True)
        self.kernel.write_bytes(kernel())
        chosen = node('chosen', [('dram-base', struct.pack('<Q', 0x80000000)),
                                 ('dram-size', struct.pack('<Q', 0x10000000))])
        cpus = node('cpus', children=[node('cpu0')])
        tree = node('device-tree', [('compatible', b'xiaomi,matisse\0mediatek,mt6983\0')], [chosen, cpus])
        self.adt = self.directory / 'board.adt'
        self.adt.write_bytes(adt.serialize(tree))
        self.command = mkpayload.platform_cmdline(self.adt.read_bytes(),
            'debug=0xc sweettrial=2607 sweetconn=1 sweetconnrc=1 sweetpmifdiag=1 sweetkeys=0')
        self.cmdline = self.directory / 'cmdline.txt'
        self.cmdline.write_text(self.command + '\n')
        self.image = self.directory / 'candidate.img'
        self.payload, _ = mkpayload.build(self.kernel, self.adt, self.command)
        self.write_image(self.payload)

    def tearDown(self):
        self.temp.cleanup()

    def write_image(self, payload=None, raw=None):
        if raw is None:
            shim = bytearray(0x1000)
            shim[56:60] = b'ARM\x64'
            struct.pack_into('<Q', shim, 16, len(shim))
            raw = embed_payload.embed(bytes(shim), payload)
        mkbootimg.build(gzip.compress(raw, mtime=0), b'fixture-ramdisk', '', self.image,
                        header_version=4, signature_size=4, signature=b'sign')

    def verify(self):
        return guard.verify(self.root, self.image, self.adt, self.cmdline, 0x2607,
                            canonical_dir=self.canonical)

    def assert_rejected(self, text):
        with self.assertRaisesRegex(guard.VerificationError, text):
            self.verify()

    def test_success_uses_only_fixed_installed_path_and_reports_segments(self):
        result = self.verify()
        self.assertTrue(result['verified'])
        self.assertEqual(result['build_kernel']['path'], str(self.kernel.resolve()))
        self.assertEqual(result['build_kernel']['sha256'], guard.sha256(kernel()))
        self.assertEqual(len(result['canonical_sources']), 24)
        self.assertEqual([entry['name'] for entry in result['segments']], ['__TEXT', '__DATA'])
        self.assertEqual(result['payload'], result['expected_payload'])
        self.assertFalse(result['build_id']['linked_instruction_verified'])

    def test_wrong_reference_kernel_selected_for_image_is_rejected(self):
        reference = self.directory / 'reference-kernel.development.sweet'
        reference.write_bytes(kernel(0x32))
        wrong_payload, _ = mkpayload.build(reference, self.adt, self.command)
        self.write_image(wrong_payload)
        with self.assertRaisesRegex(guard.VerificationError, 'embedded payload differs') as caught:
            self.verify()
        self.assertEqual(caught.exception.evidence['build_kernel']['path'], str(self.kernel.resolve()))
        self.assertNotEqual(caught.exception.evidence['payload']['sha256'],
                            caught.exception.evidence['expected_payload']['sha256'])

    def test_no_installed_kernel_fallback_to_reference(self):
        self.kernel.rename(self.root / 'kernel.development.sweet')
        self.assert_rejected('required file is absent')

    def test_installed_path_cannot_escape_via_symlink(self):
        other = self.directory / 'unrelated-kernel'
        self.kernel.rename(other)
        self.kernel.symlink_to(other)
        self.assert_rejected('escapes build root')

    def test_each_kernel_payload_segment_byte_tamper_is_rejected(self):
        for segment in range(2):
            with self.subTest(segment=segment):
                changed = bytearray(self.payload)
                offset, length = struct.unpack_from('<QQ', changed, mkpayload.SEG_TABLE + 32 * segment + 16)
                self.assertGreater(length, 128)
                changed[offset + length - 113] ^= 0x40
                self.write_image(bytes(changed))
                self.assert_rejected('embedded payload differs')

    def test_payload_header_segment_table_adt_and_cmdline_tamper_rejected(self):
        adt_offset = struct.unpack_from('<Q', self.payload, 0x20)[0]
        for offset in (0x10, mkpayload.SEG_TABLE + 8, adt_offset + 44, mkpayload.CMDLINE + 4):
            with self.subTest(offset=offset):
                changed = bytearray(self.payload)
                changed[offset] ^= 1
                self.write_image(bytes(changed))
                self.assert_rejected('embedded payload differs')

    def test_supplied_adt_mismatch_rejected(self):
        tree, _ = adt.parse(self.adt.read_bytes())
        tree.children[0].props.append(('extra', 0, b'changed'))
        self.adt.write_bytes(adt.serialize(tree))
        self.assert_rejected('embedded payload differs')

    def test_supplied_cmdline_mismatch_rejected(self):
        self.cmdline.write_text(self.command.replace('sweettrial=2607', 'sweettrial=2606') + '\n')
        self.assert_rejected('embedded payload differs')

    def test_noncanonical_command_line_is_not_silently_normalized(self):
        self.cmdline.write_text(self.command.replace('sweetbattery=0', '') + '\n')
        self.assert_rejected('exact effective')

    def test_build_source_missing_changed_or_inventory_added_rejected(self):
        path = self.root / guard.SOURCE_RELATIVE / 'sweet_wireless.c'
        path.write_bytes(path.read_bytes() + b'changed\n')
        self.assert_rejected('source differs.*sweet_wireless.c')
        path.unlink()
        self.assert_rejected('required file is absent')
        shutil.copyfile(self.canonical / path.name, path)
        (self.canonical / 'unexpected.c').write_text('extra')
        self.assert_rejected('fixed twenty-four')

    def test_ufs_source_id_mismatch_duplicate_or_expression_rejected(self):
        source = self.root / guard.SOURCE_RELATIVE / 'sweet_ufs.c'
        for definition in ('#define SWEET_BUILD_ID 0x2606u\n',
                           '#define SWEET_BUILD_ID 0x2607u\n#define SWEET_BUILD_ID 0x2607u\n',
                           '#define SWEET_BUILD_ID (0x2607u)\n'):
            with self.subTest(definition=definition):
                source.write_text(definition)
                self.assert_rejected('SWEET_BUILD_ID')

    def test_commented_build_id_cannot_override_explicit_source(self):
        source = self.root / guard.SOURCE_RELATIVE / 'sweet_ufs.c'
        source.write_text('/* #define SWEET_BUILD_ID 0x2606u */\n#define SWEET_BUILD_ID 0x2607u // actual\n')
        self.assertTrue(self.verify()['verified'])

    def test_bad_embedded_marker_length_and_raw_size_rejected(self):
        image = self.image.read_bytes()
        kernel_size = struct.unpack_from('<I', image, 8)[0]
        raw = bytearray(gzip.decompress(image[4096:4096 + kernel_size]))
        for offset in (0x1008, 16):
            with self.subTest(offset=offset):
                changed = bytearray(raw)
                changed[offset] ^= 1
                self.write_image(raw=bytes(changed))
                self.assert_rejected('SWEETAPP|magic/size')

    def test_truncated_boot_and_gzip_multiple_members_rejected(self):
        self.image.write_bytes(self.image.read_bytes()[:-4096])
        self.assert_rejected('bounds|final size')
        self.write_image(self.payload)
        image = self.image.read_bytes()
        size = struct.unpack_from('<I', image, 8)[0]
        compressed = image[4096:4096 + size] + gzip.compress(b'second', mtime=0)
        mkbootimg.build(compressed, b'fixture-ramdisk', '', self.image, header_version=4)
        self.assert_rejected('one complete bounded gzip')

    def test_cli_has_no_reference_kernel_option(self):
        with contextlib.redirect_stderr(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as caught:
                guard.main(['--kernel', 'reference'])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('--build-root', output.getvalue())


if __name__ == '__main__':
    unittest.main()
