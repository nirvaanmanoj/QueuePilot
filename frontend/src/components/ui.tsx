import type { ButtonHTMLAttributes, ReactNode } from "react";

import { ApiError } from "../api/client";

export function Heading({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="mb-1 flex items-baseline justify-between gap-4 border-b border-ink pb-1.5">
      <h2 className="text-lg font-semibold">{children}</h2>
      {aside}
    </div>
  );
}

export function PageTitle({ children, intro }: { children: ReactNode; intro?: ReactNode }) {
  return (
    <div className="mb-8">
      <h1 className="text-2xl leading-snug sm:text-[2rem]">{children}</h1>
      {intro && <p className="mt-2 max-w-2xl text-soft">{intro}</p>}
    </div>
  );
}

export function Notice({ tone = "plain", children, role = "status" }: {
  tone?: "plain" | "warn" | "bad";
  children: ReactNode;
  role?: "status" | "alert";
}) {
  const colour = { plain: "border-accent", warn: "border-warn", bad: "border-bad" }[tone];
  return <div role={role} className={`border-l-4 bg-wash px-4 py-3 ${colour}`}>{children}</div>;
}

export function ErrorNotice({ error }: { error: unknown }) {
  const details = error instanceof ApiError && Array.isArray(error.details)
    ? (error.details as { field: string; message: string }[]) : [];
  return (
    <Notice tone="bad" role="alert">
      {details.length === 0 && (error instanceof Error ? error.message : String(error))}
      {details.map((d) => <p key={d.field + d.message}>{d.message.replace(/^Value error, /, "")}</p>)}
    </Notice>
  );
}

const BUTTON = {
  primary: "bg-accent text-on-accent font-semibold hover:opacity-90",
  plain: "border border-ink hover:bg-wash",
};

export function Button({ variant = "plain", className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof BUTTON;
}) {
  return (
    <button
      type="button"
      {...props}
      className={`px-4 py-1.5 disabled:cursor-not-allowed disabled:opacity-50 ${BUTTON[variant]} ${className}`}
    />
  );
}

export const FIELD = "block w-full border border-soft bg-paper px-3 py-2 focus:border-accent focus:outline-2 focus:outline-accent";
