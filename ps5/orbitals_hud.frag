#version 450
layout(location = 0) in vec2 uv;
layout(location = 0) out vec4 o;
layout(set = 0, binding = 0) uniform sampler2D hud_tex;
layout(push_constant) uniform PC { vec4 rect; vec4 misc; vec4 sharp; } pc;
void main() {
    o = texture(hud_tex, uv);
}
