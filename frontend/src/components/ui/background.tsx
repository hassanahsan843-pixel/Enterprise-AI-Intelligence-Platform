import { WaterSurface } from "./water";

/** The background behind every page: an interactive WebGL water surface over drifting colour
 * fields, a faint grid and grain. Without WebGL2, or with reduced motion, the CSS aurora alone
 * shows. */
export function Aurora({ intense = false }: { intense?: boolean }) {
  const opacity = intense ? "opacity-70" : "opacity-40";
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top,color-mix(in_oklab,var(--primary)_14%,var(--background))_0%,var(--background)_60%)]" />
      <div className={`absolute inset-0 ${opacity}`}>
        <div
          className="absolute -top-1/3 -left-1/4 size-[70vmax] rounded-full blur-[110px]"
          style={{
            background: "radial-gradient(circle, rgb(124 92 255 / 0.55), transparent 60%)",
            animation: "aurora 26s ease-in-out infinite",
          }}
        />
        <div
          className="absolute -top-1/4 right-[-30%] size-[60vmax] rounded-full blur-[120px]"
          style={{
            background: "radial-gradient(circle, rgb(34 211 238 / 0.35), transparent 60%)",
            animation: "aurora 32s ease-in-out infinite reverse",
          }}
        />
        <div
          className="absolute bottom-[-40%] left-1/4 size-[55vmax] rounded-full blur-[120px]"
          style={{
            background: "radial-gradient(circle, rgb(79 140 255 / 0.4), transparent 60%)",
            animation: "aurora 38s ease-in-out infinite",
          }}
        />
      </div>
      <WaterSurface intensity={intense ? 1 : 0.6} />
      <div className="grid-bg absolute inset-0 opacity-60" />
      <div
        className="absolute inset-0 opacity-[0.035] mix-blend-overlay"
        style={{
          backgroundImage:
            "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='3'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E\")",
        }}
      />
    </div>
  );
}

/** The product mark: a slowly turning gradient ring around a glowing core. */
export function Logo({ size = 32 }: { size?: number }) {
  return (
    <span className="relative inline-grid place-items-center" style={{ width: size, height: size }}>
      <span
        className="absolute inset-0 rounded-[30%]"
        style={{
          background: "conic-gradient(from 0deg, #8b6bff, #4f8cff, #22d3ee, #8b6bff)",
          animation: "spin-slow 8s linear infinite",
        }}
      />
      <span className="absolute inset-[2px] rounded-[28%] bg-[var(--background-2)]" />
      <span
        className="relative rounded-full"
        style={{
          width: size * 0.36,
          height: size * 0.36,
          background: "var(--brand)",
          boxShadow: "0 0 18px rgb(124 92 255 / 0.9)",
        }}
      />
    </span>
  );
}
