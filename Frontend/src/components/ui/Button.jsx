import React from "react";
import { Loader2 } from "lucide-react";

export const variants = {
  primary:
    "bg-primary text-white shadow-sm hover:bg-primary-hover hover:shadow-md",
  secondary:
    "bg-surface text-ink border border-control-border shadow-sm hover:bg-surface-soft",
  ghost: "bg-transparent text-ink hover:bg-surface-soft",
  danger: "bg-danger text-white shadow-sm hover:bg-[#972330]",
};

export function Button({
  className = "",
  variant = "primary",
  size = "md",
  disabled = false,
  loading = false,
  children,
  ...props
}) {
  const sizeClass =
    size === "sm"
      ? "min-h-[36px] px-3.5 py-1.5 text-[0.8125rem] rounded-[10px]"
      : size === "lg"
      ? "min-h-[48px] px-6 py-3 text-[0.9375rem] rounded-[14px]"
      : "min-h-[44px] px-4.5 py-2.5 text-sm rounded-[12px]";

  const base =
    "inline-flex items-center justify-center gap-2 font-ui font-semibold leading-tight transition-all duration-150 cursor-pointer disabled:cursor-not-allowed disabled:opacity-55 active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2 whitespace-nowrap";

  const variantClass = variants[variant] || variants.primary;
  return (
    <button
      className={[base, sizeClass, variantClass, className].filter(Boolean).join(" ")}
      disabled={disabled || loading}
      aria-busy={loading}
      {...props}
    >
      {loading && <Loader2 size={16} className="animate-spin shrink-0" />}
      {children}
    </button>
  );
}

export default Button;
