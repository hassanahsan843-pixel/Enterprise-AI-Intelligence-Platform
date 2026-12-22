"use client";

import { useEffect, useRef } from "react";

/* The company's library as a 3D scene, in plain WebGL2 (no 3D library to download).
 *
 * 180 sheets of paper are drawn in one instanced call. The vertex shader works out where each
 * one is from its number alone and turns it between four arrangements as `phase` goes 0 to 3:
 *   0  loose pages drifting        1  read and indexed, a tidy wall
 *   2  pages this person may not open turn their backs
 *   3  the three pages that answer come forward, their passage highlighted
 *
 * It draws only while on screen and in a visible tab. With reduced motion it draws still
 * pictures instead: one per phase, no drift and no pointer tilt. Without WebGL2 nothing shows
 * and the page reads the same.
 *
 * On a slow machine it steps its resolution down, and if that is not enough it stops drifting
 * and redraws only on scroll, so the page itself stays quick. */

const COLUMNS = 4;
const ROWS = 6;
const SHEETS = 180;

/** Frames are judged in batches of this many. */
const BATCH = 12;
/** Slower than this many milliseconds a frame (30 a second) is too slow. */
const SLOW = 34;
/** Longer than this is a browser holding back a page in the background, not a slow machine. */
const HELD_BACK = 250;

/** What to do after a batch of frames: the next resolution, or 0 to stop the animation. */
export function nextQuality(quality: number, averageMs: number): number {
  if (averageMs <= SLOW) return quality;
  return quality > 0.5 ? Math.max(0.5, quality * 0.7) : 0;
}

const VERTEX = `#version 300 es
precision highp float;
uniform float uTime, uPhase, uAspect, uZoom;
uniform vec2 uShift, uTilt;
out vec2 vUv;
out vec3 vNormal, vEye;
flat out float vSeed, vPicked, vFade;  // one value per sheet

float hash(float n) { return fract(sin(n * 127.1 + 311.7) * 43758.5453); }
mat3 rx(float a) { float c = cos(a), s = sin(a); return mat3(1,0,0, 0,c,s, 0,-s,c); }
mat3 ry(float a) { float c = cos(a), s = sin(a); return mat3(c,0,-s, 0,1,0, s,0,c); }
mat3 rz(float a) { float c = cos(a), s = sin(a); return mat3(c,s,0, -s,c,0, 0,0,1); }
const vec2 CORNER[6] = vec2[6](vec2(0,0), vec2(1,0), vec2(1,1), vec2(0,0), vec2(1,1), vec2(0,1));

void main() {
  int cell = gl_VertexID / 6;
  vec2 q = (vec2(cell % ${COLUMNS}, cell / ${COLUMNS}) + CORNER[gl_VertexID % 6]) / vec2(${COLUMNS}.0, ${ROWS}.0);
  float i = float(gl_InstanceID);
  float a = hash(i), b = hash(i + 41.0), c = hash(i + 83.0), d = hash(i + 131.0), e = hash(i + 197.0);

  // Each sheet starts its move a little after the one before.
  float index = smoothstep(d * 0.45, d * 0.45 + 0.5, uPhase);
  float access = smoothstep(b * 0.45, b * 0.45 + 0.5, uPhase - 1.0);
  float answer = smoothstep(c * 0.3, c * 0.3 + 0.6, uPhase - 2.0);

  // Which of the three answering pages this is: -1, 0, 1, or none.
  float k = i == 63.0 ? -1.0 : i == 82.0 ? 0.0 : i == 101.0 ? 1.0 : 9.0;
  float picked = k < 2.0 ? 1.0 : 0.0;
  float denied = picked > 0.5 ? 0.0 : step(0.5, e);

  vec3 loose = vec3((a - 0.5) * 6.0, (b - 0.5) * 6.4, (c - 0.5) * 4.6);
  loose += 0.16 * vec3(sin(uTime * 0.3 + a * 40.0), cos(uTime * 0.26 + b * 40.0), sin(uTime * 0.2 + c * 40.0));
  vec3 looseTurn = vec3((b - 0.5) * 1.8, (c - 0.5) * 5.6, (a - 0.5) * 1.3)
                 + uTime * vec3(0.05, 0.12, 0.03) * (d - 0.5) * 2.0;

  vec3 wall = vec3((mod(i, 15.0) - 7.0) * 0.45, (5.5 - floor(i / 15.0)) * 0.6, 0.0);
  wall.z += 0.05 * sin(uTime * 0.8 + wall.x * 1.4 + wall.y);

  vec3 at = mix(loose, wall, index);
  vec3 turn = mix(looseTurn, vec3(0.0), index);
  float size = mix(0.62, 0.52, index);
  turn.y += 3.14159265 * denied * access;
  at.z -= 0.55 * denied * access + 2.6 * (1.0 - picked) * answer;
  if (picked > 0.5) {
    at = mix(at, vec3(k * 1.28, -abs(k) * 0.16, 1.5 - abs(k) * 0.4), answer);
    turn += answer * vec3(0.0, -k * 0.22 + 6.2831853, -k * 0.07);
    size = mix(size, 1.75, answer);
  }

  // The paper itself: a gentle curl that flattens on the wall.
  vec3 p = vec3((q - 0.5) * vec2(0.74, 1.0), 0.0);
  float curl = mix(0.10 + 0.12 * e, 0.012, index);
  float s = q.x * 3.14159265;
  p.z = sin(s) * curl;
  vec3 n = normalize(vec3(-cos(s) * curl * 4.2, 0.0, 1.0));

  mat3 own = ry(turn.y) * rx(turn.x) * rz(turn.z);
  float lean = mix(0.0, 1.0, index) * (1.0 - answer);
  mat3 group = rx(uTilt.y - 0.10 * lean) * ry(uTilt.x - 0.42 * lean);
  vec3 world = group * (own * p * size + at);
  vec3 eye = world - vec3(0.0, 0.0, 9.0);

  float f = 2.75 * uZoom;
  // Perspective with the near plane at 1 and the far plane at 40.
  gl_Position = vec4(eye.x * f / uAspect, eye.y * f, (-41.0 * eye.z - 80.0) / 39.0, -eye.z);
  gl_Position.xy += uShift * gl_Position.w;
  vUv = q;
  vNormal = group * own * n;
  vEye = eye;
  vSeed = a;
  vPicked = picked > 0.5 ? answer : (step(0.86, c) * (1.0 - access) * 0.85);
  vFade = max(0.62 * (1.0 - picked) * answer, 0.45 * denied * access);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
uniform vec3 uPaper, uInk, uBack, uMark, uGround;
in vec2 vUv;
in vec3 vNormal, vEye;
flat in float vSeed, vPicked, vFade;
out vec4 outColor;
float hash(float n) { return fract(sin(n * 91.7 + vSeed * 517.3) * 43758.5453); }

void main() {
  vec3 view = normalize(-vEye);
  vec3 n = normalize(vNormal);
  bool front = dot(n, view) > 0.0;
  if (!front) n = -n;
  vec3 col = front ? uPaper : uBack;

  if (front) {
    vec2 uv = vec2(vUv.x, 1.0 - vUv.y);
    float inside = step(0.12, uv.x);
    float title = inside * step(uv.x, 0.4 + 0.3 * hash(3.0)) * step(0.10, uv.y) * step(uv.y, 0.145);
    float row = floor((uv.y - 0.22) / 0.062);
    float within = fract((uv.y - 0.22) / 0.062);
    float body = step(0.22, uv.y) * step(uv.y, 0.90);
    float gap = step(0.14, hash(row + 20.0));                 // paragraph breaks
    float reach = 0.88 - 0.42 * step(0.72, hash(row + 7.0)) * hash(row + 5.0);
    float line = inside * body * gap * step(uv.x, reach) * step(0.30, within) * step(within, 0.66);
    // The highlighted passage: two lines, swept in from the left.
    float first = 4.0 + floor(vSeed * 4.0);
    float stroke = step(first, row) * step(row, first + 1.0) * step(0.09, uv.x)
                 * step(uv.x, 0.09 + 0.82 * vPicked);
    // Far away the lines blur into grey instead of flickering.
    float detail = 1.0 - smoothstep(0.012, 0.045, fwidth(uv.y));
    col = mix(col, uMark, stroke);
    col = mix(col, uInk, line * mix(0.3, 0.78, detail));
    col = mix(col, uInk * 0.6, title * 0.9);
  }

  float light = 0.70 + 0.36 * max(dot(n, normalize(vec3(-0.45, 0.65, 0.75))), 0.0);
  col *= light;
  float depth = smoothstep(7.5, 13.5, -vEye.z) * 0.7;
  outColor = vec4(mix(col, uGround, clamp(max(depth, vFade), 0.0, 0.94)), 1.0);
}`;

const UNIFORMS = [
  "uTime", "uPhase", "uAspect", "uZoom", "uShift", "uTilt",
  "uPaper", "uInk", "uBack", "uMark", "uGround",
] as const;

/** "#rrggbb" to three numbers from 0 to 1. Also "#rgb": the CSS build shortens #ffffff to #fff. */
export function rgb(hex: string): [number, number, number] {
  const digits = hex.trim().replace("#", "");
  const value = parseInt(digits.length === 3 ? digits.replace(/./g, "$&$&") : digits, 16);
  return [((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255];
}

export type Placement = { x: number; y: number; zoom: number };

function build(gl: WebGL2RenderingContext): WebGLProgram | null {
  const program = gl.createProgram()!;
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (gl.getProgramParameter(program, gl.LINK_STATUS)) return program;
  if (!gl.isContextLost()) console.warn("library scene:", gl.getProgramInfoLog(program));
  return null;
}

export function LibraryScene({
  phase = () => 0,
  place,
  className = "",
}: {
  /** Read every frame: 0 (loose pages) to 3 (the answer). Must be a stable function. */
  phase?: () => number;
  /** Where the scene sits, in half-screens from the centre. Must be a stable function. */
  place: (phase: number, aspect: number) => Placement;
  className?: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const gl = element.getContext("webgl2", { antialias: true, alpha: true, powerPreference: "low-power" });
    if (!gl) return;
    const program = build(gl);
    if (!program) return;
    const at = Object.fromEntries(UNIFORMS.map((name) => [name, gl.getUniformLocation(program, name)]));
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    const light = window.matchMedia("(prefers-color-scheme: light)");

    let quality = 1;
    const resize = () => {
      const scale = Math.min(window.devicePixelRatio || 1, 1.75) * (quality || 0.75);
      element.width = Math.max(1, Math.round(element.clientWidth * scale));
      element.height = Math.max(1, Math.round(element.clientHeight * scale));
      gl.viewport(0, 0, element.width, element.height);
    };
    const paint = () => {
      const style = getComputedStyle(document.documentElement);
      gl.useProgram(program);
      for (const [uniform, token] of [
        ["uPaper", "--paper"], ["uInk", "--paper-ink"], ["uBack", "--paper-back"],
        ["uMark", "--mark"], ["uGround", "--background"],
      ]) {
        gl.uniform3f(at[uniform], ...rgb(style.getPropertyValue(token)));
      }
    };

    let frame = 0;
    let visible = false;
    let shown = phase();
    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };

    const draw = (now: number) => {
      const goal = phase();
      if (still.matches) {
        shown = Math.round(goal);
        pointer.x = pointer.y = 0;
      } else if (!quality) {
        shown = goal;
      } else {
        shown += (goal - shown) * 0.12; // trails the scroll a little, so wheel steps feel smooth
        pointer.x += (pointer.tx - pointer.x) * 0.05;
        pointer.y += (pointer.ty - pointer.y) * 0.05;
      }
      const aspect = element.width / element.height;
      const { x, y, zoom } = place(shown, aspect);
      gl.enable(gl.DEPTH_TEST);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.useProgram(program);
      gl.uniform1f(at.uTime, still.matches || !quality ? 0 : now / 1000);
      gl.uniform1f(at.uPhase, shown);
      gl.uniform1f(at.uAspect, aspect);
      gl.uniform1f(at.uZoom, zoom);
      gl.uniform2f(at.uShift, x, y);
      gl.uniform2f(at.uTilt, pointer.x * 0.22, pointer.y * 0.14);
      gl.drawArraysInstanced(gl.TRIANGLES, 0, COLUMNS * ROWS * 6, SHEETS);
    };
    let last = 0;
    let spent = 0;
    let counted = 0;
    const loop = (now: number) => {
      const took = now - last;
      last = now;
      if (took < HELD_BACK) {
        spent += took;
        counted += 1;
      }
      if (counted === BATCH) {
        const next = nextQuality(quality, spent / BATCH);
        spent = counted = 0;
        if (next !== quality) {
          quality = next;
          resize();
        }
      }
      draw(now);
      if (quality) frame = requestAnimationFrame(loop);
    };
    // Runs the loop only when it would be seen; when still, draws once per change.
    const update = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      if (!visible || document.hidden || gl.isContextLost()) return;
      last = spent = counted = 0;
      if (still.matches || !quality) frame = requestAnimationFrame(draw);
      else frame = requestAnimationFrame(loop);
    };
    const refresh = () => {
      paint();
      update();
    };
    const move = (event: PointerEvent) => {
      pointer.tx = (event.clientX / window.innerWidth) * 2 - 1;
      pointer.ty = (event.clientY / window.innerHeight) * 2 - 1;
    };
    const scroll = () => (still.matches || !quality) && update();
    const lose = (event: Event) => {
      event.preventDefault();
      cancelAnimationFrame(frame);
      element.style.opacity = "0";
    };

    const sized = new ResizeObserver(() => {
      resize();
      update();
    });
    const seen = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      update();
    });
    resize();
    paint();
    sized.observe(element);
    seen.observe(element);
    element.style.opacity = "1";
    element.addEventListener("webglcontextlost", lose);
    document.addEventListener("visibilitychange", update);
    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("scroll", scroll, { passive: true });
    window.addEventListener("eap-theme", refresh);
    light.addEventListener("change", refresh);
    still.addEventListener("change", update);
    return () => {
      cancelAnimationFrame(frame);
      sized.disconnect();
      seen.disconnect();
      element.removeEventListener("webglcontextlost", lose);
      document.removeEventListener("visibilitychange", update);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("scroll", scroll);
      window.removeEventListener("eap-theme", refresh);
      light.removeEventListener("change", refresh);
      still.removeEventListener("change", update);
      gl.deleteProgram(program);
    };
  }, [phase, place]);

  return (
    <canvas
      ref={canvas}
      aria-hidden
      className={`pointer-events-none size-full transition-opacity duration-1000 ${className}`}
      style={{ opacity: 0 }}
    />
  );
}
