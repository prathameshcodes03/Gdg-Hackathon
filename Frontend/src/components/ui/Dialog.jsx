import React, { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

export function Dialog({ open = false, onClose, title, description, children, className = "" }) {
  const contentRef = useRef(null);
  const previousActiveRef = useRef(null);

  useEffect(() => {
    if (!open) return;
    previousActiveRef.current = document.activeElement;
    contentRef.current?.focus({ preventScroll: true });

    const onKeyDown = (e) => {
      if (e.key === "Escape") onClose?.();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previousActiveRef.current?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div
      className="overlay-enter fixed inset-0 z-[1000] flex items-center justify-center bg-ink/40 p-4 backdrop-blur-[3px]"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <div
        ref={contentRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? "dentora-dialog-title" : undefined}
        tabIndex={-1}
        className={[
          "dialog-enter relative max-h-[88vh] w-full max-w-[500px] overflow-y-auto rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-float)] focus:outline-none",
          className,
        ]
          .filter(Boolean)
          .join(" ")}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            {title && (
              <h2
                id="dentora-dialog-title"
                className="m-0 font-display text-xl font-bold tracking-[-0.02em] text-ink"
              >
                {title}
              </h2>
            )}
            {description && (
              <p className="mt-1 mb-0 text-sm text-muted">{description}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-muted transition-colors hover:bg-surface-soft hover:text-ink"
            aria-label="Close dialog"
          >
            <X size={18} />
          </button>
        </div>
        <div className="mt-5">{children}</div>
      </div>
    </div>,
    document.body
  );
}

export default Dialog;
