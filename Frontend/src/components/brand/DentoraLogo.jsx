import React from "react";
import { BRAND } from "../../brand";

const SIZE_MAP = {
  small: {
    box: "h-8 w-8 rounded-[10px]",
    svg: "h-5 w-5",
    word: "text-[1.125rem]",
    tagline: "text-[0.6875rem]",
    gap: "gap-2.5",
  },
  medium: {
    box: "h-10 w-10 rounded-[12px]",
    svg: "h-6 w-6",
    word: "text-[1.375rem]",
    tagline: "text-[0.75rem]",
    gap: "gap-3",
  },
  large: {
    box: "h-12 w-12 rounded-[14px]",
    svg: "h-7 w-7",
    word: "text-[1.75rem]",
    tagline: "text-[0.875rem]",
    gap: "gap-3.5",
  },
};

/**
 * Reusable Dentora brand logo featuring a minimal inline SVG tooth silhouette
 * with a subtle integrated smile (lucide-react@0.454.0 has no Tooth icon).
 * Variants: "default" | "light" (for dark/teal backgrounds) | "mark" (icon only)
 */
export function DentoraLogo({
  className = "",
  size = "medium",
  variant = "default",
  tagline = false,
  showWordmark = true,
}) {
  const s = SIZE_MAP[size] || SIZE_MAP.medium;
  const isLight = variant === "light";
  const markOnly = variant === "mark" || !showWordmark;

  return (
    <span
      className={["inline-flex items-center select-none", s.gap, className]
        .filter(Boolean)
        .join(" ")}
      aria-label={`${BRAND.name} — ${BRAND.tagline}`}
    >
      <span
        className={[
          "inline-flex shrink-0 items-center justify-center shadow-sm transition-transform duration-200",
          s.box,
          isLight
            ? "bg-white/20 text-white ring-1 ring-white/35"
            : "bg-primary text-white ring-1 ring-primary/20",
        ].join(" ")}
        aria-hidden="true"
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          className={s.svg}
          xmlns="http://www.w3.org/2000/svg"
        >
          {/* Minimal tooth silhouette */}
          <path
            d="M7.6 3.5C5.5 3.5 4 5.3 4 7.8C4 10.6 5.1 12.6 5.8 15.1C6.4 17.3 6.8 20.5 8.5 20.5C9.8 20.5 10.4 17.7 12 17.7C13.6 17.7 14.2 20.5 15.5 20.5C17.2 20.5 17.6 17.3 18.2 15.1C18.9 12.6 20 10.6 20 7.8C20 5.3 18.5 3.5 16.4 3.5C14.7 3.5 13.4 4.4 12 4.4C10.6 4.4 9.3 3.5 7.6 3.5Z"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          {/* Subtle integrated smile */}
          <path
            d="M9.2 10.6C10 11.7 11 12.2 12 12.2C13 12.2 14 11.7 14.8 10.6"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>
      </span>

      {!markOnly && (
        <span className="flex flex-col leading-none">
          <span
            className={[
              "font-display font-bold tracking-[-0.025em]",
              s.word,
              isLight ? "text-white" : "text-ink",
            ].join(" ")}
          >
            {BRAND.name}
          </span>
          {tagline && (
            <span
              className={[
                "mt-1 font-ui font-medium tracking-[0.01em]",
                s.tagline,
                isLight ? "text-white/80" : "text-muted",
              ].join(" ")}
            >
              {BRAND.tagline}
            </span>
          )}
        </span>
      )}
    </span>
  );
}

export function DentoraMark({ className = "", size = "medium", variant = "default" }) {
  return <DentoraLogo className={className} size={size} variant={variant} showWordmark={false} />;
}

export default DentoraLogo;
