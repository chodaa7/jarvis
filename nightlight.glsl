precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;

// Jarvis "night light" za Hyprland: manje plave i malo manje zelene
void main() {
    vec4 c = texture2D(tex, v_texcoord);
    gl_FragColor = vec4(c.r, c.g * 0.85, c.b * 0.6, c.a);
}
