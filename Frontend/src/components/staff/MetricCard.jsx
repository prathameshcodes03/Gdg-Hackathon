import React from "react";

export function MetricCard({ label, value, subtitle, trend, icon }) {
  const IconComp = icon;
  return (
    <div className="flex flex-col justify-between gap-3 rounded-[20px] border border-border bg-surface p-5 shadow-[var(--shadow-sm)] transition-shadow duration-200 hover:shadow-[var(--shadow-md)]">
      <div className="flex items-start justify-between gap-3">
        <span className="text-xs font-semibold uppercase tracking-wider text-muted">
          {label}
        </span>
        {IconComp && (
          <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-primary-soft text-primary">
            <IconComp size={16} />
          </span>
        )}
      </div>

      <div>
        <div className="numeric font-display text-2xl font-bold tracking-[-0.02em] text-ink">
          {value === null || value === undefined ? "Not available" : value}
        </div>
        {subtitle && (
          <p className="mt-1 mb-0 text-xs leading-snug text-muted">{subtitle}</p>
        )}
        {trend && (
          <span
            className={[
              "mt-2 inline-block text-xs font-semibold",
              trend.up ? "text-success" : "text-danger",
            ].join(" ")}
          >
            {trend.up ? "↑" : "↓"} {trend.value}%
          </span>
        )}
      </div>
    </div>
  );
}

export default MetricCard;
