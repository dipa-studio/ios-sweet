#!/usr/bin/env python3
"""Build the fixed-target iOS LaunchServices diagnostic; never runs or installs it."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path,
                        default=ROOT/'research/matisse/20261109-resident-gpu/gpu-perf2523-audit/app-registration')
    parser.add_argument('--developer', type=Path, default=Path(os.environ.get(
        'DEVELOPER_DIR', '/Users/xiaohuasheng/Downloads/Xcode.app/Contents/Developer')))
    args = parser.parse_args()
    developer = args.developer.resolve()
    sdk = developer/'Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk'
    compiler = developer/'Toolchains/XcodeDefault.xctoolchain/usr/bin/clang'
    if not sdk.is_dir() or not compiler.is_file():
        parser.error('Xcode clang and iPhoneOS SDK are required')
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = ROOT/'userland/app-registration/main.m'
    once_source = ROOT/'userland/app-registration/once.c'
    binary = output/'app-registration'
    once_binary = output/'app-registration-once'
    command = [str(compiler), '-target', 'arm64-apple-ios16.0', '-isysroot', str(sdk),
               '-fobjc-arc', '-O2', '-Wall', '-Wextra', '-Werror', '-framework', 'Foundation',
               str(source), '-o', str(binary)]
    result = subprocess.run(command, capture_output=True, text=True)
    (output/'build.log').write_text(shlex.join(command)+'\n'+result.stdout+result.stderr)
    if result.returncode:
        raise SystemExit(result.stderr)
    once_command = [str(compiler), '-target', 'arm64-apple-ios16.0', '-isysroot', str(sdk),
                    '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(once_source), '-o', str(once_binary)]
    once_result = subprocess.run(once_command, capture_output=True, text=True)
    with (output/'build.log').open('a') as log:
        log.write('\n'+shlex.join(once_command)+'\n'+once_result.stdout+once_result.stderr)
    if once_result.returncode:
        raise SystemExit(once_result.stderr)
    def run(command):
        return subprocess.check_output(command, text=True, stderr=subprocess.STDOUT)
    run(['/usr/bin/codesign', '--force', '--sign', '-', str(binary)])
    run(['/usr/bin/codesign', '--verify', '--strict', str(binary)])
    run(['/usr/bin/codesign', '--force', '--sign', '-', str(once_binary)])
    run(['/usr/bin/codesign', '--verify', '--strict', str(once_binary)])
    architecture = run(['/usr/bin/lipo', '-archs', str(binary)]).strip()
    once_architecture = run(['/usr/bin/lipo', '-archs', str(once_binary)]).strip()
    if architecture != 'arm64' or once_architecture != 'arm64':
        raise SystemExit('Expected arm64, got '+architecture)
    linked = run(['/usr/bin/otool', '-L', str(binary)])
    once_linked = run(['/usr/bin/otool', '-L', str(once_binary)])
    (output/'verify.log').write_text('codesign --verify --strict: passed\n'+linked+
                                     '\napp-registration-once:\n'+once_linked)
    manifest = {'target': 'arm64-apple-ios16.0', 'bundle_id': 'com.iossweet.gpu-bench',
                'bundle_path': '/Applications/SweetGPUBench.app', 'default_mode': 'query',
                'explicit_modes': ['--register', '--open'], 'deadline_seconds': 15,
                'required_uid': 501,
                'device_installed': False, 'device_executed': False,
                'signing': 'ad-hoc, no added entitlements; runtime LS authorization unverified',
                'architecture': architecture, 'signature_verified': True,
                'once_binary': 'app-registration-once', 'once_architecture': once_architecture,
                'once_signature_verified': True, 'once_delay_seconds': 65,
                'once_required_uid': 501, 'once_marker': '/private/var/tmp/sweet-bench2523-register.attempted',
                'once_json': '/private/var/tmp/sweet-bench2523-register.json',
                'once_stderr': '/private/var/tmp/sweet-bench2523-register.stderr',
                'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'once_source_sha256': hashlib.sha256(once_source.read_bytes()).hexdigest(),
                'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                'binary_bytes': binary.stat().st_size,
                'once_binary_sha256': hashlib.sha256(once_binary.read_bytes()).hexdigest(),
                'once_binary_bytes': once_binary.stat().st_size}
    (output/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
