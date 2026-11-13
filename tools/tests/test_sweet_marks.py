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


def wireless_rc_snapshot(value=0):
    return [(457, 1, 1), (458, 1, 0), (459, 0x1c00d004, 0),
            (460, 0x1c00d004, value), (461, 0, 0)]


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
        for offset, value in ((8, 2), (12, 171)):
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

    def test_wireless_nonzero_record_padding_is_incomplete(self):
        records = wireless_snapshot()
        data = block(*records)
        # The first wireless record is the entry; its reserved padding must
        # be checked before any AP result is treated as complete.
        struct.pack_into('<I', data, 16 + 4, 1)
        text = marks.decode(data)
        self.assertIn('nonzero AP wireless record padding', text)
        self.assertNotIn('wireless read-only AP snapshot complete', text)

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


class WirelessRCMarksTests(unittest.TestCase):
    def assert_unverified(self, records):
        text = marks.decode(block(*records))
        self.assertIn('wireless RC diagnostic incomplete/unverified', text)
        self.assertNotIn('wireless RC selector read complete', text)
        self.assertNotIn('current source-backed RC branch', text)
        self.assertNotIn('current source-backed legacy branch', text)
        return text

    def test_absent_rc_records_preserve_old_ap_decoder_output(self):
        old = wireless_snapshot()
        self.assertEqual(marks.decode_wireless_rc([]), [])
        old_records = [(code, 0, a, b) for code, a, b in old]
        self.assertEqual(marks.decode_wireless_rc(old_records), [])
        text = marks.decode(block(*old))
        self.assertNotIn('wireless RC', text)
        combined = old_records + [(code, 0, a, b) for code, a, b in wireless_rc_snapshot(1)]
        self.assertEqual(marks.decode_wireless(old_records), marks.decode_wireless(combined))
        self.assertEqual(marks.WIRELESS_CODES, frozenset(range(450, 457)))
        self.assertTrue(marks.WIRELESS_CODES.isdisjoint(marks.WIRELESS_RC_CODES))

    def test_bit_zero_alone_selects_source_branch_with_no_radio_claim(self):
        for raw, bit, branch in ((0, 0, 'legacy'), (1, 1, 'RC'),
                                 (0xfffffffe, 0, 'legacy'), (0xffffffff, 1, 'RC'),
                                 (0x80000000, 0, 'legacy'), (0x80000001, 1, 'RC')):
            with self.subTest(raw=hex(raw)):
                text = marks.decode(block(*wireless_rc_snapshot(raw)))
                self.assertIn(f'PA 0x1c00d004 = 0x{raw:08x}', text)
                self.assertIn(f'wireless RC selector read complete: bit0={bit}, '
                              f'current source-backed {branch} branch', text)
                self.assertIn('does not establish 26/52MHz frequency, rail state, '
                              'firmware state or ownership', text)
                self.assertIn('RC completion does not validate the AP diagnostic', text)
                self.assertNotIn('wireless read-only AP snapshot complete', text)
                self.assertNotIn('firmware ready', text)

    def test_valid_rc_summary_is_appended_after_complete_ap_summary(self):
        text = marks.decode(block(*wireless_snapshot(), *wireless_rc_snapshot(1)))
        self.assertIn('wireless read-only AP snapshot complete', text)
        self.assertIn('wireless RC selector read complete', text)
        self.assertLess(text.index('# wireless AP-only diagnostic'),
                        text.index('# wireless RC selector diagnostic'))
        # RC completion remains independent of an invalid AP result.
        invalid_ap = wireless_snapshot(blockers=1)
        text = marks.decode(block(*invalid_ap, *wireless_rc_snapshot(0)))
        self.assertIn('wireless diagnostic incomplete/unverified', text)
        self.assertIn('wireless RC selector read complete', text)
        self.assertNotIn('wireless read-only AP snapshot complete', text)

    def test_nonzero_unsupported_mode_only_skips_and_disabled_emission_is_invalid(self):
        for mode in (2, 9, 0xffffffffffffffff):
            with self.subTest(mode=mode):
                text = marks.decode(block((457, 1, mode), (461, 0, 0)))
                self.assertIn('skipped: unsupported mode; read not performed', text)
                self.assertNotIn('incomplete/unverified', text)
                self.assertNotIn('wireless RC selector read complete', text)
        for records in ([(457, 1, 0), (461, 0, 0)],
                        [(457, 1, 0)] + wireless_rc_snapshot()[1:],
                        [(457, 1, 2)] + wireless_rc_snapshot()[1:],
                        [(457, 1, 1), (461, 0, 0)]):
            with self.subTest(records=records):
                text = self.assert_unverified(records)
                self.assertNotIn('skipped: unsupported mode; read not performed', text)
        self.assertIn('disabled RC mode must not emit RC markers',
                      self.assert_unverified([(457, 1, 0), (461, 0, 0)]))

    def test_mapping_failure_requires_exact_sequence_and_zero_flag(self):
        text = marks.decode(block((457, 1, 1), (458, 0, 0), (461, 0, 0)))
        self.assertIn('wireless RC mapping failed; read not performed', text)
        self.assertNotIn('incomplete/unverified', text)
        self.assertNotIn('wireless RC read intent', text)
        self.assertNotIn('wireless RC selector read complete', text)
        for records in ([(457, 1, 1), (458, 1, 0), (461, 0, 0)],
                        [(457, 1, 1), (458, 0, 1), (461, 0, 0)],
                        [(457, 1, 1), (458, 0, 0)],
                        [(457, 1, 1), (458, 2, 0), (461, 0, 0)],
                        [(457, 1, 1), (458, 0, 0)] + wireless_rc_snapshot()[2:]):
            with self.subTest(records=records):
                text = self.assert_unverified(records)
                self.assertNotIn('wireless RC mapping failed; read not performed', text)

    def test_entry_context_rejects_unsupported_abi_and_orphan_records(self):
        for abi in (0, 2, 1 << 32):
            records = wireless_rc_snapshot()
            records[0] = (457, abi, 1)
            text = self.assert_unverified(records)
            self.assertIn(f'unsupported ABI {abi}', text)
            self.assertIn('remaining fields left raw', text)
            self.assertNotIn('wireless RC read value mark', text)
        for records in (wireless_rc_snapshot()[1:], [(460, 0x1c00d004, 1)],
                        [(461, 0, 0)], wireless_rc_snapshot() + [(457, 1, 1)],
                        [wireless_rc_snapshot()[1], wireless_rc_snapshot()[0]]):
            with self.subTest(records=records):
                text = self.assert_unverified(records)
                self.assertIn('ABI context unavailable', text)

    def test_every_truncated_prefix_and_missing_record_remains_unverified(self):
        records = wireless_rc_snapshot(1)
        for size in range(1, len(records)):
            with self.subTest(prefix=size):
                self.assert_unverified(records[:size])
        for missing in range(len(records)):
            with self.subTest(missing=missing):
                self.assert_unverified(records[:missing] + records[missing+1:])
        text = self.assert_unverified(records[:-1])
        self.assertIn('RC cleanup marker is absent', text)

    def test_each_duplicate_and_order_swap_is_rejected(self):
        records = wireless_rc_snapshot(1)
        for index in range(len(records)):
            with self.subTest(duplicate=index):
                self.assert_unverified(records[:index] + [records[index]] + records[index:])
        for index in range(len(records)-1):
            changed = list(records)
            changed[index], changed[index+1] = changed[index+1], changed[index]
            with self.subTest(swap=index):
                self.assert_unverified(changed)

    def test_address_width_value_width_and_reserved_fields_are_validated(self):
        mutations = (
            (1, (458, 1, 1)), (1, (458, 1 << 32, 0)),
            (2, (459, 0x1c00d004, 1)), (2, (459, 0x11c00d004, 0)),
            (2, (459, 0x18000000, 0)), (3, (460, 0x11c00d004, 1)),
            (3, (460, 0x1c00d008, 1)), (3, (460, 0x1c00d004, 1 << 32)),
            (3, (460, 0x1c00d004, 0xffffffffffffffff)),
            (4, (461, 1, 0)), (4, (461, 0, 1)),
        )
        for index, replacement in mutations:
            changed = wireless_rc_snapshot()
            changed[index] = replacement
            with self.subTest(replacement=replacement):
                self.assert_unverified(changed)
        for index in range(5):
            data = block(*wireless_rc_snapshot(1))
            struct.pack_into('<I', data, 16 + index*24 + 4, 1)
            with self.subTest(padding=index):
                text = marks.decode(data)
                self.assertIn('nonzero RC record padding', text)
                self.assertNotIn('wireless RC selector read complete', text)

    def test_rc_cannot_precede_or_interleave_existing_ap_markers(self):
        ap, rc = wireless_snapshot(), wireless_rc_snapshot(1)
        for records in (rc + ap, ap[:-1] + rc + ap[-1:],
                        ap[:2] + rc[:2] + ap[2:] + rc[2:]):
            with self.subTest(records=records):
                text = self.assert_unverified(records)
                self.assertIn('RC markers must follow the AP diagnostic markers', text)
        # Unrelated boot records do not change the independent RC protocol.
        text = marks.decode(block((99, 0x2605, 0), *rc, (60, 0, 0)))
        self.assertIn('wireless RC selector read complete', text)


if __name__ == '__main__':
    unittest.main()
