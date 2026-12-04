/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef ORBITALS_AUDIO_FADE_H
#define ORBITALS_AUDIO_FADE_H

enum { ORBITALS_FADE_FRAMES = 240 }; /* 5 ms at 48 kHz */

typedef struct {
    float from[2], last[2];
    unsigned remaining;
} OrbitalsAudioFade;

static inline void orbitals_audio_hold(OrbitalsAudioFade *f, const float previous[2],
                                      float envelope, float out[2]) {
    for (unsigned ch = 0; ch < 2; ++ch) {
        if (envelope == 1.f)
            f->from[ch] = f->remaining ? f->last[ch] : previous[ch];
        out[ch] = f->last[ch] = f->from[ch] * envelope;
    }
    f->remaining = ORBITALS_FADE_FRAMES;
}

static inline void orbitals_audio_resume(OrbitalsAudioFade *f, float out[2]) {
    if (!f->remaining) return;
    if (f->remaining == ORBITALS_FADE_FRAMES) {
        f->from[0] = f->last[0];
        f->from[1] = f->last[1];
    }
    const float weight = (float)--f->remaining / ORBITALS_FADE_FRAMES;
    for (unsigned ch = 0; ch < 2; ++ch)
        out[ch] = f->last[ch] = out[ch] + (f->from[ch] - out[ch]) * weight;
}

#endif
