/** Small, pure formatting helpers (unit-tested in format.test.ts). */

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s < 10 ? s.toFixed(2) : s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  const rest = Math.round(s % 60);
  return `${m}m ${rest}s`;
}

export function timeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "—";
  const diff = Math.round((now - new Date(iso).getTime()) / 1000);
  if (diff < -1) return `in ${formatSpan(-diff)}`;
  if (diff < 5) return "just now";
  return `${formatSpan(diff)} ago`;
}

function formatSpan(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`;
  return `${Math.floor(seconds / 86400)}d`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

export const shortId = (id: string): string => id.slice(0, 8);

export const formatNumber = (n: number): string => new Intl.NumberFormat().format(n);

/** First line of an error, without the traceback the worker appends. */
export function errorHeadline(error: string | null | undefined): string {
  if (!error) return "";
  return error.split("\n", 1)[0] ?? "";
}

/**
 * Event / error text for display: drops internal worker identities
 * ("claimed by worker-1", "worker host-1234-ab12 stopped renewing it"),
 * which are operator details, not something dashboard users need.
 */
export function describeEvent(message: string | null | undefined): string {
  if (!message) return "";
  return message
    .replace(/ claimed by \S+$/, " started")
    .replace(/^lease expired: worker \S+ stopped renewing it.*$/, "the worker stopped responding; job recovered")
    .replace(/^attempt (\d+) lease_expired;/, "attempt $1 lost its worker;");
}

/** Share of `part` in `whole` as a 0-100 width, never NaN. */
export const percent = (part: number, whole: number): number => (whole > 0 ? (part / whole) * 100 : 0);
