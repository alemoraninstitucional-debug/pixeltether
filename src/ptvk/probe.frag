#version 450
layout(set=0,binding=0) uniform U{ vec4 c; } u; layout(set=0,binding=1) uniform sampler2D t;
layout(location=0) in vec2 uv; layout(location=0) out vec4 o;
void main(){ o=u.c*texture(t,uv); }
