# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_audio_port_is_released_if_the_drain_thread_cannot_start(tmp_path):
    cc = shutil.which("cc")
    if os.name != "posix" or cc is None:
        pytest.skip("a POSIX host C compiler is required")
    source = tmp_path / "device.c"
    source.write_text(r"""
#include <errno.h>
#include <pthread.h>
#include <stdint.h>

enum { READY, FAIL_CREATE, FAIL_STACK, FAIL_ATTR };
static int fault, opens, closes, destroys;

static int init_attr(pthread_attr_t *attr) {
    return fault == FAIL_ATTR ? ENOMEM : pthread_attr_init(attr);
}
static int set_stack(pthread_attr_t *attr, size_t size) {
    return fault == FAIL_STACK ? EINVAL : pthread_attr_setstacksize(attr, size);
}
static int create_thread(pthread_t *thread, const pthread_attr_t *attr,
                         void *(*run)(void *), void *arg) {
    return fault == FAIL_CREATE ? EAGAIN : pthread_create(thread, attr, run, arg);
}
static int destroy_attr(pthread_attr_t *attr) {
    ++destroys;
    return pthread_attr_destroy(attr);
}
#define pthread_attr_init init_attr
#define pthread_attr_setstacksize set_stack
#define pthread_create create_thread
#define pthread_attr_destroy destroy_attr
#include "orbitals_audio_ps5.c"

int32_t sceAudioOutInit(void) { return 0; }
int32_t sceAudioOutOpen(int32_t user, int32_t type, int32_t index,
                        uint32_t len, uint32_t freq, uint32_t param) { return ++opens; }
int32_t sceAudioOutClose(int32_t handle) { ++closes; return 0; }
int32_t sceAudioOutOutput(int32_t handle, const void *buf) { return 0; }
int32_t sceKernelUsleep(uint32_t us) { return 0; }
int32_t scePthreadSetprio(pthread_t thread, int prio) { return 0; }
void orbitals_ps5_klog(const char *msg) {}

int main(void) {
    for (int step = FAIL_CREATE; step <= FAIL_ATTR; ++step) {
        int before = destroys;
        fault = step;
        if (orbitals_audio_ps5_open() || closes != opens) return 1;
        if (destroys != before + (step != FAIL_ATTR)) return 2;
        orbitals_audio_ps5_close();
        if (closes != opens) return 3;

        fault = READY;
        int count = opens;
        if (!orbitals_audio_ps5_open() || !orbitals_audio_ps5_open()) return 4;
        if (opens != count + 1) return 5;
        orbitals_audio_ps5_close();
        if (closes != opens) return 6;
    }
    return 0;
}
""", encoding="utf-8")
    binary = tmp_path / "device"
    ps5 = Path(__file__).resolve().parents[1] / "ps5"
    subprocess.run([cc, "-std=c11", "-fshort-wchar", "-pthread", "-I", str(ps5),
                    str(source), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=10)
