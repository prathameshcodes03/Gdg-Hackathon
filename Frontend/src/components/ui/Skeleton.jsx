import React from "react";

export function Skeleton({ className = "", width = "100%", height = "1rem", ...props }) {
  return (
    <div
      className={["animate-pulse rounded-[10px] bg-surface-soft", className]
        .filter(Boolean)
        .join(" ")}
      style={{ width, height }}
      {...props}
    />
  );
}

export function SkeletonText({ className = "", lines = 3, ...props }) {
  return (
    <div
      className={["flex flex-col gap-2.5", className].filter(Boolean).join(" ")}
      {...props}
    >
      {Array.from({ length: lines }).map((_, i) => (
        <div
          key={i}
          className="h-3.5 animate-pulse rounded-md bg-surface-soft"
          style={{ width: i === lines - 1 ? "62%" : "100%" }}
        />
      ))}
    </div>
  );
}
