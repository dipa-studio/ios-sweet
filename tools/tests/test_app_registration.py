"""Exercise the real Objective-C runtime dispatch with isolated fake LS classes.

No Apple private API is called, and no device or installed application is touched.
"""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
#define SAG_TESTING 1
#include SOURCE_PATH
static BOOL installed, restricted, rejectRegister, rejectOpen, noObserve, noProxy, inconsistent;
static int registrations, openings, badBodies;
static NSString *lastIdentifier, *lastPath;
static id workspace;
@interface Proxy : NSObject
@end
@implementation Proxy
- (BOOL)isInstalled { return inconsistent ? !installed : installed; }
- (BOOL)isRestricted { return restricted; }
- (NSURL *)bundleURL { return [NSURL fileURLWithPath:SAGPath isDirectory:YES]; }
- (NSString *)applicationType { return @"System"; }
@end
@interface WrongPathProxy : Proxy
@end
@implementation WrongPathProxy
- (NSURL *)bundleURL { return [NSURL fileURLWithPath:@"/Applications/Unrelated.app" isDirectory:YES]; }
@end
static BOOL wrongPath;
@interface ProxyFactory : NSObject
@end
@implementation ProxyFactory
+ (id)applicationProxyForIdentifier:(NSString *)identifier {
    lastIdentifier = identifier;
    if (!installed || noProxy) return nil;
    return wrongPath ? [WrongPathProxy new] : [Proxy new];
}
@end
@interface Workspace : NSObject
@end
@implementation Workspace
- (BOOL)applicationIsInstalled:(NSString *)identifier { lastIdentifier = identifier; return installed; }
- (BOOL)registerApplication:(NSURL *)url {
    ++registrations; lastPath = url.path;
    if (rejectRegister) return NO;
    if (!noObserve) installed = YES;
    return YES;
}
- (BOOL)openApplicationWithBundleID:(NSString *)identifier {
    ++openings; lastIdentifier = identifier; return !rejectOpen;
}
@end
@interface Factory : NSObject
@end
@implementation Factory
+ (id)defaultWorkspace { return workspace; }
@end
@interface BadResult : NSObject
@end
@implementation BadResult
- (id)applicationIsInstalled:(NSString *)identifier { (void)identifier; ++badBodies; return @YES; }
@end
@interface BadArgument : NSObject
@end
@implementation BadArgument
- (BOOL)applicationIsInstalled:(NSInteger)identifier { (void)identifier; ++badBodies; return YES; }
@end
@interface BadRegistration : NSObject
@end
@implementation BadRegistration
- (BOOL)applicationIsInstalled:(NSString *)identifier { (void)identifier; return NO; }
- (id)registerApplication:(NSURL *)url { (void)url; ++badBodies; return @YES; }
@end
@interface BadOpening : NSObject
@end
@implementation BadOpening
- (BOOL)applicationIsInstalled:(NSString *)identifier { (void)identifier; return YES; }
- (id)openApplicationWithBundleID:(NSString *)identifier { (void)identifier; ++badBodies; return @YES; }
@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 2) return 99;
        NSString *test = @(argv[1]);
        workspace = [Workspace new];
        installed = ![test containsString:@"absent"];
        SAGMode mode = [test hasPrefix:@"register"] ? SAGRegister :
                       ([test hasPrefix:@"open"] ? SAGOpen : SAGQuery);
        if ([test isEqual:@"register-denied"]) { installed = NO; rejectRegister = YES; }
        if ([test isEqual:@"register-unobserved"]) { installed = NO; noObserve = YES; }
        if ([test isEqual:@"open-denied"]) rejectOpen = YES;
        if ([test isEqual:@"open-restricted"]) restricted = YES;
        if ([test isEqual:@"open-wrong-path"]) wrongPath = YES;
        if ([test isEqual:@"open-inconsistent"]) inconsistent = YES;
        if ([test isEqual:@"open-missing-proxy"]) noProxy = YES;
        if ([test isEqual:@"bad-result-abi"]) workspace = [BadResult new];
        if ([test isEqual:@"bad-argument-abi"]) workspace = [BadArgument new];
        if ([test isEqual:@"register-bad-abi"]) { installed = NO; workspace = [BadRegistration new]; }
        if ([test isEqual:@"open-bad-abi"]) workspace = [BadOpening new];
        if ([test isEqual:@"missing-api"]) workspace = [NSObject new];
        if ([test hasPrefix:@"timeout-"]) {
            SAGActiveMode = [test isEqual:@"timeout-register"] ? SAGRegister :
                            ([test isEqual:@"timeout-open"] ? SAGOpen : SAGQuery);
            signal(SIGALRM, SAGTimeout); alarm(1);
            for (;;) pause();
        }
        if ([test isEqual:@"parse"]) {
            const char *defaultArgs[] = {"tool"}, *queryArgs[] = {"tool", "--query"};
            const char *registerArgs[] = {"tool", "--register"}, *openArgs[] = {"tool", "--open"};
            const char *unknownArgs[] = {"tool", "--register-all"};
            const char *extraArgs[] = {"tool", "--register", "/Applications/Other.app"};
            if (SAGParse(1,defaultArgs)!=SAGQuery || SAGParse(2,queryArgs)!=SAGQuery ||
                SAGParse(2,registerArgs)!=SAGRegister || SAGParse(2,openArgs)!=SAGOpen ||
                SAGParse(2,unknownArgs)!=SAGInvalid || SAGParse(3,extraArgs)!=SAGInvalid) return 98;
            puts("{}"); return 0;
        }
        NSMutableDictionary *report = [NSMutableDictionary dictionary];
        int result = SAGRun(mode, [Factory class], [ProxyFactory class], report);
        report[@"registrations"] = @(registrations);
        report[@"openings"] = @(openings);
        report[@"bad_bodies"] = @(badBodies);
        if (lastIdentifier) report[@"last_identifier"] = lastIdentifier;
        if (lastPath) report[@"last_path"] = lastPath;
        NSData *json = [NSJSONSerialization dataWithJSONObject:report options:0 error:NULL];
        fwrite(json.bytes,1,json.length,stdout); putchar('\n'); return result;
    }
}
'''


class AppRegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='sweet-app-registration-')
        folder = Path(cls.temporary.name)
        source = folder/'harness.m'
        source.write_text(HARNESS.replace('SOURCE_PATH', json.dumps(str(
            ROOT/'userland/app-registration/main.m'))))
        cls.binary = folder/'harness'
        compiled = subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', 'clang',
            '-fobjc-arc', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-framework', 'Foundation', str(source),
            '-o', str(cls.binary)], capture_output=True, text=True)
        if compiled.returncode:
            raise RuntimeError(compiled.stdout+compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def scenario(self, name, expected):
        environment = os.environ.copy()
        environment['ASAN_OPTIONS'] = 'detect_leaks=0'
        environment['UBSAN_OPTIONS'] = 'halt_on_error=1'
        result = subprocess.run([str(self.binary), name], capture_output=True,
                                text=True, env=environment, timeout=10)
        self.assertEqual(result.returncode, expected, result.stdout+result.stderr)
        self.assertNotIn('runtime error:', result.stderr)
        self.assertNotIn('ERROR: AddressSanitizer', result.stderr)
        return json.loads(result.stdout)

    def test_query_is_default_and_arguments_are_fixed(self):
        self.scenario('parse', 0)

    def test_queries_never_mutate(self):
        for name, code in [('query-installed', 0), ('query-absent', 3)]:
            with self.subTest(name=name):
                result = self.scenario(name, code)
                self.assertEqual((result['registrations'], result['openings']), (0, 0))
                self.assertEqual(result['last_identifier'], 'com.iossweet.gpu-bench')

    def test_register_only_exact_missing_app(self):
        result = self.scenario('register-absent', 0)
        self.assertEqual((result['registrations'], result['openings']), (1, 0))
        self.assertEqual(result['last_path'], '/Applications/SweetGPUBench.app')
        self.assertFalse(result['before']['installed'])
        self.assertTrue(result['after']['installed'])
        result = self.scenario('register-existing', 0)
        self.assertEqual(result['registrations'], 0)
        self.assertTrue(result['registration_skipped_already_installed'])

    def test_registration_rejection_or_no_observed_effect_is_failure(self):
        for name, error in [('register-denied', 'registration_request_rejected'),
                            ('register-unobserved', 'registration_not_observed')]:
            with self.subTest(name=name):
                result = self.scenario(name, 5)
                self.assertEqual(result['error'], error)
                self.assertEqual(result['registrations'], 1)
                self.assertEqual(result['openings'], 0)

    def test_open_reports_request_only(self):
        result = self.scenario('open-installed', 0)
        self.assertEqual((result['registrations'], result['openings']), (0, 1))
        self.assertEqual(result['last_identifier'], 'com.iossweet.gpu-bench')
        self.assertTrue(result['launch_request_accepted'])
        self.assertFalse(result['launch_verified'])
        result = self.scenario('open-denied', 5)
        self.assertFalse(result['launch_request_accepted'])

    def test_open_refuses_absent_or_restricted_app(self):
        for name, code in [('open-absent', 3), ('open-restricted', 5)]:
            with self.subTest(name=name):
                result = self.scenario(name, code)
                self.assertEqual((result['registrations'], result['openings']), (0, 0))

    def test_missing_or_wrong_abi_never_invokes_method_body(self):
        for name in ['missing-api', 'bad-result-abi', 'bad-argument-abi']:
            with self.subTest(name=name):
                result = self.scenario(name, 4)
                self.assertEqual(result['before']['error'], 'missing_or_incompatible_api')
                self.assertEqual((result['registrations'], result['openings'], result['bad_bodies']), (0, 0, 0))
        for name in ['register-bad-abi', 'open-bad-abi']:
            with self.subTest(name=name):
                result = self.scenario(name, 4)
                self.assertEqual(result['error'], 'missing_or_incompatible_api')
                self.assertEqual((result['registrations'], result['openings'], result['bad_bodies']), (0, 0, 0))

    def test_inconsistent_proxy_or_wrong_path_blocks_launch(self):
        for name, error in [('open-wrong-path', 'registered_bundle_path_mismatch'),
                            ('open-inconsistent', 'inconsistent_registration_state'),
                            ('open-missing-proxy', 'installed_application_has_no_proxy')]:
            with self.subTest(name=name):
                result = self.scenario(name, 4)
                self.assertEqual(result['before']['error'], error)
                self.assertEqual((result['registrations'], result['openings']), (0, 0))

    def test_watchdog_emits_structured_timeout_and_exits(self):
        for mode in ['query', 'register', 'open']:
            with self.subTest(mode=mode):
                result = self.scenario('timeout-'+mode, 124)
                self.assertEqual(result['mode'], mode)
                self.assertEqual(result['error'], 'deadline_exceeded')
                if mode == 'register':
                    self.assertEqual(result['registration_state'], 'requires_fresh_query')
                if mode == 'open':
                    self.assertFalse(result['launch_verified'])


if __name__ == '__main__':
    unittest.main()
