import type { ReactNode } from "react";

import { ApiError } from "../api/client";
import { formatNumber, percent } from "../lib/format";

export function Card({ title, action, children, className = "" }: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900 ${className}`}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b border-slate-100 px-4 py-3 dark:border-slate-800">
          <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-200">{title}</h2>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

/** A headline number. Not a chart: one value doesn't need axes. */
export function StatCard({ label, value, sub, emphasis = false }: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  emphasis?: boolean;
}) {
  return (
    <div className={`rounded-xl border p-4 shadow-sm ${emphasis
      ? "border-red-200 bg-red-50/60 dark:border-red-900 dark:bg-red-950/40"
      : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900"}`}>
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-50">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{sub}</div>}
    </div>
  );
}

export interface BarItem {
  key: string;
  label: ReactNode;
  value: number;
  hint?: string;
}

/**
 * Single-series horizontal bars: one hue (magnitude, not identity), value
 * written as text beside each bar, hover tooltip per row. Doubles as its
 * own table view, so nothing depends on reading bar lengths alone.
 */
export function BarList({ items, ariaLabel }: { items: BarItem[]; ariaLabel: string }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <ul aria-label={ariaLabel} className="space-y-1.5">
      {items.map((item) => (
        <li
          key={item.key}
          title={`${item.hint ? `${item.hint}: ` : ""}${formatNumber(item.value)}`}
          className="group grid grid-cols-[7.5rem_1fr_3.5rem] items-center gap-3 rounded-md px-1 py-0.5 hover:bg-slate-50 dark:hover:bg-slate-800/60"
        >
          <span className="truncate text-sm text-slate-700 dark:text-slate-300">{item.label}</span>
          <span className="h-2.5 rounded bg-slate-100 dark:bg-slate-800">
            <span
              className="block h-full rounded bg-indigo-500 transition-[width] duration-500 group-hover:bg-indigo-600 dark:bg-indigo-400 dark:group-hover:bg-indigo-300"
              style={{ width: `${item.value > 0 ? Math.max(percent(item.value, max), 1.5) : 0}%` }}
            />
          </span>
          <span className="text-right text-sm font-medium tabular-nums text-slate-900 dark:text-slate-100">
            {formatNumber(item.value)}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  const message = error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
      {message}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-8 text-center text-sm text-slate-500 dark:text-slate-400">{children}</p>;
}

export function Skeleton({ className = "h-24" }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl bg-slate-200/70 dark:bg-slate-800 ${className}`} />;
}

const BUTTON = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-500 disabled:bg-indigo-300 dark:disabled:bg-indigo-900",
  secondary: "bg-white text-slate-800 ring-1 ring-inset ring-slate-300 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-200 dark:ring-slate-700 dark:hover:bg-slate-800",
  danger: "bg-red-600 text-white hover:bg-red-500 disabled:bg-red-300",
};

export function Button({ variant = "secondary", className = "", ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof BUTTON;
}) {
  return (
    <button
      type="button"
      {...props}
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium shadow-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed ${BUTTON[variant]} ${className}`}
    />
  );
}

export function JsonView({ value }: { value: unknown }) {
  return (
    <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
