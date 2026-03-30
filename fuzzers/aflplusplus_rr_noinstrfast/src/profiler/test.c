#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

#ifdef _WIN32
#error "This demo targets POSIX platforms."
#endif

static volatile int sink;

__attribute__((noinline)) static int slow_branch(int v) {
    for (int i = 0; i < 1000; ++i) {
        v = (v * 1664525 + 1013904223) & 0x7fffffff;
        sink ^= v;
    }
    return v;
}

__attribute__((noinline)) static int fast_branch(int v) {
    v ^= (v << 7) ^ (v >> 3);
    return v;
}

__attribute__((noinline)) static int cold_branch(int v) {
    struct timespec ts = {.tv_sec = 0, .tv_nsec = 1000};
    nanosleep(&ts, NULL);  // tiny pause so samples spread out
    return v + sink;
}

int main(void) {
    uint64_t iteration = 0;
    int state = 1;

    printf("test.c running (pid=%d)\n", getpid());
    fflush(stdout);

    while (1) {
        state = fast_branch(state);
        if ((iteration & 0x3ff) == 0x3ff) {
            state = slow_branch(state);
        } else if ((iteration & 0xffff) == 0x7fff) {
            state = cold_branch(state);
        }
        sink += state;
        ++iteration;
    }
}
