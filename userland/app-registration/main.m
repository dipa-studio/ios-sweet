/* Diagnose one app in the mobile LaunchServices context. No bulk cache actions. */
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <dlfcn.h>
#include <signal.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static NSString *const SAGIdentifier = @"com.iossweet.gpu-bench";
static NSString *const SAGPath = @"/Applications/SweetGPUBench.app";
typedef NS_ENUM(int, SAGMode) { SAGQuery, SAGRegister, SAGOpen, SAGHelp, SAGInvalid };

static SAGMode SAGParse(int argc, const char *const argv[]) {
    if (argc == 1) return SAGQuery;
    if (argc != 2) return SAGInvalid;
    if (!strcmp(argv[1], "--query")) return SAGQuery;
    if (!strcmp(argv[1], "--register")) return SAGRegister;
    if (!strcmp(argv[1], "--open")) return SAGOpen;
    if (!strcmp(argv[1], "--help")) return SAGHelp;
    return SAGInvalid;
}

static const char *SAGType(const char *type) {
    if (!type) return "";
    while (*type && strchr("rnNoORV", *type)) ++type;
    return type;
}

static BOOL SAGObjectType(const char *type) {
    type = SAGType(type);
    return type[0] == '@' && type[1] != '?';
}

/* NSInvocation uses the method's actual ABI; refuse incompatible signatures. */
static NSInvocation *SAGInvocation(id target, NSString *name, BOOL booleanResult,
                                   BOOL hasObjectArgument, NSMutableDictionary *report) {
    SEL selector = NSSelectorFromString(name);
    Method method = class_getInstanceMethod(object_getClass(target), selector);
    unsigned count = hasObjectArgument ? 3 : 2;
    if (!target || !method || method_getNumberOfArguments(method) != count) {
        report[@"error"] = @"missing_or_incompatible_api";
        report[@"selector"] = name;
        return nil;
    }
    NSMethodSignature *signature = [NSMethodSignature signatureWithObjCTypes:method_getTypeEncoding(method)];
    const char *result = SAGType(signature.methodReturnType);
    BOOL valid = booleanResult ?
        ((strcmp(result, "B") == 0 || strcmp(result, "c") == 0) &&
         signature.methodReturnLength == sizeof(BOOL)) : SAGObjectType(result);
    if (hasObjectArgument) valid = valid && SAGObjectType([signature getArgumentTypeAtIndex:2]);
    if (!valid) {
        report[@"error"] = @"missing_or_incompatible_api";
        report[@"selector"] = name;
        return nil;
    }
    NSInvocation *invocation = [NSInvocation invocationWithMethodSignature:signature];
    invocation.target = target;
    invocation.selector = selector;
    return invocation;
}

static id SAGObject(id target, NSString *name, id argument, BOOL hasArgument,
                    NSMutableDictionary *report) {
    NSInvocation *invocation = SAGInvocation(target, name, NO, hasArgument, report);
    if (!invocation) return nil;
    if (hasArgument) [invocation setArgument:&argument atIndex:2];
    [invocation invoke];
    __unsafe_unretained id value = nil;
    [invocation getReturnValue:&value];
    return value;
}

static BOOL SAGBoolean(id target, NSString *name, id argument, BOOL hasArgument,
                       BOOL *value, NSMutableDictionary *report) {
    NSInvocation *invocation = SAGInvocation(target, name, YES, hasArgument, report);
    if (!invocation) return NO;
    if (hasArgument) [invocation setArgument:&argument atIndex:2];
    [invocation invoke];
    [invocation getReturnValue:value];
    return YES;
}

static BOOL SAGQueryInstalled(id workspace, Class proxyClass, BOOL *installed,
                              NSMutableDictionary *report) {
    if (!SAGBoolean(workspace, @"applicationIsInstalled:", SAGIdentifier, YES, installed, report)) return NO;
    report[@"installed"] = @(*installed);
    id proxy = SAGObject(proxyClass, @"applicationProxyForIdentifier:", SAGIdentifier, YES, report);
    if (report[@"error"]) return NO;
    report[@"proxy_present"] = @(proxy != nil);
    if (!proxy) {
        if (*installed) report[@"error"] = @"installed_application_has_no_proxy";
        return !*installed;
    }
    BOOL proxyInstalled, restricted;
    if (!SAGBoolean(proxy, @"isInstalled", nil, NO, &proxyInstalled, report) ||
        !SAGBoolean(proxy, @"isRestricted", nil, NO, &restricted, report)) return NO;
    report[@"proxy_installed"] = @(proxyInstalled);
    report[@"restricted"] = @(restricted);
    if (proxyInstalled != *installed) {
        report[@"error"] = @"inconsistent_registration_state";
        return NO;
    }
    id url = SAGObject(proxy, @"bundleURL", nil, NO, report);
    id type = SAGObject(proxy, @"applicationType", nil, NO, report);
    if (report[@"error"]) return NO;
    if (url && ![url isKindOfClass:[NSURL class]]) {
        report[@"error"] = @"invalid_bundle_url_response";
        return NO;
    }
    if (type && ![type isKindOfClass:[NSString class]]) {
        report[@"error"] = @"invalid_application_type_response";
        return NO;
    }
    if (url) report[@"registered_bundle_url"] = [url absoluteString];
    if (type) report[@"application_type"] = type;
    /* A placeholder proxy may have no URL. An existing app must resolve here. */
    if (*installed && (!url || ![url isFileURL] || ![[url path] isEqualToString:SAGPath])) {
        report[@"error"] = @"registered_bundle_path_mismatch";
        return NO;
    }
    return YES;
}

/* Kept separate from loading/filesystem checks so the real runtime dispatch is testable. */
static int SAGRun(SAGMode mode, Class workspaceClass, Class proxyClass, NSMutableDictionary *report) {
    if (mode != SAGQuery && mode != SAGRegister && mode != SAGOpen) {
        report[@"error"] = @"invalid_mode";
        return 2;
    }
    if (!workspaceClass || !proxyClass) {
        report[@"error"] = @"missing_launchservices_class";
        return 4;
    }
    id workspace = SAGObject(workspaceClass, @"defaultWorkspace", nil, NO, report);
    if (!workspace || report[@"error"]) {
        if (!report[@"error"]) report[@"error"] = @"workspace_unavailable";
        return 4;
    }
    BOOL installed = NO;
    NSMutableDictionary *before = [NSMutableDictionary dictionary];
    report[@"before"] = before;
    if (!SAGQueryInstalled(workspace, proxyClass, &installed, before)) {
        report[@"error"] = @"query_failed";
        return 4;
    }
    if (mode == SAGQuery) return installed ? 0 : 3;
    if (mode == SAGRegister) {
        if (installed) {
            report[@"registration_skipped_already_installed"] = @YES;
            return 0;
        }
        BOOL accepted = NO;
        if (!SAGBoolean(workspace, @"registerApplication:", [NSURL fileURLWithPath:SAGPath isDirectory:YES],
                        YES, &accepted, report)) return 4;
        report[@"registration_request_accepted"] = @(accepted);
        if (!accepted) {
            report[@"error"] = @"registration_request_rejected";
            return 5;
        }
        NSMutableDictionary *after = [NSMutableDictionary dictionary];
        report[@"after"] = after;
        if (!SAGQueryInstalled(workspace, proxyClass, &installed, after)) {
            report[@"error"] = @"post_registration_query_failed";
            return 4;
        }
        if (!installed) {
            report[@"error"] = @"registration_not_observed";
            return 5;
        }
        return 0;
    }
    if (!installed) {
        report[@"error"] = @"application_not_registered";
        return 3;
    }
    if ([before[@"restricted"] boolValue]) {
        report[@"error"] = @"application_restricted";
        return 5;
    }
    BOOL accepted = NO;
    if (!SAGBoolean(workspace, @"openApplicationWithBundleID:", SAGIdentifier, YES, &accepted, report)) return 4;
    report[@"launch_request_accepted"] = @(accepted);
    report[@"launch_verified"] = @NO;
    if (!accepted) report[@"error"] = @"launch_request_rejected";
    return accepted ? 0 : 5;
}

static volatile sig_atomic_t SAGActiveMode;
static void SAGTimeout(int unused) {
    (void)unused;
    /* No Foundation, allocation, stdio or Objective-C in the signal handler. */
    static const char query[] = "{\"bundle_id\":\"com.iossweet.gpu-bench\",\"mode\":\"query\",\"error\":\"deadline_exceeded\",\"exit_code\":124}\n";
    static const char registration[] = "{\"bundle_id\":\"com.iossweet.gpu-bench\",\"mode\":\"register\",\"error\":\"deadline_exceeded\",\"registration_state\":\"requires_fresh_query\",\"exit_code\":124}\n";
    static const char opening[] = "{\"bundle_id\":\"com.iossweet.gpu-bench\",\"mode\":\"open\",\"error\":\"deadline_exceeded\",\"launch_verified\":false,\"exit_code\":124}\n";
    if (SAGActiveMode == SAGQuery) (void)write(STDOUT_FILENO, query, sizeof(query) - 1);
    else if (SAGActiveMode == SAGRegister) (void)write(STDOUT_FILENO, registration, sizeof(registration) - 1);
    else (void)write(STDOUT_FILENO, opening, sizeof(opening) - 1);
    _exit(124);
}

#ifndef SAG_TESTING
static BOOL SAGValidateBundle(NSMutableDictionary *report) {
    NSString *infoPath = [SAGPath stringByAppendingPathComponent:@"Info.plist"];
    NSString *executable = [SAGPath stringByAppendingPathComponent:@"SweetGPUBench"];
    struct stat appStat, infoStat, executableStat;
    if (lstat(SAGPath.fileSystemRepresentation, &appStat) || !S_ISDIR(appStat.st_mode) ||
        lstat(infoPath.fileSystemRepresentation, &infoStat) || !S_ISREG(infoStat.st_mode) ||
        infoStat.st_size <= 0 || infoStat.st_size > 1048576 ||
        lstat(executable.fileSystemRepresentation, &executableStat) || !S_ISREG(executableStat.st_mode) ||
        access(executable.fileSystemRepresentation, X_OK)) {
        report[@"error"] = @"expected_app_payload_unavailable";
        return NO;
    }
    NSError *error = nil;
    NSData *data = [NSData dataWithContentsOfFile:infoPath options:0 error:&error];
    id info = data ? [NSPropertyListSerialization propertyListWithData:data options:NSPropertyListImmutable
                                                               format:NULL error:&error] : nil;
    if (![info isKindOfClass:[NSDictionary class]] ||
        ![info[@"CFBundleIdentifier"] isEqual:SAGIdentifier] ||
        ![info[@"CFBundleExecutable"] isEqual:@"SweetGPUBench"] ||
        ![info[@"CFBundlePackageType"] isEqual:@"APPL"]) {
        report[@"error"] = @"expected_app_metadata_mismatch";
        return NO;
    }
    report[@"bundle_metadata_verified"] = @YES;
    return YES;
}

int main(int argc, const char *argv[]) {
    SAGMode mode = SAGParse(argc, argv);
    if (mode == SAGHelp || mode == SAGInvalid) {
        fprintf(mode == SAGHelp ? stdout : stderr,
                "Usage: app-registration [--query|--register|--open]\n"
                "Default queries only com.iossweet.gpu-bench. Run in the mobile iOS context.\n"
                "--register changes only this app's registration; --open requests foreground launch.\n");
        return mode == SAGHelp ? 0 : 2;
    }
    SAGActiveMode = mode;
    signal(SIGALRM, SAGTimeout);
    alarm(15);
    @autoreleasepool {
        NSMutableDictionary *report = [@{@"bundle_id": SAGIdentifier, @"bundle_path": SAGPath,
          @"mode": mode == SAGQuery ? @"query" : (mode == SAGRegister ? @"register" : @"open"),
          @"uid": @(getuid()), @"effective_uid": @(geteuid()), @"launch_verified": @NO} mutableCopy];
        int result = 4;
        @try {
            if (getuid() != 501 || geteuid() != 501) report[@"error"] = @"requires_mobile_uid_501";
            else if (SAGValidateBundle(report)) {
                void *framework = dlopen("/System/Library/Frameworks/CoreServices.framework/CoreServices", RTLD_NOW | RTLD_LOCAL);
                if (!framework) framework = dlopen("/System/Library/Frameworks/MobileCoreServices.framework/MobileCoreServices", RTLD_NOW | RTLD_LOCAL);
                if (!framework) report[@"error"] = @"launchservices_framework_unavailable";
                else result = SAGRun(mode, NSClassFromString(@"LSApplicationWorkspace"),
                                      NSClassFromString(@"LSApplicationProxy"), report);
            }
        } @catch (NSException *exception) {
            report[@"error"] = @"launchservices_exception";
            report[@"exception_name"] = exception.name;
            if (exception.reason) report[@"exception_reason"] = exception.reason;
        }
        report[@"exit_code"] = @(result);
        NSData *json = [NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted error:NULL];
        if (!json) return 4;
        fwrite(json.bytes, 1, json.length, stdout);
        fputc('\n', stdout);
        alarm(0);
        return result;
    }
}
#endif
