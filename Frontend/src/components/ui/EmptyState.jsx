import React from "react";
import { Inbox } from "lucide-react";
import { Button } from "./Button";

export function EmptyState({
  title,
  description,
  action,
  actionLabel,
  icon,
  className = "",
}) {
  const IconComp = icon;
  return (
    <div
      className={[
        "flex flex-col items-center justify-center rounded-[20px] border border-dashed border-border bg-surface-soft/45 px-6 py-10 text-center",
        className,
      ]
        .filter(Boolean)
        .join(" ")}
      role="region"
      aria-label={title}
    >
      <div className="mb-3.5 inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-border bg-surface text-muted shadow-sm">
        {React.isValidElement(icon) ? (
          icon
        ) : IconComp ? (
          <IconComp size={22} />
        ) : (
          <Inbox size={22} />
        )}
      </div>
      {title && (
        <h3 className="m-0 font-display text-base font-bold text-ink">{title}</h3>
      )}
      {description && (
        <p className="mt-1.5 mb-0 max-w-[340px] text-sm leading-relaxed text-muted">
          {description}
        </p>
      )}
      {action && actionLabel && (
        <Button onClick={action} className="mt-5" size="sm">
          {actionLabel}
        </Button>
      )}
    </div>
  );
}
