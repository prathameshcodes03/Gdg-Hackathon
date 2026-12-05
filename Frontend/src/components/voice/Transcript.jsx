import React, { useEffect, useRef } from "react";
import { Bot, Info, User } from "lucide-react";
import { gsap, prefersReducedMotion } from "../../lib/motion";

export function Transcript({ turns = [], className = "", animateTurns = true }) {
  const scrollRef = useRef(null);
  const prevCountRef = useRef(0);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }

    if (!animateTurns || prefersReducedMotion() || !scrollRef.current) {
      prevCountRef.current = turns.length;
      return;
    }

    const items = scrollRef.current.querySelectorAll("[data-turn-item]");
    const prevCount = prevCountRef.current;
    if (turns.length > prevCount && items.length > 0) {
      const fresh = Array.from(items).slice(prevCount);
      const ctx = gsap.context(() => {
        gsap.from(fresh, {
          y: 10,
          opacity: 0,
          duration: 0.32,
          stagger: 0.08,
          ease: "power2.out",
          clearProps: "transform,opacity",
        });
      }, scrollRef);
      prevCountRef.current = turns.length;
      return () => ctx.revert();
    }
    prevCountRef.current = turns.length;
  }, [turns.length, animateTurns]);

  if (turns.length === 0) {
    return null;
  }

  return (
    <div
      ref={scrollRef}
      className={["flex flex-col gap-3.5 overflow-y-auto", className]
        .filter(Boolean)
        .join(" ")}
      role="log"
      aria-label="Conversation transcript"
    >
      {turns.map((t, i) => {
        const isCaller = t.speaker === "caller";
        const isSystem = t.speaker === "system";

        if (isSystem) {
          return (
            <div
              key={i}
              data-turn-item
              className="flex items-start gap-2.5 rounded-xl border border-border bg-surface-soft/80 px-3.5 py-2.5 text-xs leading-relaxed text-muted"
            >
              <Info size={14} className="mt-0.5 shrink-0 text-primary" />
              <div className="min-w-0 flex-1">
                <span>{t.text}</span>
                {t.time && <span className="ml-2 text-[0.6875rem] opacity-75">{t.time}</span>}
              </div>
            </div>
          );
        }

        return (
          <div
            key={i}
            data-turn-item
            className={[
              "flex max-w-[88%] flex-col gap-1",
              isCaller ? "self-end items-end" : "self-start items-start",
            ].join(" ")}
          >
            <div className="flex items-center gap-1.5 px-1 text-[0.6875rem] font-semibold text-muted">
              {isCaller ? <User size={11} /> : <Bot size={11} className="text-primary" />}
              <span>{isCaller ? "Patient" : "Dentora Receptionist"}</span>
              {t.time && <span className="font-normal opacity-75">· {t.time}</span>}
            </div>
            <div
              className={[
                "rounded-[18px] px-4 py-2.5 text-sm leading-relaxed shadow-xs",
                isCaller
                  ? "rounded-br-[4px] bg-primary text-white"
                  : "rounded-bl-[4px] border border-border bg-surface-soft/75 text-ink",
              ].join(" ")}
            >
              {t.partial && <span className="mr-1 italic opacity-70">…</span>}
              {t.text}
            </div>
          </div>
        );
      })}
    </div>
  );
}
