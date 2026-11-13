"""Adversarial saved-marker fixtures for the UNVALIDATED one-shot probe."""
import importlib.util
from pathlib import Path
import struct
import unittest


spec = importlib.util.spec_from_file_location(
    'probe_marks', Path(__file__).resolve().parents[1] / 'sweet-marks.py')
marks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(marks)

# Literal protocol fixtures independent from the implementation's tables.
BASELINE = (
    (0x1c015000, 1), (0x1c015024, 0x1fbfff),
    (0x1c015150, 0x1ebfff), (0x1c0153b8, 1),
    (0x1c0158a8, 0x8441), (0x1c801004, 0),
    (0x1c801008, 0), (0x1c801010, 1),
    (0x1c8010fc, 0x100018), (0x1c0159b0, 0xfdffffff),
)
EVENTS = [
    (474, 0x1c015880, 0xc90007f4), (475, 0x1c015880, 0xc90007f4),
    (476, 0x1c015894, 0), (477, 0x1c015894, 0x12340001),
    (474, 0x1c0158a4, 1), (475, 0x1c0158a4, 1),
]


def flags(initial=0, response=0, final=0, data=0, acc=0, clear=0,
          time=True, observed=False):
    return (initial | response << 4 | final << 8 | data << 12 |
            acc << 16 | clear << 20 | 1 << 24 | int(time) << 25 |
            int(observed) << 26)


def core(result=1, event_count=6, flag_word=0x7ffffff,
         initial=0x8441, response=0x2844d, final=0x8441,
         wait=1, final_polls=1, rawerror=0, failed=0):
    reports = [result & 0xffffffff, flag_word, initial, response, final,
               wait << 32 | final_polls, rawerror & 0xffffffff, failed]
    return ([(470, 1, 1), (472, 3, 0)] +
            [(473, pa, value) for pa, value in BASELINE] + EVENTS[:event_count] +
            [(478, i, value) for i, value in enumerate(reports)] + [(479, 3, 0)])


def records(rows):
    return [(code, 0, a, b) for code, a, b in rows]


def block(rows):
    data = bytearray(4096)
    struct.pack_into('<8sII', data, 0, b'SWEETMRK', 1, len(rows))
    for index, row in enumerate(records(rows)):
        struct.pack_into('<IIQQ', data, 16 + index * 24, *row)
    return data


class PMIFProbeMarksTests(unittest.TestCase):
    def decode(self, rows):
        return '\n'.join(marks.decode_pmif_probe(records(rows)))

    def rejected(self, rows):
        text = self.decode(rows)
        self.assertIn('PMIF probe incomplete/unverified:', text)
        self.assertNotIn('raw handshake OBSERVED', text)
        self.assertIn('UNVALIDATED', text)
        return text

    def accepted(self, rows, observed=False):
        text = self.decode(rows)
        self.assertNotIn('incomplete/unverified', text)
        self.assertIn('UNVALIDATED', text)
        self.assertEqual('raw handshake OBSERVED' in text, observed)
        return text

    def test_no_probe_records_do_not_change_old_decoder(self):
        self.assertEqual(marks.decode_pmif_probe([]), [])
        self.assertNotIn('PMIF probe', marks.decode(block([(99, 0x2607, 0)])))

    def test_observed_is_raw_and_not_validated(self):
        rows = core()
        self.assertEqual(len(rows), 27)
        text = self.accepted(rows, observed=True)
        self.assertIn('raw RDATA callback word=0x12340001', text)
        self.assertIn('low_byte=0x01, timely=1; UNVALIDATED', text)
        self.assertIn('not valid PMIC data, permission, frequency or radio readiness', text)
        self.assertIn('raw handshake OBSERVED', marks.decode(block(rows)))

    def test_does_not_require_legacy_ap_rc_pmif_markers(self):
        self.accepted(core(), observed=True)
        rows = [(999, 5, 7)] + core()[:12] + [(462, 2, 3)] + core()[12:]
        self.accepted(rows, observed=True)

    def test_early_gates_have_exact_shape_and_mode(self):
        for reason in (1, 2, 3, 4):
            mode = 7 if reason == 1 else 1
            text = self.accepted([(470, 1, mode), (471, reason, 0), (479, 0, 0)])
            self.assertIn('gated before any command', text)
            self.rejected([(470, 1, mode), (471, reason, 0), (479, 1, 0)])
        for rows in (
            [(470, 1, 0), (471, 1, 0), (479, 0, 0)],
            [(470, 1, 1), (471, 1, 0), (479, 0, 0)],
            [(470, 1, 2), (471, 2, 0), (479, 0, 0)],
            [(470, 1, 1), (471, 7, 0), (479, 0, 0)],
            [(470, 1, 1), (471, 2, 1), (479, 0, 0)],
        ):
            self.rejected(rows)

    def test_mapping_failure_has_no_config_or_command(self):
        for mask in (0, 1, 2):
            rows = [(470, 1, 1), (472, mask, 0), (471, 5, 0), (479, mask, 0)]
            self.accepted(rows)
            self.rejected(rows[:-1] + [(479, 3, 0)])
        self.rejected([(470, 1, 1), (472, 3, 0), (471, 5, 0), (479, 3, 0)])

    def test_config_gate_requires_ten_u32_words_and_real_mismatch(self):
        prefix = core()[:12]
        self.rejected(prefix + [(471, 6, 0), (479, 3, 0)])
        for index in range(2, 12):
            rows = list(prefix)
            code, pa, value = rows[index]
            rows[index] = (code, pa, value ^ 1)
            self.accepted(rows + [(471, 6, 0), (479, 3, 0)])
            self.rejected(rows + EVENTS[:2] + [(471, 6, 0), (479, 3, 0)])

    def test_each_deletion_and_duplicate_is_incomplete(self):
        rows = core()
        for index in range(len(rows)):
            with self.subTest(index=index):
                self.rejected(rows[:index] + rows[index + 1:])
                self.rejected(rows[:index] + [rows[index]] + rows[index:])

    def test_every_neighbor_swap_is_rejected(self):
        rows = core()
        for index in range(len(rows) - 1):
            changed = list(rows)
            changed[index:index + 2] = reversed(changed[index:index + 2])
            with self.subTest(index=index):
                self.rejected(changed)

    def test_every_record_padding_is_checked(self):
        rows = records(core())
        for index in range(len(rows)):
            changed = list(rows)
            code, _pad, a, b = changed[index]
            changed[index] = (code, 1, a, b)
            text = '\n'.join(marks.decode_pmif_probe(changed))
            self.assertIn('nonzero probe record padding', text)
            self.assertNotIn('raw handshake OBSERVED', text)

    def test_abi_mode_mapping_and_cleanup_are_not_permissive(self):
        for index, replacement in (
            (0, (470, 2, 1)), (0, (470, 1 << 32, 1)),
            (0, (470, 1, 0)), (0, (470, 1, 1 << 32)),
            (1, (472, 3, 1)), (1, (472, 7, 0)),
            (-1, (479, 2, 0)), (-1, (479, 3, 1)),
        ):
            rows = core(); rows[index] = replacement
            self.rejected(rows)

    def test_each_config_address_and_value_is_exact(self):
        for index in range(2, 12):
            code, pa, value = core()[index]
            for replacement in ((code, pa | 1 << 32, value),
                                (code, pa ^ 4, value),
                                (code, pa, value ^ 1),
                                (code, pa, value | 1 << 32)):
                rows = core(); rows[index] = replacement
                self.rejected(rows)

    def test_only_exact_acc_clear_writes_are_allowed(self):
        for index in (12, 13, 16, 17):
            code, pa, value = core()[index]
            for replacement in ((code, pa ^ 4, value), (code, pa, value ^ 1),
                                (code, pa | 1 << 32, value),
                                (code, pa, value | 1 << 32)):
                rows = core(); rows[index] = replacement
                self.rejected(rows)
        rows = core()
        rows[12:14] = [(474, 0x1c015880, 0xe90007f4),
                       (475, 0x1c015880, 0xe90007f4)]
        self.rejected(rows)  # PMIC write bit must never pass.

    def test_data_address_reserved_field_and_width_are_checked(self):
        for index, replacement in (
            (14, (476, 0x1c015894, 1)),
            (14, (476, 0x1c015894 | 1 << 32, 0)),
            (15, (477, 0x1c015894, 1 << 32)),
            (15, (477, 0x1c015898, 1)),
        ):
            rows = core(); rows[index] = replacement
            self.rejected(rows)

    def test_report_types_width_result_and_failed_pa_are_checked(self):
        for subtype, value in ((0, 0), (0, 2), (0, 0xfffffff8),
                               (1, 1 << 27), (2, 1 << 32),
                               (3, 1 << 32), (4, 1 << 32),
                               (6, 1 << 32), (7, 0x1c015884)):
            rows = core(); rows[-9 + subtype] = (478, subtype, value)
            self.rejected(rows)
        rows = core(); rows[-9] = (478, 8, 1)
        self.rejected(rows)

    def test_each_full_success_flag_is_required(self):
        for bit in range(27):
            with self.subTest(bit=bit):
                self.rejected(core(flag_word=0x7ffffff ^ 1 << bit))
        for slot in range(6):
            for invalid in (1, 2, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14):
                full = (0x7ffffff & ~(15 << (slot * 4))) | invalid << (slot * 4)
                self.rejected(core(flag_word=full))

    def test_observed_rejects_bad_initial_response_final_status(self):
        for status in (0, 0x844d, 0x48441, 0x28441, 0x8c41, 0x8421, 0x8451, 0x8401, 0x8041):
            self.rejected(core(initial=status))
            self.rejected(core(final=status))
        for status in (0, 0x8441, 0x6844d, 0x2844c):
            self.rejected(core(response=status))

    def test_poll_counts_and_error_ledger_contradictions_fail(self):
        for kwargs in ({'wait': 0}, {'wait': 257}, {'final_polls': 0},
                       {'final_polls': 257}, {'rawerror': -2},
                       {'failed': 0x1c0158a8}):
            self.rejected(core(**kwargs))

    def test_initial_refusal_is_consumed_without_command(self):
        rows = core(result=-6, event_count=0, flag_word=flags(initial=15),
                    initial=0x2844d, response=0, final=0,
                    wait=0, final_polls=0, failed=0x1c0158a8)
        text = self.accepted(rows)
        self.assertIn('attempt consumed', text)
        self.assertNotIn('RDATA callback word', text)
        self.rejected(core(result=-6, event_count=0, flag_word=flags(initial=15),
                           response=0, final=0, wait=0, final_polls=0,
                           failed=0x1c0158a8))

    def test_response_error_and_poll_timeout_have_no_data_or_clear(self):
        common = dict(event_count=2, flag_word=flags(initial=15, response=15, acc=15),
                      final=0, final_polls=0, failed=0x1c0158a8)
        self.accepted(core(result=-7, response=0x6844d, **common))
        self.accepted(core(result=-5, response=0x8441, wait=256, **common))
        self.rejected(core(result=-7, response=0x2844d, **common))

    def test_late_rdata_is_raw_even_when_callback_returned(self):
        rows = core(result=-5, event_count=4,
                    flag_word=flags(initial=15, response=15, data=7, acc=15),
                    final=0, final_polls=0, failed=0x1c015894)
        text = self.accepted(rows)
        self.assertIn('low_byte=0x01, timely=0; UNVALIDATED', text)
        self.assertNotIn('raw handshake OBSERVED', text)
        # A late callback cannot justify a normal clear or final polls.
        self.rejected(core(result=-5,
                           flag_word=flags(initial=15, response=15, final=15,
                                           data=7, acc=15, clear=15),
                           failed=0x1c015894))

    def test_clock_callback_error_before_io_is_recorded(self):
        rows = core(result=-3, event_count=0, flag_word=flags(time=False),
                    initial=0, response=0, final=0, wait=0, final_polls=0,
                    rawerror=-99)
        text = self.accepted(rows)
        self.assertIn('callback_error=-99', text)
        self.assertNotIn('RDATA callback word', text)

    def test_reused_return_never_replaces_the_consumed_session_result(self):
        self.rejected(core(result=-2, event_count=0, flag_word=flags(time=False),
                           initial=0, response=0, final=0, wait=0, final_polls=0))
        self.rejected(core(result=-2, flag_word=0x3ffffff))

    def test_argument_refusal_requires_no_clock_io_or_failed_address(self):
        common = dict(result=-1, event_count=0, flag_word=flags(time=False),
                      initial=0, response=0, final=0, wait=0, final_polls=0)
        self.accepted(core(**common))
        for changes in ({'flag_word': flags()}, {'failed': 0x1c0158a8},
                        {'wait': 1}, {'final_polls': 1},
                        {'flag_word': flags(initial=3)},
                        {'event_count': 2, 'flag_word': flags(initial=15, acc=3),
                         'initial': 0x8441}):
            self.rejected(core(**(common | changes)))

    def test_timely_writes_require_the_following_poll_attempt(self):
        self.rejected(core(result=-5, event_count=2,
                           flag_word=flags(initial=15, acc=15), response=0, final=0,
                           wait=0, final_polls=0, failed=0x1c0158a8))
        self.rejected(core(result=-5,
                           flag_word=flags(initial=15, response=15, data=15,
                                           acc=15, clear=15),
                           final=0, final_polls=0, failed=0x1c0158a8))

    def test_complete_healthy_handshake_cannot_be_a_negative_result(self):
        for result in (-3, -4, -5, -6, -7):
            self.rejected(core(result=result, flag_word=0x3ffffff,
                               rawerror=-71 if result == -3 else 0,
                               failed=0x1c0158a8))

    def test_protocol_error_requires_status_failed_address(self):
        common = dict(result=-7, event_count=2,
                      flag_word=flags(initial=15, response=15, acc=15),
                      response=0x6844d, final=0, final_polls=0)
        self.accepted(core(**common, failed=0x1c0158a8))
        for address in (0, 0x1c015880, 0x1c015894, 0x1c0158a4):
            self.rejected(core(**common, failed=address))


if __name__ == '__main__':
    unittest.main()
