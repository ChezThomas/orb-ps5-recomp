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
static int missing_p1;
u64 plat_ns(void) { return tick; }
int plat_mkdir(const char *p) { return 0; }
void ini_set(const char *k, const char *v) {}
void logf_(int lvl, const char *fmt, ...) {}
void orbitals_ps5_klog(const char *msg) {}
void hid_rumble_update(int player, u32 id, int enabled) {}
#undef ORBITALS_PS5_DATA_ROOT
#define ORBITALS_PS5_DATA_ROOT "."
#include "orbitals_hud_ps5.c"
void orbitals_scene_request(int height) {}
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
    if (h == 1 && missing_p1) return -1;
    OrbPs5PadData *d = data;
    d->connected = 1; d->buttons = buttons[h-1];
    d->lx = d->ly = d->rx = d->ry = 128;
    d->angular_velocity.x = 1.f; d->acceleration.y = 1.f;
    return 0;
}
static void step(uint32_t p1, uint32_t p2) {
    tick += 10000000;
    g_inj_last_poll_ns = tick;
    buttons[0] = p1; buttons[1] = p2;
    video_poll();
}
static void poll(uint32_t p1, uint32_t p2) {
    Acc[0].pitch = Acc[1].pitch = 0;
    step(p1, p2);
}
static double pending(int s) {
    return G.latest ? (Acc[s].rate_ns ? Acc[s].rate_pitch : 0) : Acc[s].pitch;
}
static int check_menu(const char *delivery, const char *opening) {
    int held = !strcmp(opening, "held");
    int toggled = held || !strcmp(opening, "released");
    uint32_t button = held ? PS5_BTN_TOUCHPAD : 0;
    orbitals_input_ini("gyro", "always");
    orbitals_input_ini("gyro_delivery", delivery);
    step(0, 0); step(0, 0);
    if (pending(0) <= 0 || pending(1) <= 0) return 1;

    orbitals_hud_cycle_mode();  /* mini */
    orbitals_hud_cycle_mode();  /* compact */
    if (toggled) {
        orbitals_input_ini("gyro_button_mode", "toggle");
        step(PS5_BTN_TOUCHPAD, 0);
        if (!held) step(0, 0);
    }
    missing_p1 = strcmp(opening, "connected") != 0;
    step(button | PS5_BTN_CREATE, PS5_BTN_L3 | PS5_BTN_R3);  /* P2 opens the deck */
    if (!orbitals_hud_menu_open() || g_pad.buttons || pending(0) || pending(1) <= 0) return 2;
    if (toggled && (!P[0].toggled_off || P[0].button_was != held)) return 5;
    missing_p1 = 0;
    for (int i = 0; i < 10; ++i) {
        step(button, 0);
        if (pending(0) || pending(1) <= 0) return 3;
    }
    step(button | PS5_BTN_CIRCLE, 0);  /* this poll is consumed even though it closes the deck */
    if (orbitals_hud_menu_open() || g_pad.buttons || pending(0) || pending(1) <= 0) return 4;
    step(0, 0);
    if (toggled) {
        if (pending(0)) return 6;
        step(PS5_BTN_TOUCHPAD, 0);  /* next press turns aiming back on */
    }
    return pending(0) <= 0 || pending(1) <= 0;
}
int main(int argc, char **argv) {
    if (argc == 4 && !strcmp(argv[1], "menu")) return check_menu(argv[2], argv[3]);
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


@pytest.mark.parametrize("delivery", ["samples", "latest"])
@pytest.mark.parametrize("opening", ["connected", "missing", "held", "released"])
def test_control_deck_blocks_player_one_gyro(poll_gyro, tmp_path, delivery, opening):
    subprocess.run([poll_gyro, "menu", delivery, opening], cwd=tmp_path, check=True, timeout=5)
