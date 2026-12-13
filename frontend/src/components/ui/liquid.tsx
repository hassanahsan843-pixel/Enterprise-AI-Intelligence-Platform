"use client";

import { motion, type HTMLMotionProps } from "motion/react";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

/* Liquid hover: while the pointer is over an element, a sheen of colour beneath its content
 * ripples like water (an SVG turbulence field displacing it), a glow follows the pointer and a
 * press sends out a ring. Text is never distorted, so it stays readable. The animation loop runs
 * only while the effect is visible, and the distortion is skipped when motion is reduced. */

type Ripple = { id: number; x: number; y: number };

export function useLiquid({ strength = 26 }: { strength?: number } = {}) {
  const id = `liquid-${useId().replace(/:/g, "")}`;
  const turbulence = useRef<SVGFETurbulenceElement>(null);
  const displacement = useRef<SVGFEDisplacementMapElement>(null);
  const sheen = useRef<HTMLSpanElement>(null);
  const hovered = useRef(false);
  const frame = useRef(0);
  const scale = useRef(0);
  const [ripples, setRipples] = useState<Ripple[]>([]);

  // The loop lives in a ref so it can schedule itself; it reads the latest strength each frame.
  const strengthRef = useRef(strength);
  const tick = useRef<(now: number) => void>(() => {});
  useEffect(() => {
    strengthRef.current = strength;
    tick.current = (now: number) => {
      const goal = hovered.current ? strengthRef.current : 0;
      scale.current += (goal - scale.current) * 0.08;
      const t = now / 1000;
      turbulence.current?.setAttribute(
        "baseFrequency",
        `${(0.011 + Math.sin(t * 0.9) * 0.003).toFixed(4)} ${(0.018 + Math.cos(t * 0.7) * 0.004).toFixed(4)}`,
      );
      displacement.current?.setAttribute("scale", scale.current.toFixed(2));
      if (hovered.current || scale.current > 0.2) {
        frame.current = requestAnimationFrame(tick.current);
      } else {
        frame.current = 0;
        if (sheen.current) sheen.current.style.filter = "none";
      }
    };
  }, [strength]);

  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const place = (event: ReactPointerEvent<HTMLElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    event.currentTarget.style.setProperty("--lx", `${event.clientX - box.left}px`);
    event.currentTarget.style.setProperty("--ly", `${event.clientY - box.top}px`);
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };

  const handlers = {
    onPointerEnter: (event: ReactPointerEvent<HTMLElement>) => {
      place(event);
      hovered.current = true;
      if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
      if (sheen.current) sheen.current.style.filter = `url(#${id})`;
      if (!frame.current) frame.current = requestAnimationFrame(tick.current);
    },
    onPointerMove: place,
    onPointerLeave: () => {
      hovered.current = false;
    },
    onPointerDown: (event: ReactPointerEvent<HTMLElement>) => {
      const { x, y } = place(event);
      const ripple = { id: performance.now(), x, y };
      setRipples((current) => [...current.slice(-3), ripple]);
      window.setTimeout(() => setRipples((current) => current.filter((r) => r !== ripple)), 800);
    },
  };

  const layer = (
    <>
      <svg aria-hidden width="0" height="0" className="pointer-events-none absolute">
        <filter id={id} x="-20%" y="-20%" width="140%" height="140%">
          <feTurbulence ref={turbulence} type="fractalNoise" baseFrequency="0.011 0.018" numOctaves={2} seed={7} result="noise" />
          <feDisplacementMap ref={displacement} in="SourceGraphic" in2="noise" scale="0" xChannelSelector="R" yChannelSelector="G" />
        </filter>
      </svg>
      <span aria-hidden className="liquid-sheen" ref={sheen} />
      <span aria-hidden className="liquid-glow" />
      {ripples.map((r) => (
        <span key={r.id} aria-hidden className="liquid-ripple" style={{ left: r.x, top: r.y }} />
      ))}
    </>
  );

  return { handlers, layer };
}

/** A glass card with the liquid hover. */
export function LiquidCard({
  children,
  className = "",
  strength,
  ...rest
}: { children: ReactNode; className?: string; strength?: number } & HTMLMotionProps<"div">) {
  const liquid = useLiquid({ strength });
  return (
    <motion.div {...rest} {...liquid.handlers} className={`card liquid ${className}`}>
      {liquid.layer}
      <div className="relative">{children}</div>
    </motion.div>
  );
}

/** A button with the liquid hover. `variant` picks the existing button styles. */
export function LiquidButton({
  children,
  className = "",
  variant = "primary",
  ...rest
}: {
  children: ReactNode;
  className?: string;
  variant?: "primary" | "ghost";
} & HTMLMotionProps<"button">) {
  const liquid = useLiquid({ strength: 18 });
  return (
    <motion.button
      whileTap={{ scale: 0.96 }}
      {...rest}
      {...liquid.handlers}
      className={`btn-${variant} liquid ${className}`}
    >
      {liquid.layer}
      <span className="relative inline-flex items-center gap-2">{children}</span>
    </motion.button>
  );
}
