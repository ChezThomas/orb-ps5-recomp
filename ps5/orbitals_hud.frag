#version 450
layout(location = 0) in vec2 uv;
layout(location = 0) out vec4 o;
layout(set = 0, binding = 0) uniform sampler2D hud_tex;
void main() {
    o = texture(hud_tex, uv);
}
