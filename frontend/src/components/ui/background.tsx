import { WaterSurface } from "./water";

/** The quiet ground behind the working pages: a slow water surface that answers the pointer.
 * Without WebGL2, or with reduced motion, the plain background shows. */
export function Backdrop() {
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
      <WaterSurface intensity={0.35} />
    </div>
  );
}

/** The product mark: a page with one highlighted line. It turns over when its link is hovered. */
export function Logo({ size = 32 }: { size?: number }) {
  return (
    <svg
      aria-hidden
      viewBox="0 0 32 32"
      width={size}
      height={size}
      className="shrink-0 transition-transform duration-700 ease-out group-hover/brand:[transform:rotateY(180deg)]"
    >
      <rect width="32" height="32" rx="7" fill="var(--primary)" />
      <path d="M9 6.5h10l4.5 4.5v14.5H9z" fill="#fff" />
      <path d="M19 6.5V11h4.5z" fill="#b9caf8" />
      <path d="M12 13h5M12 21.5h8" stroke="#8e9dbd" strokeWidth="1.8" />
      <path d="M11 17.25h10.5" stroke="#ffd24a" strokeWidth="3.4" />
    </svg>
  );
}
