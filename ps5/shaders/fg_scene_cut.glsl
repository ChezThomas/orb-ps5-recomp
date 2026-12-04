// SPDX-License-Identifier: GPL-3.0-or-later
layout(set = 0, binding = 0, std430) readonly buffer SadBuf {
    uint sad_sum;
    uint tile_count;
} u_sad;

bool is_scene_cut() {
    float pixels = max(float(pc.low_w * pc.low_h), 1.0);
    return float(u_sad.sad_sum) / (pixels * 255.0) > pc.cut_thresh;
}
