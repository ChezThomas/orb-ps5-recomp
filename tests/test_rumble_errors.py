import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_rejected_motor_commands_preserve_last_known_state(tmp_path):
    cc = shutil.which("cc")
    if not cc or sys.platform not in ("darwin", "linux"):
        pytest.skip("the rumble fixture needs a macOS or Linux C compiler")
    root = Path(__file__).resolve().parents[1]
    fixture = tmp_path / "rumble.c"
    fixture.write_text(r"""
#include <time.h>
static int test_clock(clockid_t id, struct timespec *ts) {
    ts->tv_sec = 10;
    ts->tv_nsec = 0;
    return 0;
}
#define clock_gettime test_clock
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
#include "orbitals_backend_ps5.c"

static int result, calls, last_handle;
static OrbPs5PadVib last;

int32_t scePadSetVibration(int32_t handle, const void *value) {
    last_handle = handle;
    last = *(const OrbPs5PadVib *)value;
    ++calls;
    return result;
}

int main(void) {
    OrbPadSlot *pad = &g_slots[1];
    pad->handle = 42;
    CHECK(!backend_rumble(1, 0xffff, 0, 100));
    CHECK(calls == 0);
    pad->connected = 1;
    result = -1;
    CHECK(!backend_rumble(1, 0xffff, 0, 100));
    CHECK(!pad->rumble_active && !pad->rumble_end_ns);

    result = 0;
    CHECK(backend_rumble(1, 0xab00, 0x3400, 5000));
    CHECK(last_handle == 42 && last.large_motor == 0xab && last.small_motor == 0x34);
    uint64_t deadline = pad->rumble_end_ns;
    result = -1;
    CHECK(!backend_rumble(1, 0x4000, 0, 50));
    CHECK(pad->rumble_active && pad->rumble_end_ns == deadline);
    CHECK(!backend_rumble(1, 0, 0, 0));
    CHECK(pad->rumble_active && pad->rumble_end_ns == 10100000000ULL);

    uint64_t retry = pad->rumble_end_ns;
    expire_rumble(pad, retry - 1);
    CHECK(calls == 4);
    expire_rumble(pad, retry);
    CHECK(calls == 5 && pad->rumble_active && pad->rumble_end_ns == retry + 100000000ULL);
    result = 0;
    expire_rumble(pad, pad->rumble_end_ns);
    CHECK(!last.large_motor && !last.small_motor);
    expire_rumble(pad, deadline);
    CHECK(!pad->rumble_active && !pad->rumble_end_ns && calls == 6);
}
""", encoding="utf-8")
    runner = tmp_path / "rumble"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    subprocess.run([
        cc, "-std=gnu11", "-O2", "-fshort-wchar", "-ffunction-sections", "-fdata-sections", strip,
        "-I", root / "ps5", "-I", root / "third_party/upstream/runtime", fixture, "-o", runner,
    ], check=True)
    subprocess.run([runner], cwd=tmp_path, check=True)
