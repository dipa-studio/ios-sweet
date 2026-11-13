"""Actual marker fixtures for the passive MT6983 PMIF AP snapshot ABI."""
import importlib.util
from pathlib import Path
import re
import struct
import unittest

spec = importlib.util.spec_from_file_location(
    'sweet_marks', Path(__file__).resolve().parents[1] / 'sweet-marks.py')
marks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(marks)


def block(*records, count=None):
    """Build one 4 KiB SWEETMRK block; record fields are exact u32/u64 slots."""
    if count is None:
        count = len(records)
    data = bytearray(4096)
    struct.pack_into('<8sII', data, 0, b'SWEETMRK', 1, count)
    for index, (code, a, b) in enumerate(records):
        struct.pack_into('<IIQQ', data, 16 + index * 24, code, 0, a, b)
    return data


# Keep this fixture independent from the decoder's table: changing the
# implementation's allowlist must make the test fail visibly.
PMIF_PAS = (
    0x1c015000, 0x1c015024, 0x1c015150, 0x1c0153b8, 0x1c0158a8,
    0x1c801004, 0x1c801008, 0x1c801010, 0x1c8010fc, 0x1c0159b0,
)
EXPECTED_CODES = [464, 465] + [466, 467] * len(PMIF_PAS) + [468, 469]


def ap_snapshot():
    """The exact successful ABI-1 AP capture required before PMIF records."""
    return [
        (450, 1, 1),
        (452, 3, 0),
        (453, 0x1c001e04, 0), (454, 0x1c001e04, 0xc000000d),
        (453, 0x10001c9c, 0), (454, 0x10001c9c, 0),
        (453, 0x10001c5c, 0), (454, 0x10001c5c, 0),
        (455, 3 << 32, 7 << 32), (456, 0, 0),
    ]


def pmif_success(mode=1):
    records = [(464, 1, mode), (465, 3, 0)]
    for address in PMIF_PAS:
        records.extend(((466, address, 0), (467, address, 0)))
    records.extend(((468, 0x3ff, 0), (469, 3, 0)))
    return records


def pmif_skip(mode=2):
    return [(464, 1, mode), (468, 0, 1), (469, 0, 0)]


def pmif_mapfail(mask):
    return [(464, 1, 1), (465, mask, 0), (468, 0, 2), (469, mask, 0)]


class PMIFMarksTests(unittest.TestCase):
    def decode(self, records, ap=True):
        return marks.decode(block(*(ap_snapshot() if ap else []), *records))

    def assert_incomplete(self, records, ap=True):
        text = self.decode(records, ap=ap)
        self.assertIn('wireless PMIF diagnostic incomplete/unverified', text)
        self.assertNotIn('wireless PMIF AP snapshot complete', text)
        return text

    def test_no_pmif_records_leave_legacy_decoder_unchanged(self):
        self.assertEqual(marks.decode_wireless_pmif([]), [])
        self.assertNotIn('PMIF', marks.decode(block((99, 0x2605, 0))))

    def test_success_is_exact_24_record_capture_and_scoped(self):
        records = pmif_success()
        self.assertEqual(len(records), 24)
        self.assertEqual([code for code, _a, _b in records], EXPECTED_CODES)
        text = self.decode(records)
        self.assertIn('wireless PMIF AP snapshot complete', text)
        self.assertIn('no PMIC command issued', text)
        self.assertIn('vendor err18=0', text)
        self.assertIn('does not establish ready/owned', text)
        self.assertNotIn('firmware ready', text)

    def test_success_requires_full_preceding_ap_snapshot_but_rc_is_optional(self):
        text = self.decode(pmif_success() + [], ap=True)
        self.assertIn('wireless PMIF AP snapshot complete', text)
        text = self.decode(pmif_success(), ap=False)
        self.assertIn('complete preceding AP diagnostic is absent', text)
        text = marks.decode(block(*(ap_snapshot()[:-1] + pmif_success())))
        self.assertIn('complete preceding AP diagnostic is absent', text)
        self.assertNotIn('wireless PMIF AP snapshot complete', text)
        # A complete AP snapshot plus an earlier failed/absent RC is allowed.
        failed_rc = [(457, 1, 1), (458, 0, 0), (461, 0, 0)]
        text = marks.decode(block(*ap_snapshot(), *failed_rc, *pmif_success()))
        self.assertIn('wireless PMIF AP snapshot complete', text)

    def test_pmif_records_must_follow_all_ap_and_rc_records(self):
        rc = [(457, 1, 1), (458, 1, 0), (459, marks.WIRELESS_RC_PA, 0),
              (460, marks.WIRELESS_RC_PA, 1), (461, 0, 0)]
        text = marks.decode(block(*pmif_success(), *ap_snapshot(), *rc))
        self.assertIn('must follow all AP/RC markers', text)
        text = marks.decode(block(*ap_snapshot()[:4], *pmif_success(), *ap_snapshot()[4:]))
        self.assertIn('must follow all AP/RC markers', text)

    def test_unsupported_modes_have_exact_three_record_shape(self):
        for mode in (0, 2, 9, 0xffffffffffffffff):
            with self.subTest(mode=mode):
                text = self.decode(pmif_skip(mode))
                if mode == 0:
                    self.assertIn('unsupported mode cannot establish', text)
                    self.assertIn('incomplete/unverified', text)
                else:
                    self.assertIn('skipped: unsupported mode; no AP access', text)
                    self.assertNotIn('incomplete/unverified', text)
        for records in ([(464, 1, 2), (468, 0, 1)],
                        [(464, 1, 2), (468, 0, 1), (469, 0, 0), (469, 0, 0)],
                        [(464, 1, 2), (468, 0, 1), (469, 1, 0)]):
            self.assert_incomplete(records)

    def test_mapping_failure_accepts_only_masks_zero_one_two(self):
        for mask in (0, 1, 2):
            with self.subTest(mask=mask):
                text = self.decode(pmif_mapfail(mask))
                self.assertIn('wireless PMIF mapping failed; no register read performed', text)
                self.assertNotIn('incomplete/unverified', text)
                self.assertNotIn('wireless PMIF read intent', text)
        for records in (pmif_mapfail(3), pmif_mapfail(4),
                        [(464, 1, 1), (465, 1, 1), (468, 0, 2), (469, 1, 0)],
                        [(464, 1, 1), (465, 0, 0), (468, 0, 2)],
                        [(464, 1, 1), (465, 0, 0), (468, 0, 2), (469, 0, 1)]):
            self.assert_incomplete(records)

    def test_exact_order_duplicates_truncation_and_cleanup_are_rejected(self):
        records = pmif_success()
        mutations = [records[:-1], records + [records[0]],
                     records[:3] + [records[2]] + records[3:],
                     records[:2] + [records[3], records[2]] + records[4:],
                     records[:-1] + [records[-2], records[-1]],
                     records[:-1] + [(469, 2, 0)]]
        for changed in mutations:
            with self.subTest(codes=[code for code, _a, _b in changed]):
                self.assert_incomplete(changed)

    def test_every_pmif_record_padding_must_be_zero(self):
        records = pmif_success()
        for index in range(len(records)):
            data = block(*ap_snapshot(), *records)
            offset = 16 + (len(ap_snapshot()) + index) * 24 + 4
            struct.pack_into('<I', data, offset, 1)
            with self.subTest(index=index):
                text = marks.decode(data)
                self.assertIn('nonzero PMIF record padding', text)
                self.assertNotIn('wireless PMIF AP snapshot complete', text)

    def test_each_address_is_fixed_64_bit_pa_and_each_value_is_u32(self):
        for index, address in enumerate(PMIF_PAS):
            changed = pmif_success()
            changed[2 + 2 * index] = (466, address | (1 << 32), 0)
            self.assert_incomplete(changed)
            changed = pmif_success()
            changed[3 + 2 * index] = (467, address, 1 << 32)
            self.assert_incomplete(changed)
        for index in range(len(PMIF_PAS)):
            changed = pmif_success()
            changed[2 + 2 * index] = (466, PMIF_PAS[index] ^ 4, 0)
            self.assert_incomplete(changed)
            changed = pmif_success()
            changed[3 + 2 * index] = (467, PMIF_PAS[index] ^ 4, 0)
            self.assert_incomplete(changed)

    def test_intent_reserved_fields_and_result_cleanup_fields_are_strict(self):
        for index in range(len(PMIF_PAS)):
            changed = pmif_success()
            changed[2 + 2 * index] = (466, PMIF_PAS[index], 1)
            self.assert_incomplete(changed)
            changed = pmif_success()
            changed[3 + 2 * index] = (467, PMIF_PAS[index], 1 << 32)
            self.assert_incomplete(changed)
        for replacement in ((468, 0x400, 0), (468, 0x3ff, 1),
                            (469, 4, 0), (469, 3, 1)):
            changed = pmif_success()
            changed[-2 if replacement[0] == 468 else -1] = replacement
            self.assert_incomplete(changed)

    def test_unknown_codes_outside_pmif_range_do_not_change_result(self):
        clean_records = [(code, 0, a, b) for code, a, b in pmif_success()]
        clean = [re.sub(r'mark\[\d+\]', 'mark[*]', line)
                 for line in marks.decode_wireless_pmif(clean_records)]
        for unknown in (0, 463, 470, 999, 0xffffffff):
            with self.subTest(unknown=unknown):
                records = [(unknown, 0, 0xdeadbeef, 0x12345678)] + clean_records
                text = marks.decode_wireless_pmif(records)
                self.assertEqual([re.sub(r'mark\[\d+\]', 'mark[*]', line)
                                  for line in text], clean)

    def test_abi_and_entry_fields_are_strict(self):
        for abi, mode in ((0, 1), (2, 1), (1 << 32, 1), (1, 2)):
            changed = pmif_success()
            changed[0] = (464, abi, mode)
            text = self.decode(changed)
            if abi != 1:
                self.assertIn('unsupported ABI', text)
            else:
                self.assertIn('unsupported mode cannot establish', text)
            self.assertNotIn('wireless PMIF AP snapshot complete', text)
        for changed in (pmif_success()[1:], [(464, 1, 1)] + pmif_success(),
                        [(464, 1, 1), (464, 1, 1)] + pmif_success()[1:]):
            self.assert_incomplete(changed)


if __name__ == '__main__':
    unittest.main()
