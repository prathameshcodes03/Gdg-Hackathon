import React from "react";
import { Label } from "./Label";

export function Field({ label, required, error, hint, htmlFor, children, className = "", ...props }) {
  const isCustomComponent =
    React.isValidElement(children) && typeof children.type !== "string";

  return (
    <div className={["flex flex-col gap-1.5", className].filter(Boolean).join(" ")} {...props}>
      {label && (
        <Label htmlFor={htmlFor} required={required} className="mb-0">
          {label}
        </Label>
      )}
      {isCustomComponent
        ? React.cloneElement(children, {
            error,
            ...(htmlFor && !children.props.id ? { id: htmlFor } : {}),
          })
        : children}
      {error ? (
        <p className="m-0 text-xs leading-snug text-danger" role="alert">
          {error}
        </p>
      ) : hint ? (
        <p className="m-0 text-xs leading-snug text-muted">{hint}</p>
      ) : null}
    </div>
  );
}
