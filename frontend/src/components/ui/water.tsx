"use client";

import { useEffect, useRef } from "react";

/* An interactive water surface in WebGL2.
 *
 * A height field is simulated on the GPU with the discrete wave equation (two half-float
 * textures, swapped every step). The pointer pushes the surface as it moves, a click drops a
 * stone, and small raindrops keep it alive. The render pass turns the height into normals and
 * uses them to refract a colour field, add caustics, a specular highlight and a fresnel rim.
 *
 * It costs one full-screen draw plus a small simulation per frame, pauses when the tab is
 * hidden, and renders nothing (leaving the CSS background) without WebGL2 or with reduced
 * motion. */

const VERTEX = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const SIMULATE = `#version 300 es
precision highp float;
uniform sampler2D uState;
uniform vec2 uTexel;
uniform vec4 uDrop;   // xy position (uv), z strength, w radius
uniform float uAspect;
in vec2 vUv;
out vec4 outColor;
void main() {
  vec4 s = texture(uState, vUv);
  float l = texture(uState, vUv - vec2(uTexel.x, 0.0)).r;
  float r = texture(uState, vUv + vec2(uTexel.x, 0.0)).r;
  float d = texture(uState, vUv - vec2(0.0, uTexel.y)).r;
  float u = texture(uState, vUv + vec2(0.0, uTexel.y)).r;
  float h = (l + r + u + d) * 0.5 - s.g;   // wave equation: neighbours minus previous
  h *= 0.986;                               // damping
  vec2 p = vUv - uDrop.xy;
  p.x *= uAspect;
  h += uDrop.z * (1.0 - smoothstep(0.0, uDrop.w, length(p)));
  outColor = vec4(clamp(h, -2.0, 2.0), s.r, 0.0, 1.0);
}`;

const RENDER = `#version 300 es
precision highp float;
uniform sampler2D uState;
uniform vec2 uTexel;
uniform vec2 uResolution;
uniform float uTime;
uniform float uIntensity;
in vec2 vUv;
out vec4 outColor;

float height(vec2 uv) { return texture(uState, uv).r; }

float swell(vec2 p, float t) {
  return sin(p.x * 2.3 + t * 0.55) * 0.5
       + sin(p.y * 3.1 - t * 0.45 + p.x * 1.2) * 0.4
       + sin((p.x - p.y) * 5.0 + t * 0.9) * 0.15;
}

float blob(vec2 uv, vec2 centre, float radius, float aspect) {
  vec2 d = uv - centre;
  d.x *= aspect;
  return exp(-dot(d, d) / (radius * radius));
}

float caustics(vec2 p, float t) {
  float v = 0.0;
  for (int i = 0; i < 3; i++) {
    float fi = float(i);
    p += vec2(sin(p.y * 1.7 + t * 0.35 + fi), cos(p.x * 1.4 - t * 0.3 + fi * 1.9)) * 0.55;
    v += 1.0 / (1.0 + 28.0 * abs(sin(p.x) + sin(p.y)));
  }
  return v / 3.0;
}

void main() {
  float aspect = uResolution.x / uResolution.y;
  vec2 uv = vUv;

  // Slope of the simulated ripples plus a slow procedural swell.
  float gx = height(uv + vec2(uTexel.x, 0.0)) - height(uv - vec2(uTexel.x, 0.0));
  float gy = height(uv + vec2(0.0, uTexel.y)) - height(uv - vec2(0.0, uTexel.y));
  vec2 p = uv * vec2(aspect, 1.0) * 1.6;
  float e = 0.02;
  float s0 = swell(p, uTime);
  vec2 sg = vec2(swell(p + vec2(e, 0.0), uTime) - s0, swell(p + vec2(0.0, e), uTime) - s0) / e;
  vec3 n = normalize(vec3(-(gx * 3.2 + sg.x * 0.012), -(gy * 3.2 + sg.y * 0.012), 1.0));

  // Refract the colour field below the surface.
  vec2 r = uv + n.xy * 0.09;
  float t = uTime;
  vec3 col = vec3(0.043, 0.059, 0.094);
  col += vec3(0.21, 0.39, 0.91) * 0.05 * blob(r, vec2(0.12 + 0.06 * sin(t * 0.07), 0.92), 0.55, aspect);
  col += vec3(0.30, 0.44, 0.78) * 0.03 * blob(r, vec2(0.98, 0.78 + 0.08 * cos(t * 0.09)), 0.48, aspect);
  col += vec3(0.18, 0.30, 0.66) * 0.04 * blob(r, vec2(0.45 + 0.1 * sin(t * 0.05), -0.08), 0.62, aspect);

  // Light on the floor, focused by the waves.
  float c = caustics(r * vec2(aspect, 1.0) * 4.0, t);
  col += vec3(0.35, 0.55, 1.0) * c * 0.09 * uIntensity;

  // Highlights on the surface itself.
  vec3 light = normalize(vec3(-0.35, 0.55, 0.85));
  vec3 halfway = normalize(light + vec3(0.0, 0.0, 1.0));
  float spec = pow(max(dot(n, halfway), 0.0), 160.0);
  col += vec3(0.85, 0.92, 1.0) * spec * 0.55 * uIntensity;
  col += vec3(0.40, 0.54, 0.95) * pow(1.0 - n.z, 1.6) * 1.4 * uIntensity;

  // Keep the edges and the reading area calm.
  vec2 v = uv - 0.5;
  col *= 1.0 - dot(v, v) * 0.15;
  outColor = vec4(col, 1.0);
}`;

type Program = { program: WebGLProgram; uniforms: Record<string, WebGLUniformLocation | null> };

function compile(gl: WebGL2RenderingContext, fragment: string, names: string[]): Program | null {
  const shader = (type: number, source: string) => {
    const s = gl.createShader(type)!;
    gl.shaderSource(s, source);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      console.warn("water shader:", gl.getShaderInfoLog(s));
      return null;
    }
    return s;
  };
  const vs = shader(gl.VERTEX_SHADER, VERTEX);
  const fs = shader(gl.FRAGMENT_SHADER, fragment);
  if (!vs || !fs) return null;
  const program = gl.createProgram()!;
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  return {
    program,
    uniforms: Object.fromEntries(names.map((name) => [name, gl.getUniformLocation(program, name)])),
  };
}

function target(gl: WebGL2RenderingContext, width: number, height: number) {
  const texture = gl.createTexture()!;
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.HALF_FLOAT, null);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const framebuffer = gl.createFramebuffer()!;
  gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
  gl.clearColor(0, 0, 0, 1);
  gl.clear(gl.COLOR_BUFFER_BIT);
  return { texture, framebuffer };
}

/** Full-screen interactive water. `intensity` scales highlights: about 0.6 behind working
 * pages, 1 on the sign-in hero. Stays invisible when it cannot run. */
export function WaterSurface({ intensity = 0.6 }: { intensity?: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const report = (ok: boolean) => {
      element.style.opacity = ok ? "1" : "0";
    };
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return report(false);
    const gl = element.getContext("webgl2", { antialias: false, alpha: false, powerPreference: "low-power" });
    if (!gl || !(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"))) {
      return report(false);
    }
    const simulate = compile(gl, SIMULATE, ["uState", "uTexel", "uDrop", "uAspect"]);
    const render = compile(gl, RENDER, ["uState", "uTexel", "uResolution", "uTime", "uIntensity"]);
    if (!simulate || !render) return report(false);

    let width = 0;
    let height = 0;
    let simWidth = 0;
    let simHeight = 0;
    let targets: ReturnType<typeof target>[] = [];
    const resize = () => {
      const scale = Math.min(window.devicePixelRatio || 1, 1.5);
      width = Math.max(1, Math.floor(element.clientWidth * scale));
      height = Math.max(1, Math.floor(element.clientHeight * scale));
      element.width = width;
      element.height = height;
      // The simulation runs at a fixed, small size whatever the screen.
      const long = 320;
      const aspect = width / height;
      simWidth = aspect >= 1 ? long : Math.round(long * aspect);
      simHeight = aspect >= 1 ? Math.round(long / aspect) : long;
      for (const t of targets) {
        gl.deleteTexture(t.texture);
        gl.deleteFramebuffer(t.framebuffer);
      }
      targets = [target(gl, simWidth, simHeight), target(gl, simWidth, simHeight)];
    };
    resize();

    const pointer = { x: -1, y: -1, px: -1, py: -1, down: 0 };
    const move = (event: PointerEvent) => {
      pointer.x = event.clientX / window.innerWidth;
      pointer.y = 1 - event.clientY / window.innerHeight;
    };
    const press = () => {
      pointer.down = 1;
    };
    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("pointerdown", press, { passive: true });
    window.addEventListener("resize", resize);

    let frame = 0;
    let last = performance.now();
    let rain = 0;
    let lost = false;
    const lose = (event: Event) => {
      event.preventDefault();
      lost = true;
      cancelAnimationFrame(frame);
      report(false);
    };
    element.addEventListener("webglcontextlost", lose);

    const step = (drop: [number, number, number, number]) => {
      const [read, write] = targets;
      gl.bindFramebuffer(gl.FRAMEBUFFER, write.framebuffer);
      gl.viewport(0, 0, simWidth, simHeight);
      gl.useProgram(simulate.program);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, read.texture);
      gl.uniform1i(simulate.uniforms.uState, 0);
      gl.uniform2f(simulate.uniforms.uTexel, 1 / simWidth, 1 / simHeight);
      gl.uniform4f(simulate.uniforms.uDrop, ...drop);
      gl.uniform1f(simulate.uniforms.uAspect, simWidth / simHeight);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      targets = [write, read];
    };

    const loop = (now: number) => {
      if (lost) return;
      frame = requestAnimationFrame(loop);
      if (document.hidden) return;
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;

      // The pointer pushes the water in proportion to how fast it moves.
      let drop: [number, number, number, number] = [0, 0, 0, 0.02];
      if (pointer.x >= 0) {
        const speed = pointer.px < 0 ? 0 : Math.hypot(pointer.x - pointer.px, pointer.y - pointer.py);
        const strength = pointer.down ? 1.2 : Math.min(speed * 18, 0.5);
        drop = [pointer.x, pointer.y, strength, pointer.down ? 0.05 : 0.022];
        pointer.px = pointer.x;
        pointer.py = pointer.y;
        pointer.down = 0;
      }
      step(drop);
      rain -= dt;
      if (rain <= 0) {
        rain = 0.35 + Math.random() * 0.9;
        step([Math.random(), Math.random(), 0.35 + Math.random() * 0.35, 0.012 + Math.random() * 0.012]);
      } else {
        step([0, 0, 0, 0.02]);
      }

      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, width, height);
      gl.useProgram(render.program);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, targets[0].texture);
      gl.uniform1i(render.uniforms.uState, 0);
      gl.uniform2f(render.uniforms.uTexel, 1 / simWidth, 1 / simHeight);
      gl.uniform2f(render.uniforms.uResolution, width, height);
      gl.uniform1f(render.uniforms.uTime, now / 1000);
      gl.uniform1f(render.uniforms.uIntensity, intensity);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    frame = requestAnimationFrame(loop);
    report(true);

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerdown", press);
      window.removeEventListener("resize", resize);
      element.removeEventListener("webglcontextlost", lose);
      for (const t of targets) {
        gl.deleteTexture(t.texture);
        gl.deleteFramebuffer(t.framebuffer);
      }
      gl.deleteProgram(simulate.program);
      gl.deleteProgram(render.program);
    };
  }, [intensity]);

  return (
    <canvas
      ref={canvas}
      aria-hidden
      className="water absolute inset-0 size-full transition-opacity duration-1000"
      style={{ opacity: 0 }}
    />
  );
}
