import React from "react";

export function Card({ className = "", children, ...props }) {
  return (
    <div
      className={[
        "rounded-[20px] border border-border bg-surface p-6 shadow-[var(--shadow-sm)] transition-all duration-200",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </div>
  );
}

Card.Header = function CardHeader({ className = "", children, ...props }) {
  return (
    <div
      className={["mb-4 flex items-center justify-between gap-3", className]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </div>
  );
};

Card.Title = function CardTitle({ className = "", children, ...props }) {
  return (
    <h3
      className={[
        "m-0 font-display text-lg font-bold leading-snug tracking-[-0.015em] text-ink",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      {...props}
    >
      {children}
    </h3>
  );
};

Card.Content = function CardContent({ className = "", children, ...props }) {
  return (
    <div
      className={["flex flex-col gap-3", className].filter(Boolean).join(" ")}
      {...props}
    >
      {children}
    </div>
  );
};

export default Card;
