import React, { forwardRef } from "react";

export const Input = forwardRef(({ className = "", error, ...props }, ref) => {
  return (
    <input
      className={[
        "w-full min-h-[44px] rounded-[12px] border bg-surface px-3.5 py-2.5 font-ui text-sm text-ink placeholder:text-muted/65 transition-all duration-150",
        error
          ? "border-danger focus:border-danger focus:ring-3 focus:ring-danger/15 focus:outline-none"
          : "border-control-border hover:border-[#9fa8a1] focus:border-focus focus:ring-3 focus:ring-primary/15 focus:outline-none",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      ref={ref}
      aria-invalid={error ? "true" : "false"}
      {...props}
    />
  );
});

Input.displayName = "Input";
