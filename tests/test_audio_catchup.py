# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess

import pytest

from scripts.build_orbitals_ps5 import DEFAULT_UPSTREAM, stage_runtime_sources


def test_catchup_interpolates_between_adjacent_source_frames(tmp_path):
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if cc is None:
        pytest.skip("host C compiler required")

    staged = stage_runtime_sources(DEFAULT_UPSTREAM, tmp_path / "staged")
    source = tmp_path / "render.c"
    source.write_text(r"""
#include <stdio.h>
#include "audio_queue.h"

int main(void) {
    enum { block = 240, input_frames = 38 * block, output_frames = 20 * block };
    float input[input_frames * 2], out[block * 2];
    SwrAudioQueue q;
    if (!swr_aq_init(&q, 48000)) return 1;
    q.reserve = 1440;
    q.prime = 960;
    for (unsigned i = 0; i < input_frames; i++) {
        float tone = (float)(0.25 * cos(2.0 * 3.141592653589793 * i / 48.0));
        input[2*i] = tone;
        input[2*i+1] = -tone;
    }
    for (unsigned i = 0; i < input_frames; i += block)
        if (swr_aq_push(&q, input + 2*i, block) != block) return 1;

    double pos = 0.0, peak = 0.0, max_error = 0.0;
    for (unsigned start = 0; start < output_frames; start += block) {
        swr_aq_render(&q, out, block, 0);
        if (q.rate <= 1.0) return 1;
        for (unsigned i = 0; i < block; i++) {
            unsigned n = (unsigned)pos;
            for (unsigned ch = 0; ch < 2; ch++) {
                double a = input[2*n + ch], b = input[2*(n+1) + ch];
                double expected = a + (b - a) * (pos - n);
                if (!isfinite(out[2*i + ch])) return 1;
                peak = fmax(peak, fabs(out[2*i + ch]));
                max_error = fmax(max_error, fabs(out[2*i + ch] - expected));
            }
            pos += q.rate;
        }
    }
    printf("%.9f %.9f\n", peak, max_error);
    swr_aq_free(&q);
    return 0;
}
""", encoding="utf-8")
    exe = tmp_path / "render.exe"
    subprocess.run([cc, "-std=c11", "-I", str(staged), str(source), "-lm", "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
    peak, error = map(float, result.stdout.split())
    assert peak <= 0.250001
    assert error < 1e-6
