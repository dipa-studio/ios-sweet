"""Keep old display records distinguishable from a newly booted kernel."""
import importlib.util
from pathlib import Path
import struct
import unittest

spec = importlib.util.spec_from_file_location(
    'sweet_marks', Path(__file__).resolve().parents[1] / 'sweet-marks.py')
marks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(marks)


def block(*records):
    data = bytearray(4096)
    struct.pack_into('<8sII', data, 0, b'SWEETMRK', 1, len(records))
    for i, (code, a, b) in enumerate(records):
        struct.pack_into('<IIQQ', data, 16 + i * 24, code, 0, a, b)
    return data


def wireless_snapshot(state=3, rc=0, valid=7, blockers=0, pwr=0xc000000d, rx=0, tx=0):
    return [
        (450, 1, 1), (452, 3, 0),
        (453, 0x1c001e04, 0), (454, 0x1c001e04, pwr),
        (453, 0x10001c9c, 0), (454, 0x10001c9c, rx),
        (453, 0x10001c5c, 0), (454, 0x10001c5c, tx),
        (455, (state << 32) | (rc & 0xffffffff), (valid << 32) | blockers),
        (456, 0, 0),
    ]


class MarksTests(unittest.TestCase):
    def test_old_record_does_not_claim_new_busy_diagnostics(self):
        text = marks.decode(block((92, 201, 201)))
        self.assertIn('may be a stale record', text)
        self.assertIn('TE timeouts', text)
        self.assertNotIn('busy skips', text)

    def test_build_id_selects_new_semantics_even_if_it_appears_later(self):
        text = marks.decode(block((92, 2, 0x80000000), (99, 0x2303, 0)))
        self.assertIn('kernel build ID 0x2303', text)
        self.assertIn('busy skips', text)
        self.assertNotIn('TE timeouts', text)

    def test_translation_fault_and_normal_nc_are_distinct(self):
        text = marks.decode(block((91, 0x44000000fcb3f000, 0x805)))
        self.assertIn('first: PA page=0xfcb3f000, attributes=0x44 (Normal-NC)', text)
        self.assertIn('last: translation FAULT', text)

    def test_corrupt_or_incompatible_records_are_rejected(self):
        for offset, value in ((8, 2), (12, 161)):
            data = block()
            struct.pack_into('<I', data, offset, value)
            with self.assertRaises(ValueError):
                marks.decode(data)
        with self.assertRaises(ValueError):
            marks.decode(block()[:100])

    def test_wireless_complete_capture_only_establishes_read_only_ap_snapshot(self):
        text = marks.decode(block((99, 0x2602, 0), *wireless_snapshot()))
        self.assertIn('ABI 1, mode=1', text)
        self.assertIn('SPM, mask=0x3', text)
        self.assertIn('PA 0x1c001e04 (PWR_CON) = 0xc000000d', text)
        self.assertIn('PA 0x10001c9c (RX_PROTECT)', text)
        self.assertIn('PA 0x10001c5c (TX_PROTECT)', text)
        self.assertIn('state=host-gates-open (3), rc=0, valid=0x7, blockers=0x0', text)
        self.assertIn('raw AP values recompute blockers=0x0', text)
        self.assertIn('wireless read-only AP snapshot complete', text)
        self.assertIn('firmware=unprobed', text)
        self.assertIn('CONN off-domain clocks and radios remain unverified', text)
        self.assertNotIn('firmware ready', text)

    def test_wireless_blocked_capture_is_distinct_from_read_error(self):
        records = wireless_snapshot(state=2, blockers=0x10, rx=1)
        text = marks.decode(block(*records))
        self.assertIn('state=host-gates-blocked (2), rc=0', text)
        self.assertIn('blockers=0x10', text)
        self.assertIn('raw AP values recompute blockers=0x10', text)
        self.assertIn('wireless read-only AP snapshot complete', text)
        self.assertNotIn('host-gates-open', text)

    def test_wireless_each_ap_blocker_is_recomputed_from_raw_values(self):
        # Fixed independent vectors: each required request/ack bit must be set;
        # reset must be released; isolation, clock-disable and protections clear.
        vectors = (
            (0xc0000009, 0, 0, 0x01),  # power request bit2 absent
            (0xc0000005, 0, 0, 0x01),  # power request bit3 absent
            (0x8000000d, 0, 0, 0x01),  # power acknowledgement bit30 absent
            (0x4000000d, 0, 0, 0x01),  # power acknowledgement bit31 absent
            (0xc000000c, 0, 0, 0x02),  # reset asserted
            (0xc000000f, 0, 0, 0x04),  # isolated
            (0xc000001d, 0, 0, 0x08),  # AP bus clock disabled
            (0xc000000d, 1, 0, 0x10),  # RX protected
            (0xc000000d, 0, 0x1000, 0x20),  # TX protected
        )
        for pwr, rx, tx, blockers in vectors:
            with self.subTest(pwr=hex(pwr), rx=rx, tx=tx, blockers=blockers):
                consistent = marks.decode(block(*wireless_snapshot(
                    state=2, blockers=blockers, pwr=pwr, rx=rx, tx=tx)))
                self.assertIn(f'raw AP values recompute blockers=0x{blockers:x}', consistent)
                self.assertIn('wireless read-only AP snapshot complete', consistent)
                lying_open = marks.decode(block(*wireless_snapshot(pwr=pwr, rx=rx, tx=tx)))
                self.assertIn(f'raw AP blockers=0x{blockers:x} contradict reported blockers=0x0', lying_open)
                self.assertIn('wireless reported result', lying_open)
                self.assertIn('incomplete/unverified', lying_open)
                self.assertNotIn('wireless read-only AP snapshot complete', lying_open)
        for blockers in (1, 2, 4, 8, 0x10, 0x20):
            with self.subTest(false_blocker=blockers):
                lying_blocked = marks.decode(block(*wireless_snapshot(state=2, blockers=blockers)))
                self.assertIn(f'raw AP blockers=0x0 contradict reported blockers=0x{blockers:x}', lying_blocked)
                self.assertNotIn('wireless read-only AP snapshot complete', lying_blocked)

    def test_wireless_mixed_ap_blockers_cannot_be_hidden_or_invented(self):
        for pwr, rx, tx, expected in ((0, 1, 0x1000, 0x33),
                                      (0x12, 1, 0x1000, 0x3f),
                                      (0xc000001f, 1, 0, 0x1c)):
            with self.subTest(pwr=pwr, rx=rx, tx=tx):
                consistent = marks.decode(block(*wireless_snapshot(
                    state=2, blockers=expected, pwr=pwr, rx=rx, tx=tx)))
                self.assertIn(f'raw AP values recompute blockers=0x{expected:x}', consistent)
                self.assertIn('wireless read-only AP snapshot complete', consistent)
                for reported in (0, expected ^ 1, expected ^ 0x20):
                    contradictory = marks.decode(block(*wireless_snapshot(
                        state=2 if reported else 3, blockers=reported, pwr=pwr, rx=rx, tx=tx)))
                    self.assertIn(f'raw AP blockers=0x{expected:x} contradict reported blockers=0x{reported:x}',
                                  contradictory)
                    self.assertIn('firmware=unprobed', contradictory)
                    self.assertNotIn('wireless read-only AP snapshot complete', contradictory)

    def test_wireless_unrelated_register_bits_do_not_create_blockers(self):
        text = marks.decode(block(*wireless_snapshot(
            pwr=0xffffffed, rx=0xfffffffe, tx=0xffffefff)))
        self.assertIn('raw AP values recompute blockers=0x0', text)
        self.assertIn('wireless read-only AP snapshot complete', text)

    def test_wireless_entry_and_pending_read_do_not_claim_completion(self):
        for records in ([(450, 1, 1)], wireless_snapshot()[:3]):
            with self.subTest(records=records):
                text = marks.decode(block(*records))
                self.assertIn('entry does not establish completion', text)
                self.assertIn('no result/completion marker', text)
                self.assertIn('firmware=unprobed', text)
                self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_result_without_cleanup_is_incomplete(self):
        text = marks.decode(block(*wireless_snapshot()[:-1]))
        self.assertIn('wireless reported result', text)
        self.assertIn('cleanup marker is absent', text)
        self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_unsupported_abi_and_orphan_result_stay_raw(self):
        records = wireless_snapshot()
        records[0] = (450, 2, 1)
        text = marks.decode(block(*records))
        self.assertIn('unsupported ABI 2', text)
        self.assertIn('remaining fields left raw', text)
        self.assertNotIn('state=host-gates-open', text)
        orphan = marks.decode(block(*wireless_snapshot()[1:]))
        self.assertIn('ABI context unavailable', orphan)
        self.assertNotIn('wireless reported result', orphan)

    def test_wireless_skip_reasons_do_not_imply_capture(self):
        for mode, reason, name in ((9, 1, 'unsupported-mode'), (1, 2, 'unsupported-board')):
            with self.subTest(reason=reason):
                text = marks.decode(block((450, 1, mode), (451, reason, 0)))
                self.assertIn(name, text)
                self.assertIn('capture not performed', text)
                self.assertNotIn('wireless reported result', text)
                self.assertNotIn('wireless read-only AP snapshot complete', text)
        inconsistent = marks.decode(block((450, 1, 1), (451, 1, 0)))
        self.assertIn('inconsistent skip reason', inconsistent)

    def test_wireless_mapping_failure_never_implies_register_reads(self):
        for mask in (0, 1, 2):
            with self.subTest(mask=mask):
                text = marks.decode(block((450, 1, 1), (452, mask, 0), (456, 0, 0)))
                self.assertIn('wireless mapping failed; capture not performed', text)
                self.assertNotIn('wireless read intent', text)
                self.assertNotIn('wireless reported result', text)
                self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_partial_read_failure_sign_extends_return_code(self):
        records = wireless_snapshot()[:5]
        records.extend([(455, (1 << 32) | 0xfffffffe, 1 << 32), (456, 0, 0)])
        text = marks.decode(block(*records))
        self.assertIn('state=read-error (1), rc=-2, valid=0x1', text)
        self.assertIn('wireless AP read failed; capture is partial', text)
        self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_rejects_unlisted_pa_without_truncating_64_bits(self):
        records = wireless_snapshot()
        records[2] = (453, 0x118000000, 0)
        records[3] = (454, 0x118000000, 0)
        text = marks.decode(block(*records))
        self.assertIn('PA 0x118000000 (outside allowlist)', text)
        self.assertIn('read address outside AP allowlist', text)
        self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_duplicate_out_of_order_and_invalid_fields_cannot_complete(self):
        mutations = []
        records = wireless_snapshot()
        mutations.append(records + [records[0]])
        mutations.append(records[:-1] + [records[-2], records[-1]])
        mutations.append(records[:2] + [records[3], records[2]] + records[4:])
        mutations.append(wireless_snapshot(valid=3))
        mutations.append(wireless_snapshot(state=3, blockers=1))
        mutations.append(wireless_snapshot(state=8))
        mutations.append(wireless_snapshot(blockers=0x40))
        for index, replacement in ((1, (452, 7, 0)), (2, (453, 0x1c001e04, 1)),
                                   (3, (454, 0x1c001e04, 1 << 32)), (9, (456, 1, 0))):
            changed = wireless_snapshot()
            changed[index] = replacement
            mutations.append(changed)
        for records in mutations:
            with self.subTest(records=records):
                text = marks.decode(block(*records))
                self.assertIn('incomplete', text)
                self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_wireless_decoder_preserves_display_semantics_and_avoids_gpu_code_range(self):
        gpu = marks.decode(block((320, 1, 2), (360, 1, 1), (365, 3 << 32, 7 << 32),
                                 (447, 2, 3)))
        self.assertNotIn('wireless', gpu)
        text = marks.decode(block((92, 2, 0), *wireless_snapshot(), (99, 0x2602, 0)))
        self.assertIn('busy skips', text)
        self.assertNotIn('TE timeouts', text)
        legacy = marks.decode(block((92, 2, 0), *wireless_snapshot()))
        self.assertIn('TE timeouts', legacy)
        self.assertIn('may be a stale record', legacy)


if __name__ == '__main__':
    unittest.main()
