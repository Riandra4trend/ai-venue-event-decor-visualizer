/**
 * GLSL ES 3.00 sources for the WebGL2 recolor renderer. The OKLab matrices are generated from the same
 * constants as the CPU path (`@/lib/color`), so both implement ARCHITECTURE §2.12 identically.
 *
 * Every zone takes its shading from the ORIGINAL pixel (`u_image`) and blends onto the running result
 * (`u_input`: the image itself in the first pass, the previous pass output afterwards), with the same
 * semantics as the backend's `recolor_many`. Up to MAX_ZONES_PER_PASS zones are applied per pass; sampler
 * arrays may only be indexed with constant expressions in GLSL ES 3.00, so the per-zone calls are unrolled.
 */
import { OKLAB_M1, OKLAB_M1_INV, OKLAB_M2, OKLAB_M2_INV } from '@/lib/color';

export const MAX_ZONES_PER_PASS = 8;

/** Texture units: 0 = original image, 1..8 = zone masks, 9 = blend input. */
export const INPUT_TEXTURE_UNIT = MAX_ZONES_PER_PASS + 1;

function f(v: number): string {
  return v.toFixed(10);
}

/** Row-major 3×3 → GLSL `mat3(...)` (GLSL constructors are column-major). */
function mat3(m: readonly number[]): string {
  const [a, b, c, d, e, g, h, i, j] = m as unknown as [number, number, number, number, number, number, number, number, number];
  return `mat3(${f(a)}, ${f(d)}, ${f(h)}, ${f(b)}, ${f(e)}, ${f(i)}, ${f(c)}, ${f(g)}, ${f(j)})`;
}

export const VERTEX_SHADER = `#version 300 es
in vec2 a_pos;
uniform float u_flip;
out vec2 v_uv;
void main() {
  // v = 0 at the top row of the image (textures are uploaded top row first, without flipping).
  v_uv = vec2(a_pos.x * 0.5 + 0.5, 0.5 - a_pos.y * 0.5);
  gl_Position = vec4(a_pos.x, a_pos.y * u_flip, 0.0, 1.0);
}
`;

const zoneCalls = Array.from(
  { length: MAX_ZONES_PER_PASS },
  (_, i) => `  if (u_count > ${i}) c = applyZone(c, L, texture(u_mask${i}, v_uv).r, u_target[${i}], u_params[${i}]);`,
).join('\n');

const maskUniforms = Array.from({ length: MAX_ZONES_PER_PASS }, (_, i) => `uniform sampler2D u_mask${i};`).join('\n');

export const FRAGMENT_SHADER = `#version 300 es
precision highp float;
precision highp int;

uniform sampler2D u_image;   // original pixels: source of the shading (lab.L)
uniform sampler2D u_input;   // running result the zones are blended onto
${maskUniforms}
uniform int u_count;
uniform vec4 u_target[${MAX_ZONES_PER_PASS}];  // (Lt, at, bt, Lmean)
uniform vec2 u_params[${MAX_ZONES_PER_PASS}];  // (strength, detail k)

in vec2 v_uv;
out vec4 outColor;

const mat3 M1 = ${mat3(OKLAB_M1)};
const mat3 M2INV = ${mat3(OKLAB_M2_INV)};
const mat3 M1INV = ${mat3(OKLAB_M1_INV)};
const vec3 N0 = vec3(${f(OKLAB_M2[0])}, ${f(OKLAB_M2[1])}, ${f(OKLAB_M2[2])});

vec3 srgbToLinear(vec3 c) {
  vec3 lo = c / 12.92;
  vec3 hi = pow((c + 0.055) / 1.055, vec3(2.4));
  return mix(hi, lo, vec3(lessThanEqual(c, vec3(0.04045))));
}

vec3 linearToSrgb(vec3 c) {
  vec3 lo = 12.92 * c;
  vec3 hi = 1.055 * pow(max(c, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055;
  return mix(hi, lo, vec3(lessThanEqual(c, vec3(0.0031308))));
}

float oklabL(vec3 srgb) {
  vec3 lms = M1 * srgbToLinear(srgb);
  return dot(N0, pow(max(lms, vec3(0.0)), vec3(1.0 / 3.0)));
}

vec3 applyZone(vec3 c, float L, float maskValue, vec4 target, vec2 params) {
  float m = clamp(maskValue, 0.0, 1.0) * params.x;
  if (m <= 0.0) return c;
  float L2 = clamp(target.x + (L - target.w) * params.y, 0.0, 1.0);
  vec3 t = M2INV * vec3(L2, target.y, target.z);
  vec3 rec = clamp(M1INV * (t * t * t), 0.0, 1.0);
  return mix(c, linearToSrgb(rec), m);
}

void main() {
  float L = oklabL(texture(u_image, v_uv).rgb);
  vec4 base = texture(u_input, v_uv);
  vec3 c = base.rgb;
${zoneCalls}
  outColor = vec4(c, base.a);
}
`;
