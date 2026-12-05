import React, { forwardRef } from "react";

export const Select = forwardRef(({ className = "", error, children, ...props }, ref) => {
  return (
    <select
      className={[
        "w-full min-h-[44px] cursor-pointer rounded-[12px] border bg-surface px-3.5 py-2.5 font-ui text-sm text-ink transition-all duration-150",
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
    >
      {children}
    </select>
  );
});

Select.displayName = "Select";
