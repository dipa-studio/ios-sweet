"""Independent adversarial fixtures for the fixed six-target raw survey ABI."""
import importlib.util
from pathlib import Path
import struct
import unittest


spec = importlib.util.spec_from_file_location(
    'survey_marks', Path(__file__).resolve().parents[1] / 'sweet-marks.py')
marks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(marks)

# Literal protocol fixtures; do not obtain targets or values from the decoder.
TARGETS = (0x1bcd, 0x1f2c, 0x1bd1, 0x1d07, 0x1b3f, 0x1d0b)
BASELINE = ((0x1c015000, 1), (0x1c015024, 0x1fbfff),
            (0x1c015150, 0x1ebfff), (0x1c0153b8, 1),
            (0x1c0158a8, 0x8441), (0x1c801004, 0),
            (0x1c801008, 0), (0x1c801010, 1),
            (0x1c8010fc, 0x100018), (0x1c0159b0, 0xfdffffff))


def flags(initial=0, response=0, final=0, data=0, acc=0, clear=0):
    return (0x3000000 | initial | response << 4 | final << 8 |
            data << 12 | acc << 16 | clear << 20)


def prefix():
    return [(480, 1, 1), (482, 3, 0)] + [(483, pa, v) for pa, v in BASELINE]


def item(index, result=1, flag_word=0x7ffffff, event_count=6,
         initial=0x8441, response=0x2844d, final=0x8441,
         wait=1, final_polls=1, error=0, failed=0, word=None):
    command = (0xc4001bcd, 0xc4001f2c, 0xc4001bd1,
               0xc4001d07, 0xc4001b3f, 0xc4001d0b)[index]
    events = [(485, 0x1c015880, command), (486, 0x1c015880, command),
              (487, 0x1c015894, 0),
              (488, 0x1c015894, 0xaabbcc00 + index if word is None else word),
              (485, 0x1c0158a4, 1), (486, 0x1c0158a4, 1)]
    values = [result & 0xffffffff, flag_word, initial, response, final,
              wait << 32 | final_polls, error & 0xffffffff, failed]
    return ([(484, index, TARGETS[index])] + events[:event_count] +
            [(489, index << 8 | sub, v) for sub, v in enumerate(values)])


def terminal(completed=6, result=1, attempted=6, index=-1, stage=9,
             error=0, failed=0):
    return [(490, completed << 32 | result & 0xffffffff, attempted),
            (492, 0, (index & 0xffffffff) << 32 | stage),
            (492, 1, error & 0xffffffff), (492, 2, failed), (491, 3, 0)]


def survey():
    return prefix() + [row for i in range(6) for row in item(i)] + terminal()


def failed_item(index, stage):
    common = dict(result=-5, event_count=0, flag_word=flags(),
                  initial=0, response=0, final=0, wait=0, final_polls=0)
    if stage == 1:
        failed = 0
    elif stage == 2:
        common.update(initial=0x8441, flag_word=flags(initial=7))
        failed = 0x1c0158a8
    elif stage == 3:
        common.update(initial=0x8441, flag_word=flags(initial=15, acc=7), event_count=2)
        failed = 0x1c015880
    elif stage == 4:
        common.update(initial=0x8441, response=0x8443, wait=256, event_count=2,
                      flag_word=flags(initial=15, response=15, acc=15))
        failed = 0x1c0158a8
    else:
        common.update(initial=0x8441, response=0x2844d, wait=1,
                      flag_word=flags(initial=15, response=15, data=7, acc=15),
                      event_count=4)
        if stage == 5:
            failed = 0x1c015894
        elif stage == 6:
            common.update(flag_word=flags(initial=15, response=15, data=15, acc=15, clear=7),
                          event_count=6)
            failed = 0x1c0158a4
        else:
            common.update(flag_word=flags(initial=15, response=15, final=7, data=15,
                                          acc=15, clear=15),
                          event_count=6, final=0x8441, final_polls=1)
            failed = 0x1c0158a8
    return item(index, failed=failed, **common), failed


def stopped(index, stage):
    last, failed = failed_item(index, stage)
    return (prefix() + [r for i in range(index) for r in item(i)] + last +
            terminal(index, -5, index + 1, index, stage, failed=failed))


def records(rows):
    return [(code, 0, a, b) for code, a, b in rows]


def block(rows):
    data = bytearray(4096)
    struct.pack_into('<8sII', data, 0, b'SWEETMRK', 1, len(rows))
    for i, row in enumerate(records(rows)):
        struct.pack_into('<IIQQ', data, 16 + 24 * i, *row)
    return data


class PMIFSurveyMarksTests(unittest.TestCase):
    def decode(self, rows):
        return '\n'.join(marks.decode_pmif_survey(records(rows)))

    def accepted(self, rows, observed=False):
        text = self.decode(rows)
        self.assertNotIn('incomplete/unverified', text)
        self.assertEqual('raw sequence OBSERVED' in text, observed)
        self.assertTrue(all('UNVALIDATED' in line for line in text.splitlines()))
        return text

    def rejected(self, rows):
        text = self.decode(rows)
        self.assertIn('PMIF survey incomplete/unverified:', text)
        self.assertNotIn('raw sequence OBSERVED', text)
        self.assertIn('UNVALIDATED', text)
        return text

    def test_absence_preserves_old_decoder_and_unrelated_codes(self):
        self.assertEqual(marks.decode_pmif_survey([]), [])
        self.assertNotIn('PMIF survey', marks.decode(block([(99, 0x2608, 0)])))
        self.assertEqual(marks.decode_pmif_survey(records([(470, 1, 1), (479, 0, 0)])), [])
        rows = [(999, 7, 8)] + survey()[:12] + [(493, 2, 3)] + survey()[12:]
        self.accepted(rows, observed=True)

    def test_complete107_records_are_raw_observations_only(self):
        self.assertEqual(len(survey()), 107)
        text = self.accepted(survey(), observed=True)
        for i, target in enumerate(TARGETS):
            self.assertIn(f'item[{i}] SID4:0x{target:04x}', text)
            self.assertIn(f'raw RDATA callback word=0xaabbcc0{i}', text)
        self.assertIn('completed=6/6, attempted=6', text)
        self.assertIn('not valid PMIC data, voltage, frequency or radio readiness', text)
        self.assertIn('raw sequence OBSERVED', marks.decode(block(survey())))

    def test_raw_words_including_zero_and_ff_are_not_rail_state(self):
        for word in (0, 0xff, 0xffffffff, 0x80000000):
            rows = prefix() + item(0, word=word) + [r for i in range(1, 6) for r in item(i)] + terminal()
            text = self.accepted(rows, observed=True)
            self.assertIn(f'raw RDATA callback word=0x{word:08x}', text)
            self.assertIn(f'low_byte=0x{word & 255:02x}, timely=1; UNVALIDATED', text)

    def test_exact_early_gates_including_old_probe_conflict(self):
        for reason in (1, 2, 3, 4, 7):
            mode = 2 if reason == 1 else 1
            rows = [(480, 1, mode), (481, reason, 0), (491, 0, 0)]
            self.accepted(rows)
            self.rejected(rows[:-1] + [(491, 3, 0)])
        for rows in ([(480, 1, 0), (481, 1, 0), (491, 0, 0)],
                     [(480, 1, 1), (481, 1, 0), (491, 0, 0)],
                     [(480, 1, 2), (481, 7, 0), (491, 0, 0)],
                     [(480, 1, 1), (481, 8, 0), (491, 0, 0)],
                     [(480, 1, 1), (481, 3, 1), (491, 0, 0)]):
            self.rejected(rows)

    def test_partial_mapping_failure_has_no_target_or_session(self):
        for mask in (0, 1, 2):
            rows = [(480, 1, 1), (482, mask, 0), (481, 5, 0), (491, mask, 0)]
            self.accepted(rows)
            self.rejected(rows[:-1] + [(491, 3, 0)])
            self.rejected(rows[:-1] + terminal())
        self.rejected([(480, 1, 1), (482, 3, 0), (481, 5, 0), (491, 3, 0)])

    def test_config_gate_needs_exact_ten_addresses_and_real_mismatch(self):
        self.rejected(prefix() + [(481, 6, 0), (491, 3, 0)])
        for i in range(2, 12):
            rows = prefix(); code, pa, word = rows[i]
            rows[i] = (code, pa, word ^ 1)
            self.accepted(rows + [(481, 6, 0), (491, 3, 0)])
            rows[i] = (code, pa, 1 << 32)
            self.rejected(rows + [(481, 6, 0), (491, 3, 0)])

    def test_every_deletion_duplicate_and_truncated_prefix_is_incomplete(self):
        rows = survey()
        for i in range(len(rows)):
            with self.subTest(index=i):
                self.rejected(rows[:i] + rows[i + 1:])
                self.rejected(rows[:i] + [rows[i]] + rows[i:])
                if i:
                    self.rejected(rows[:i])

    def test_each_neighbor_swap_is_incomplete(self):
        rows = survey()
        for i in range(len(rows) - 1):
            changed = list(rows); changed[i:i + 2] = reversed(changed[i:i + 2])
            self.rejected(changed)

    def test_every_record_padding_is_zero(self):
        rows = records(survey())
        for i, (code, pad, a, b) in enumerate(rows):
            changed = list(rows); changed[i] = (code, 1, a, b)
            text = '\n'.join(marks.decode_pmif_survey(changed))
            self.assertIn('nonzero survey record padding', text)
            self.assertNotIn('raw sequence OBSERVED', text)

    def test_abi_mode_mapping_and_cleanup_fields_are_exact(self):
        for i, replacement in ((0, (480, 2, 1)), (0, (480, 1 << 32, 1)),
                               (0, (480, 1, 0)), (0, (480, 1, 1 << 32)),
                               (1, (482, 7, 0)), (1, (482, 3, 1)),
                               (-1, (491, 2, 0)), (-1, (491, 3, 1))):
            rows = survey(); rows[i] = replacement; self.rejected(rows)

    def test_every_config_value_address_and_width_is_exact(self):
        for i in range(2, 12):
            code, pa, v = survey()[i]
            for row in ((code, pa ^ 4, v), (code, pa | 1 << 32, v),
                        (code, pa, v ^ 1), (code, pa, v | 1 << 32)):
                rows = survey(); rows[i] = row; self.rejected(rows)

    def test_all_target_indices_addresses_sids_and_commands_are_fixed(self):
        for i in range(6):
            start = 12 + 15 * i
            for row in ((484, i ^ 1, TARGETS[i]), (484, i, TARGETS[i] ^ 1),
                        (484, i, TARGETS[i] | 1 << 16), (484, i | 1 << 32, TARGETS[i])):
                rows = survey(); rows[start] = row; self.rejected(rows)
            for delta in (1, 2):
                code, pa, command = survey()[start + delta]
                for v in (command ^ 1, command ^ 1 << 24, command | 1 << 29, command | 1 << 32):
                    rows = survey(); rows[start + delta] = (code, pa, v); self.rejected(rows)

    def test_callback_addresses_widths_clear_and_data_reserved_are_exact(self):
        for offset in range(1, 7):
            code, pa, v = survey()[12 + offset]
            for row in ((code, pa ^ 4, v), (code, pa | 1 << 32, v),
                        (code, pa, 1 << 32)):
                rows = survey(); rows[12 + offset] = row; self.rejected(rows)
        for offset, value in ((3, 1), (5, 0), (6, 2)):
            rows = survey(); code, pa, old = rows[12 + offset]
            rows[12 + offset] = (code, pa, value); self.rejected(rows)

    def test_report_index_subtypes_result_scalar_width_and_failed_pa(self):
        for target in range(6):
            start = 19 + target * 15
            for sub in range(8):
                rows = survey(); code, key, value = rows[start + sub]
                rows[start + sub] = (code, key ^ 0x100, value); self.rejected(rows)
            for sub, value in ((0, 0), (0, 2), (0, 0xffffffff), (0, 0xfffffffe),
                               (1, 1 << 27), (2, 1 << 32), (3, 1 << 32),
                               (4, 1 << 32), (6, 1 << 32), (7, 0x1c015884)):
                rows = survey(); rows[start + sub] = (489, target << 8 | sub, value)
                self.rejected(rows)

    def test_every_observed_flag_is_required_in_every_item(self):
        for target in range(6):
            for bit in range(27):
                rows = survey(); rows[20 + target * 15] = (489, target << 8 | 1, 0x7ffffff ^ 1 << bit)
                self.rejected(rows)

    def test_observed_requires_healthy_initial_final_and_fsm6_response(self):
        for sub in (2, 4):
            for status in (0, 0x844d, 0x48441, 0x28441, 0x8c41, 0x8461, 0x8451, 0x8041):
                rows = survey(); rows[19 + sub] = (489, sub, status); self.rejected(rows)
        for status in (0, 0x8441, 0x6844d, 0x2844c):
            rows = survey(); rows[22] = (489, 3, status); self.rejected(rows)

    def test_item_poll_error_and_failed_address_contradictions(self):
        for sub, value in ((5, 0), (5, 257 << 32 | 1), (5, 1 << 32 | 257),
                           (5, 1 << 32), (6, 0xffffffff), (7, 0x1c0158a8)):
            rows = survey(); rows[19 + sub] = (489, sub, value); self.rejected(rows)

    def test_session_counts_result_stage_index_error_and_width_are_strict(self):
        for offset, row in ((-5, (490, 5 << 32 | 1, 6)), (-5, (490, 6 << 32 | 1, 5)),
                            (-5, (490, 6 << 32 | 1, 7)), (-5, (490, 7 << 32 | 1, 6)),
                            (-5, (490, 6 << 32, 6)), (-5, (490, 6 << 32 | 0xfffffffe, 6)),
                            (-5, (490, 1 << 64, 6)), (-4, (492, 0, 0xffffffff0000000a)),
                            (-4, (492, 0, 9)), (-4, (492, 0, 1 << 64)),
                            (-3, (492, 1, 1)), (-3, (492, 1, 1 << 32)),
                            (-2, (492, 2, 0x1c0158a8)), (-2, (492, 2, 0x1c015884))):
            rows = survey(); rows[offset] = row; self.rejected(rows)

    def test_every_failed_item_stage_at_every_prefix_can_stop(self):
        for i in range(6):
            for stage in range(1, 8):
                text = self.accepted(stopped(i, stage))
                self.assertIn(f'completed={i}/6, attempted={i + 1}', text)
                self.assertIn('stopped; boot attempt consumed', text)

    def test_success_prefix_can_stop_at_next_begin_clock_without_target(self):
        for n in range(6):
            rows = prefix() + [r for i in range(n) for r in item(i)] + terminal(n, -5, n, n, 1)
            self.accepted(rows)
            rows[-4] = (492, 0, (n + 1) << 32 | 1); self.rejected(rows)

    def test_observed_item_can_be_followed_by_end_postclock_failure(self):
        for n in range(1, 7):
            rows = prefix() + [r for i in range(n) for r in item(i)] + terminal(n, -5, n, n - 1, 8)
            text = self.accepted(rows)
            self.assertIn(f'completed={n}/6', text)
            self.assertNotIn('raw sequence OBSERVED', text)

    def test_end_callback_error_is_whole_error_not_item_error(self):
        rows = prefix() + item(0) + terminal(1, -3, 1, 0, 8, error=-71)
        self.accepted(rows)
        rows[-3] = (492, 1, 0); self.rejected(rows)

    def test_setup_failures_have_no_target_and_only_setup_metadata(self):
        for result, error in ((-1, 0), (-3, -71), (-4, 0)):
            rows = prefix() + terminal(0, result, 0, -1, 0, error)
            self.accepted(rows)
        self.rejected(prefix() + terminal(0, -5, 0, -1, 0))
        self.rejected(prefix() + terminal(0, -6, 0, -1, 0, failed=0x1c0158a8))
        self.rejected(prefix() + terminal(0, 1, 0, -1, 9))

    def test_failed_target_is_last_without_later_target_or_fake_success(self):
        for i in range(5):
            rows = stopped(i, 4)
            self.rejected(rows[:-5] + item(i + 1) + terminal(i + 1, -5, i + 2, i, 4, failed=0x1c0158a8))
            self.rejected(rows[:-5] + terminal(i + 1, -5, i + 1, i, 4, failed=0x1c0158a8))
        self.rejected(prefix() + item(0) + terminal(0, -5, 1, 0, 8))

    def test_failed_item_and_whole_stage_result_error_pa_must_agree(self):
        for i in range(6):
            rows = stopped(i, 5)
            for offset, row in ((-5, (490, i << 32 | 0xfffffffc, i + 1)),
                                (-4, (492, 0, i << 32 | 6)),
                                (-4, (492, 0, (i ^ 1) << 32 | 5)),
                                (-3, (492, 1, 0xffffffb9)),
                                (-2, (492, 2, 0x1c015880))):
                changed = list(rows); changed[offset] = row; self.rejected(changed)

    def test_initial_protocol_and_late_data_failures_remain_raw(self):
        cases = [
            (2, item(0, -6, flags(initial=15), 0, initial=0x2844d, response=0,
                     final=0, wait=0, final_polls=0, failed=0x1c0158a8), -6, 0x1c0158a8),
            (4, item(0, -7, flags(initial=15, response=15, acc=15), 2,
                     response=0x6844d, final=0, final_polls=0, failed=0x1c0158a8), -7, 0x1c0158a8),
            (7, item(0, -7, flags(initial=15, response=15, final=15, data=15, acc=15, clear=15),
                     final=0x28441, failed=0x1c0158a8), -7, 0x1c0158a8),
        ]
        for stage, rows, result, failed in cases:
            self.accepted(prefix() + rows + terminal(0, result, 1, 0, stage, failed=failed))
        text = self.accepted(stopped(0, 5))
        self.assertIn('low_byte=0x00, timely=0; UNVALIDATED', text)

    def test_clock_or_io_failures_before_and_after_initial_are_retained(self):
        for slot, result, error in ((0, -3, -71), (3, -3, -71), (7, -4, 0)):
            last = item(0, result, flags(initial=slot), 0, initial=0x8441 if slot == 7 else 0,
                        response=0, final=0, wait=0, final_polls=0, error=error, failed=0x1c0158a8)
            self.accepted(prefix() + last + terminal(0, result, 1, 0, 2, error, 0x1c0158a8))

    def test_begin_callback_failure_has_consumed_item_but_no_bus_io(self):
        for result, error in ((-3, -71), (-4, 0), (-5, 0)):
            last = item(0, result, flags(), 0, initial=0, response=0, final=0,
                        wait=0, final_polls=0, error=error)
            self.accepted(prefix() + last + terminal(0, result, 1, 0, 1, error))

    def test_protocol_status_cannot_be_disguised_as_timeout(self):
        for status in (0x6844d, 0x2844c):
            last = item(0, -5, flags(initial=15, response=15, acc=15), 2,
                        response=status, final=0, final_polls=0, failed=0x1c0158a8)
            self.rejected(prefix() + last + terminal(0, -5, 1, 0, 4, failed=0x1c0158a8))
        for status in (0x28441, 0x48441, 0x8440, 0x8041):
            last = item(0, -5, 0x3ffffff, final=status, failed=0x1c0158a8)
            self.rejected(prefix() + last + terminal(0, -5, 1, 0, 7, failed=0x1c0158a8))

    def test_same_sta_address_does_not_allow_wrong_failed_phase(self):
        for source, wrong in ((2, 4), (4, 2), (7, 4), (4, 7)):
            rows = stopped(0, source); rows[-4] = (492, 0, wrong)
            self.rejected(rows)

    def test_matching_write_opcode_mutation_is_not_a_read(self):
        rows = survey()
        rows[13:15] = [(485, 0x1c015880, 0xe4001bcd),
                       (486, 0x1c015880, 0xe4001bcd)]
        self.rejected(rows)

    def test_pre_or_end_stage_cannot_claim_transaction_address(self):
        for stage, n, index in ((1, 0, 0), (8, 1, 0)):
            body = prefix() + [r for i in range(n) for r in item(i)]
            for pa in (0x1c0158a8, 0x1c015880, 0x1c015894, 0x1c0158a4):
                self.rejected(body + terminal(n, -5, n, index, stage, failed=pa))

    def test_full_ap_rc_and107_survey_records_fit_one_block(self):
        rows = [(10, 0, 0)] * 53 + [(99, 0x2609, 0)] + survey()
        self.assertEqual(len(rows), 161)
        text = marks.decode(block(rows))
        self.assertIn('kernel build ID 0x2609', text)
        self.assertIn('raw sequence OBSERVED', text)
        full = [(10, 0, 0)] * 9 + rows
        self.assertEqual(16 + 24 * len(full), 4096)
        self.assertIn('raw sequence OBSERVED', marks.decode(block(full)))
        data = block(full)
        struct.pack_into('<I', data, 12, 171)
        with self.assertRaisesRegex(ValueError, 'bad count 171'):
            marks.decode(data)



if __name__ == '__main__':
    unittest.main()
