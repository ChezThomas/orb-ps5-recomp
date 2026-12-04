# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def poll_gyro(tmp_path_factory):
    cc = shutil.which("cc")
    if sys.platform not in ("darwin", "linux") or cc is None:
        pytest.skip("a macOS or Linux C compiler is required")
    root = Path(__file__).resolve().parents[1]
    build = tmp_path_factory.mktemp("gyro")
    source = build / "controller.c"
    source.write_text(r"""
#include <time.h>
#include "orbitals_input.c"

static u64 tick = 1000000000;
static int pad_clock(clockid_t id, struct timespec *ts) {
    ts->tv_sec = tick / 1000000000;
    ts->tv_nsec = tick % 1000000000;
    return 0;
}
#define clock_gettime pad_clock
#include "orbitals_backend_ps5.c"
#undef clock_gettime

PadState g_pad, g_pad2;
int g_pad1_connected, g_pad2_connected;
volatile int g_quit;
char g_datadir[1024];
static uint32_t buttons[2];
u64 plat_ns(void) { return tick; }
int plat_mkdir(const char *p) { return 0; }
void ini_set(const char *k, const char *v) {}
void logf_(int lvl, const char *fmt, ...) {}
void orbitals_ps5_klog(const char *msg) {}
void hid_rumble_update(int player, u32 id, int enabled) {}
int orbitals_hud_update_pad(uint32_t a, int b, uint32_t c, int d, uint64_t e) { return 0; }
int32_t sceUserServiceInitialize(const void *p) { return 0; }
int32_t sceUserServiceGetInitialUser(int32_t *uid) { *uid = 1; return 0; }
int32_t sceUserServiceGetLoginUserIdList(OrbPs5UserIdList *list) {
    list->user_id[0] = 1; list->user_id[1] = 2; return 0;
}
int32_t scePadInit(void) { return 0; }
int32_t scePadGetHandle(int32_t uid, int32_t type, int32_t index) { return uid; }
int32_t scePadOpen(int32_t uid, int32_t type, int32_t index, const void *p) { return uid; }
int32_t scePadClose(int32_t h) { return 0; }
int32_t scePadSetVibrationMode(int32_t h, int32_t mode) { return 0; }
int32_t scePadSetMotionSensorState(int32_t h, bool enabled) { return 0; }
int32_t scePadSetVibration(int32_t h, const void *v) { return 0; }
int32_t scePadReadState(int32_t h, void *data) {
    OrbPs5PadData *d = data;
    d->connected = 1; d->buttons = buttons[h-1];
    d->lx = d->ly = d->rx = d->ry = 128;
    d->angular_velocity.x = 1.f; d->acceleration.y = 1.f;
    return 0;
}
static void poll(uint32_t p1, uint32_t p2) {
    tick += 10000000;
    g_inj_last_poll_ns = tick;
    buttons[0] = p1; buttons[1] = p2;
    Acc[0].pitch = Acc[1].pitch = 0;
    video_poll();
}
int main(int argc, char **argv) {
    if (argc != 3) return 9;
    uint32_t b = (uint32_t)strtoul(argv[1], NULL, 0);
    orbitals_input_ini("gyro", "always");
    if (strcmp(argv[2], "touchpad")) orbitals_input_ini("gyro_button", argv[2]);
    poll(0, 0); poll(PS5_BTN_CROSS, 0);
    if (Acc[0].pitch <= 0 || Acc[1].pitch <= 0) return 1;
    poll(b, 0);
    if (Acc[0].pitch != 0 || Acc[1].pitch <= 0) return 2;
    poll(0, b);
    if (Acc[0].pitch <= 0 || Acc[1].pitch != 0) return 3;
    orbitals_input_ini("gyro_button_mode", "toggle");
    poll(0, 0); poll(b, 0); poll(b, 0); poll(0, 0);
    if (Acc[0].pitch != 0 || Acc[1].pitch <= 0) return 4;
    poll(b, 0);
    return Acc[0].pitch <= 0;
}
""", encoding="utf-8")
    binary = build / "controller"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    subprocess.run([
        cc, "-std=gnu11", "-O2", "-fshort-wchar", "-ffunction-sections", "-fdata-sections", strip,
        "-I", str(root / "third_party" / "upstream" / "runtime"), "-I", str(root / "ps5"),
        str(source), "-lm", "-o", str(binary),
    ], check=True)
    return binary


@pytest.mark.parametrize(("button", "mask"), [("touchpad", "0x100000"), ("l3", "0x02"), ("r3", "0x04")])
def test_dualsense_gyro_pause_and_toggle(poll_gyro, button, mask):
    subprocess.run([str(poll_gyro), mask, button], cwd=poll_gyro.parent, check=True, timeout=5)
