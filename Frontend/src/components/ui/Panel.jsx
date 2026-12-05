import React from "react";

export function Panel({ className = "", children, ...props }) {
  return (
    <section
      className={[
        "flex flex-col gap-4 rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)]",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </section>
  );
}

export default Panel;
