import React from "react";

const VARIANT_STYLES = {
  confirmed: "bg-success-soft text-success border-success/25",
  cancelled: "bg-danger-soft text-danger border-danger/25",
  completed: "bg-success-soft text-success border-success/25",
  pending: "bg-warning-soft text-warning border-warning/25",
  "no-show": "bg-surface-soft text-muted border-border",
  connecting: "bg-primary-soft text-primary border-primary/25",
  listening: "bg-primary-soft text-primary border-primary/25",
  thinking: "bg-warning-soft text-warning border-warning/25",
  speaking: "bg-primary-soft text-primary border-primary/25",
  muted: "bg-surface-soft text-muted border-border",
  ended: "bg-surface-soft text-muted border-border",
  error: "bg-danger-soft text-danger border-danger/25",
  idle: "bg-surface-soft text-muted border-border",
  default: "bg-surface-soft text-muted border-border",
};

export function StatusChip({ variant = "default", size = "md", className = "", children, ...props }) {
  const key = String(variant || "default").toLowerCase();
  const styleClass = VARIANT_STYLES[key] || VARIANT_STYLES.default;
  const sizeClass =
    size === "small" ? "px-2.5 py-1 text-[0.6875rem]" : "px-3 py-1 text-xs";

  return (
    <span
      className={[
        "inline-flex items-center gap-1.5 rounded-full border font-semibold leading-none whitespace-nowrap",
        sizeClass,
        styleClass,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </span>
  );
}
