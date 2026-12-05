import React, { createContext, useCallback, useContext, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Info, AlertTriangle, X } from "lucide-react";

const ToastContext = createContext(null);

let toastSeq = 0;

const VARIANT_META = {
  info: {
    border: "border-l-[3px] border-l-primary",
    iconColor: "text-primary",
    Icon: Info,
  },
  success: {
    border: "border-l-[3px] border-l-success",
    iconColor: "text-success",
    Icon: CheckCircle2,
  },
  warning: {
    border: "border-l-[3px] border-l-warning",
    iconColor: "text-warning",
    Icon: AlertTriangle,
  },
  danger: {
    border: "border-l-[3px] border-l-danger",
    iconColor: "text-danger",
    Icon: AlertCircle,
  },
};

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const timersRef = useRef(new Map());

  const remove = useCallback((id) => {
    const timer = timersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const add = useCallback(
    (toast) => {
      const id = ++toastSeq;
      const duration = toast.duration ?? 5000;
      const item = { variant: "info", ...toast, id };
      setToasts((prev) => [...prev.slice(-3), item]);
      if (duration > 0) {
        const timer = setTimeout(() => remove(id), duration);
        timersRef.current.set(id, timer);
      }
      return id;
    },
    [remove]
  );

  return (
    <ToastContext.Provider value={{ add, remove }}>
      {children}
      <div
        className="pointer-events-none fixed bottom-4 right-4 z-[1100] flex w-[min(380px,calc(100vw-2rem))] flex-col gap-2.5 sm:bottom-6 sm:right-6"
        aria-live="polite"
      >
        {toasts.map((t) => {
          const meta = VARIANT_META[t.variant] || VARIANT_META.info;
          const Icon = meta.Icon;
          return (
            <div
              key={t.id}
              role="status"
              className={[
                "toast-enter pointer-events-auto flex items-start gap-3 rounded-2xl border border-border bg-surface p-3.5 shadow-[var(--shadow-float)]",
                meta.border,
              ].join(" ")}
            >
              <Icon size={18} className={["mt-0.5 shrink-0", meta.iconColor].join(" ")} />
              <div className="min-w-0 flex-1">
                {t.title && <p className="m-0 text-sm font-semibold text-ink">{t.title}</p>}
                {t.message && <p className="mt-0.5 mb-0 text-[0.8125rem] leading-snug text-muted">{t.message}</p>}
              </div>
              <button
                type="button"
                onClick={() => remove(t.id)}
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-soft hover:text-ink"
                aria-label="Dismiss notification"
              >
                <X size={15} />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return {
      add: () => -1,
      remove: () => {},
    };
  }
  return ctx;
}

export { useToast as useToasts };
