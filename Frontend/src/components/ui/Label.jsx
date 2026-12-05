import React from "react";

export function Label({ className = "", htmlFor, required, children, ...props }) {
  return (
    <label
      className={["block text-[0.8125rem] font-semibold leading-snug text-ink", className]
        .filter(Boolean)
        .join(" ")}
      htmlFor={htmlFor}
      {...props}
    >
      {children}
      {required && (
        <span className="ml-1 text-danger" aria-label="required">
          *
        </span>
      )}
    </label>
  );
}
