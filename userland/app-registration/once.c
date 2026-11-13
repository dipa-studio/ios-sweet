/* One-shot mobile launchd adapter for the fixed GPU benchmark registration. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#ifndef SAG_DELAY_SECONDS
#define SAG_DELAY_SECONDS 65
#endif
#ifndef SAG_REQUIRED_UID
#define SAG_REQUIRED_UID 501
#endif
#ifndef SAG_MARKER_PATH
#define SAG_MARKER_PATH "/private/var/tmp/sweet-bench2523-register.attempted"
#endif
#ifndef SAG_JSON_PATH
#define SAG_JSON_PATH "/private/var/tmp/sweet-bench2523-register.json"
#endif
#ifndef SAG_STDERR_PATH
#define SAG_STDERR_PATH "/private/var/tmp/sweet-bench2523-register.stderr"
#endif
#ifndef SAG_HELPER_PATH
#define SAG_HELPER_PATH "/usr/local/sweet-gpu/bin/app-registration"
#endif

/* Tests may substitute identities without changing production targets/paths. */
#ifndef SAG_TEST_REAL_UID
#define SAG_TEST_REAL_UID ((uid_t)-1)
#endif
#ifndef SAG_TEST_EFFECTIVE_UID
#define SAG_TEST_EFFECTIVE_UID ((uid_t)-1)
#endif

extern char **environ;

static uid_t sag_real_uid(void) {
    return SAG_TEST_REAL_UID == (uid_t)-1 ? getuid() : SAG_TEST_REAL_UID;
}

static uid_t sag_effective_uid(void) {
    return SAG_TEST_EFFECTIVE_UID == (uid_t)-1 ? geteuid() : SAG_TEST_EFFECTIVE_UID;
}

static void sag_error(const char *stage, int error_number) {
    dprintf(STDERR_FILENO, "app-registration-once: %s errno=%d (%s)\n",
            stage, error_number, strerror(error_number));
}

static int sag_delay(void) {
    struct timespec remaining = { SAG_DELAY_SECONDS, 0 };
    while (remaining.tv_sec != 0 || remaining.tv_nsec != 0) {
        if (nanosleep(&remaining, &remaining) == 0) return 0;
        if (errno != EINTR) return errno;
    }
    return 0;
}

static int sag_marker(void) {
    int fd = open(SAG_MARKER_PATH, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd >= 0) {
        static const char reserved[] = "reserved-before-registration\n";
        ssize_t length;
        do { length = write(fd, reserved, sizeof(reserved) - 1); } while (length < 0 && errno == EINTR);
        if (length != (ssize_t)(sizeof(reserved) - 1) || fsync(fd) != 0) {
            int error_number = length < 0 || length == (ssize_t)(sizeof(reserved) - 1) ? errno : EIO;
            close(fd);
            return error_number;
        }
        if (close(fd) != 0) return errno;
        return 0;
    }
    if (errno == EEXIST) return EEXIST;
    return errno;
}

static int sag_open_log(const char *path) {
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd >= 0 && fd < 3) {
        int replacement = fcntl(fd, F_DUPFD_CLOEXEC, 3);
        int error_number = errno;
        close(fd);
        if (replacement < 0) errno = error_number;
        fd = replacement;
    }
    return fd;
}

static int sag_write_open_error(int json_fd, const char *stage, int error_number) {
    if (json_fd >= 0) {
        dprintf(json_fd, "{\"launcher_error\":\"%s\",\"errno\":%d}\n", stage, error_number);
        close(json_fd);
    }
    sag_error(stage, error_number);
    return 75;
}

int main(void) {
    int result = 0;
    int marker_result;
    if (sag_real_uid() != SAG_REQUIRED_UID || sag_effective_uid() != SAG_REQUIRED_UID) {
        sag_error("requires_mobile_uid_501", EPERM);
        return 77;
    }
    result = sag_delay();
    if (result) {
        sag_error("delay_failed", result);
        return 75;
    }
    /* This O_EXCL operation is the first filesystem mutation. EEXIST is a safe no-op. */
    marker_result = sag_marker();
    if (marker_result == EEXIST) return 0;
    if (marker_result) {
        sag_error("marker_create_failed", marker_result);
        return 75;
    }
    int json_fd = sag_open_log(SAG_JSON_PATH);
    if (json_fd < 0) return sag_write_open_error(-1, "json_open_failed", errno);
    int stderr_fd = sag_open_log(SAG_STDERR_PATH);
    if (stderr_fd < 0) return sag_write_open_error(json_fd, "stderr_open_failed", errno);
    if (dup2(json_fd, STDOUT_FILENO) < 0) {
        int error_number = errno;
        close(json_fd); close(stderr_fd);
        sag_error("json_dup_failed", error_number);
        return 75;
    }
    if (dup2(stderr_fd, STDERR_FILENO) < 0) {
        int error_number = errno;
        close(stderr_fd);
        dprintf(STDOUT_FILENO, "{\"launcher_error\":\"stderr_dup_failed\",\"errno\":%d}\n", error_number);
        return 75;
    }
    close(json_fd);
    close(stderr_fd);
    char *const arguments[] = { (char *)SAG_HELPER_PATH, (char *)"--register", NULL };
    execve(SAG_HELPER_PATH, arguments, environ);
    int error_number = errno;
    dprintf(STDOUT_FILENO, "{\"launcher_error\":\"exec_failed\",\"errno\":%d}\n", error_number);
    sag_error("exec_failed", error_number);
    return 127;
}
