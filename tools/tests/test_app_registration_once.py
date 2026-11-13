"""Run the real native one-shot adapter against a compiled fake child.

Compile-time temporary paths, delay and UID overrides keep installed files and
devices outside the test. No LaunchServices API or real helper is invoked.
"""
from pathlib import Path
import errno
import json
import os
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
FAKE = r'''
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "--register")) return 91;
    int fd = open(COUNT_PATH, O_WRONLY | O_CREAT | O_APPEND, 0600);
    if (fd < 0 || write(fd,"called\n",7) != 7 || close(fd)) return 92;
    puts("{\"fake_helper\":true,\"argument\":\"--register\"}");
    fputs("helper-stderr\n",stderr);
    return 0;
}
'''


class AppRegistrationOnceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='sweet-app-once-')
        self.folder = Path(self.temporary.name)
        self.marker = self.folder/'attempted'
        self.output = self.folder/'result.json'
        self.errors = self.folder/'result.stderr'
        self.count = self.folder/'calls'
        self.helper = self.folder/'fake-helper'
        self.binary = self.folder/'once'
        self.environment = os.environ.copy()
        self.environment['ASAN_OPTIONS'] = 'detect_leaks=0'
        self.environment['UBSAN_OPTIONS'] = 'halt_on_error=1'

    def tearDown(self):
        self.temporary.cleanup()

    def compile(self, delay=0, real_uid=None, effective_uid=None, marker=None, helper=True):
        command = ['/usr/bin/xcrun', '--sdk', 'macosx', 'clang', '-std=c11',
                   '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined']
        if helper:
            source = self.folder/'fake.c'
            source.write_text(FAKE)
            result = subprocess.run(command+['-DCOUNT_PATH='+json.dumps(str(self.count)),
                str(source), '-o', str(self.helper)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        definitions = {
            'SAG_DELAY_SECONDS': str(delay), 'SAG_REQUIRED_UID': str(os.getuid()),
            'SAG_MARKER_PATH': json.dumps(str(marker or self.marker)),
            'SAG_JSON_PATH': json.dumps(str(self.output)),
            'SAG_STDERR_PATH': json.dumps(str(self.errors)),
            'SAG_HELPER_PATH': json.dumps(str(self.helper)),
        }
        if real_uid is not None: definitions['SAG_TEST_REAL_UID'] = str(real_uid)
        if effective_uid is not None: definitions['SAG_TEST_EFFECTIVE_UID'] = str(effective_uid)
        result = subprocess.run(command+['-D'+key+'='+value for key, value in definitions.items()]+
            [str(ROOT/'userland/app-registration/once.c'), '-o', str(self.binary)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def run_once(self, expected=0, **kwargs):
        result = subprocess.run([str(self.binary)], env=self.environment,
            capture_output=True, timeout=10, **kwargs)
        self.assertEqual(result.returncode, expected, result.stdout+result.stderr)
        self.assertNotIn(b'ERROR: AddressSanitizer', result.stderr)
        self.assertNotIn(b'runtime error:', result.stderr)
        return result

    def test_exact_child_and_logs_then_existing_marker_preserves_everything(self):
        self.compile()
        self.run_once()
        self.assertEqual(self.count.read_bytes(), b'called\n')
        self.assertEqual(json.loads(self.output.read_text()), {'fake_helper': True, 'argument': '--register'})
        self.assertEqual(self.errors.read_bytes(), b'helper-stderr\n')
        paths = [self.marker, self.output, self.errors, self.count]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}
        self.run_once()
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths})
        for path in [self.marker, self.output, self.errors]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_existing_marker_symlink_never_follows_or_executes(self):
        self.compile()
        target = self.folder/'unrelated'
        target.write_bytes(b'keep')
        self.marker.symlink_to(target)
        self.run_once()
        self.assertEqual(target.read_bytes(), b'keep')
        self.assertFalse(self.count.exists())
        self.assertFalse(self.output.exists())
        self.assertFalse(self.errors.exists())

    def test_existing_json_file_or_symlink_is_not_overwritten(self):
        self.compile()
        self.output.write_bytes(b'keep')
        self.run_once(75)
        self.assertEqual(self.output.read_bytes(), b'keep')
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.count.exists())
        self.marker.unlink(); self.output.unlink()
        target = self.folder/'unrelated'
        target.write_bytes(b'keep-target')
        self.output.symlink_to(target)
        self.run_once(75)
        self.assertEqual(target.read_bytes(), b'keep-target')
        self.assertFalse(self.count.exists())

    def test_existing_stderr_refuses_child_and_records_precise_json(self):
        self.compile()
        self.errors.write_bytes(b'keep-stderr')
        self.run_once(75)
        self.assertEqual(self.errors.read_bytes(), b'keep-stderr')
        self.assertEqual(json.loads(self.output.read_text()),
            {'launcher_error': 'stderr_open_failed', 'errno': errno.EEXIST})
        self.assertFalse(self.count.exists())

    def test_marker_failure_is_nonzero_without_starting_child(self):
        self.compile(marker=self.folder/'missing-parent'/'attempted')
        result = self.run_once(75)
        self.assertIn(b'marker_create_failed', result.stderr)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.count.exists())

    def test_real_and_effective_uid_must_both_match_before_filesystem_writes(self):
        for key in ['real_uid', 'effective_uid']:
            with self.subTest(key=key):
                self.compile(**{key: os.getuid()+1})
                self.run_once(77)
                self.assertFalse(self.marker.exists())
                self.assertFalse(self.output.exists())
                self.assertFalse(self.count.exists())

    def test_missing_exec_records_failure_and_marker_prevents_retry(self):
        self.compile(helper=False)
        self.run_once(127)
        self.assertEqual(json.loads(self.output.read_text()),
            {'launcher_error': 'exec_failed', 'errno': errno.ENOENT})
        before = self.output.read_bytes(), self.errors.read_bytes()
        self.run_once()
        self.assertEqual(before, (self.output.read_bytes(), self.errors.read_bytes()))
        self.assertFalse(self.count.exists())

    def test_concurrent_launchers_execute_at_most_one_child(self):
        self.compile()
        first = subprocess.Popen([str(self.binary)], env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        second = subprocess.Popen([str(self.binary)], env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for child in [first, second]:
            stdout, stderr = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, stdout+stderr)
        self.assertEqual(self.count.read_bytes(), b'called\n')

    def test_delay_precedes_marker_and_child(self):
        self.compile(delay=1)
        started = time.monotonic()
        child = subprocess.Popen([str(self.binary)], env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(.15)
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.count.exists())
        stdout, stderr = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, stdout+stderr)
        self.assertGreaterEqual(time.monotonic()-started, .9)
        self.assertEqual(self.count.read_bytes(), b'called\n')

    def test_closed_standard_fds_do_not_close_redirected_helper_logs(self):
        self.compile()
        def close_standard_output():
            os.close(1); os.close(2)
        self.run_once(preexec_fn=close_standard_output)
        self.assertTrue(json.loads(self.output.read_text())['fake_helper'])
        self.assertEqual(self.errors.read_bytes(), b'helper-stderr\n')


if __name__ == '__main__':
    unittest.main()
