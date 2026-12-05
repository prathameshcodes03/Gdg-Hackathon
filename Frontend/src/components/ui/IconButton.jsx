import React from "react";

export function IconButton({
  className = "",
  variant = "ghost",
  size = "medium",
  children,
  title,
  ...props
}) {
  const sizeClass =
    size === "small"
      ? "h-9 w-9 rounded-[10px]"
      : size === "large"
      ? "h-12 w-12 rounded-[14px]"
      : "h-11 w-11 rounded-[12px]";

  const variantClass =
    variant === "secondary"
      ? "border border-control-border bg-surface text-ink hover:bg-surface-soft"
      : variant === "primary"
      ? "bg-primary text-white hover:bg-primary-hover"
      : "text-muted hover:bg-surface-soft hover:text-ink";

  return (
    <button
      type="button"
      className={[
        "inline-flex items-center justify-center transition-colors duration-150 cursor-pointer disabled:cursor-not-allowed disabled:opacity-55",
        sizeClass,
        variantClass,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      title={title}
      aria-label={title}
      {...props}
    >
      {children}
    </button>
  );
}
