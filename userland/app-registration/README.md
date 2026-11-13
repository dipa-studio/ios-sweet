# GPU benchmark registration diagnostic

This fixed-target iOS 16 helper inspects only `com.iossweet.gpu-bench` at
`/Applications/SweetGPUBench.app`. It does not enumerate unrelated apps or
rebuild/delete LaunchServices or SpringBoard caches.

Build on the host with `python3 tools/build-app-registration.py`. The default
output is in the ignored `research/matisse/20261109-resident-gpu/gpu-perf2523-audit/app-registration/`
directory. Building signs and verifies the arm64 executable; it does not install
or execute it on a device.

The same build produces `app-registration-once`, a native adapter for the
prepared one-shot launchd job. It requires real/effective UID 501, waits 65
seconds without creating files, then exclusively creates and fsyncs
`/private/var/tmp/sweet-bench2523-register.attempted`. An existing marker makes
the process exit without invoking the helper or touching previous logs. After
reserving the marker it exclusively creates these two logs, refusing existing
files or symlinks, then replaces itself with the fixed helper `--register`:

- `/private/var/tmp/sweet-bench2523-register.json`
- `/private/var/tmp/sweet-bench2523-register.stderr`

There is no shell dependency. The helper's own 15-second deadline starts after
the adapter's delay. A setup or exec error is reported precisely; the marker is
retained on failure so another boot cannot silently repeat a registration
attempt. Exit 75 means setup failed, 77 means the UID was wrong, and 127 means
the helper could not be executed. Once exec succeeds the helper's status is
the job status. No automatic foreground launch is performed.

Run in the iOS **mobile user context (real and effective UID 501)**. Recovery is
not an iOS LaunchServices environment. An eventual launchd job must specify that
user; the helper refuses a root-context query because it could describe another
user's registry.

```
app-registration               # Query only; also accepts --query.
app-registration --register    # Register this app only if absent, then query again.
app-registration --open        # Request foreground launch of this registered app.
```

`--register` and `--open` are separate actions. Registration does not launch the
app. An accepted launch request is reported as `launch_request_accepted`, with
`launch_verified: false`; a later process log or visible launch must establish
that the app actually ran. The helper never takes a bundle identifier or path
from its arguments or environment.

Exit codes are 0 for a successful query/action, 2 for invalid arguments, 3 for
an absent registration, 4 for unavailable payload/framework/API or incompatible
response, 5 for a rejected/unobserved registration or launch, and 124 when the
15-second deadline expires. JSON records the result. A timed-out registration
has unknown effect and requires a fresh query; do not blindly repeat it.

The helper checks the expected app metadata and file types before loading
CoreServices. It checks each private method's real runtime argument count,
object argument encoding and object/BOOL return ABI before invoking it. Exact
20H392 shared-cache symbols confirm these selectors, but device behavior and
service authorization remain unverified:

- `+[LSApplicationWorkspace defaultWorkspace]`
- `-[LSApplicationWorkspace applicationIsInstalled:]`
- `-[LSApplicationWorkspace registerApplication:]`
- `-[LSApplicationWorkspace openApplicationWithBundleID:]`
- `+[LSApplicationProxy applicationProxyForIdentifier:]`
- `-[LSApplicationProxy isInstalled]`, `isRestricted`, `applicationType`
- `-[LSBundleProxy bundleURL]`

The binary has an ad-hoc signature and adds no entitlements. The port's
`unentitled_ios_sim_launch=1` allows its existing unentitled executables to start;
that is not evidence that LaunchServices XPC permits registration or launch.
The helper reports missing methods, service exceptions and rejected requests;
it does not add guessed privileged entitlements or fall back to global resets.

`python3 -m unittest tools.tests.test_app_registration -v` exercises the actual
Objective-C invocation code against fake host classes under ASan/UBSan. Tests
cover nonmutating queries, exact-target registration, accepted/unobserved
results, launch request semantics, mismatched paths, inconsistent proxies and
rejection of missing/incompatible ABI without calling the method body.
`python3 -m unittest tools.tests.test_app_registration_once -v` runs the actual
C adapter with compile-time temporary paths, delay and identity values under
ASan/UBSan. It verifies exclusive once behavior including simultaneous
processes, preservation of old files/symlink targets, delayed mutation, UID
guards, precise exec/setup failures and redirection when standard fds started
closed. The test child validates that the only argument is `--register`.

Installing this tool or running its mutating modes as part of a new device boot
requires a separately prepared and approved device trial under the project
instructions. This source and build output alone authorize no device action.
