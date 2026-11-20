import { NavLink, Outlet } from "react-router";

import { useHealth, useStats } from "../api/hooks";

const NAV = [
  { to: "/", label: "Overview", end: true },
  { to: "/jobs", label: "Jobs", end: false },
  { to: "/dead-letter", label: "Dead letter", end: false },
  { to: "/submit", label: "Submit job", end: false },
];

function HealthIndicator() {
  const { data, isError } = useHealth();
  const ok = !isError && data?.status === "ok";
  const label = isError ? "API unreachable" : ok ? "All systems healthy" : data ? "Degraded" : "Checking…";
  const detail = data ? Object.entries(data.checks).map(([k, v]) => `${k}: ${v}`).join(", ") : "";
  return (
    <div title={detail} className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
      <span aria-hidden className={`size-2 rounded-full ${ok ? "bg-emerald-500" : isError || data ? "bg-red-500" : "bg-slate-400"}`} />
      {label}
    </div>
  );
}

export function Layout() {
  const { data: stats } = useStats();
  const dead = stats?.by_status.DEAD ?? 0;

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/85 backdrop-blur dark:border-slate-800 dark:bg-slate-950/85">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <NavLink to="/" className="flex items-center gap-2 font-semibold tracking-tight">
            <img src="/favicon.svg" alt="" className="size-7" />
            QueuePilot
          </NavLink>
          <nav className="order-3 -mx-1 flex w-full gap-1 overflow-x-auto sm:order-none sm:w-auto">
            {NAV.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `relative whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${isActive
                    ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100"}`
                }
              >
                {item.label}
                {item.to === "/dead-letter" && dead > 0 && (
                  <span className="ml-1.5 rounded-full bg-red-600 px-1.5 py-px text-[10px] font-semibold text-white tabular-nums">
                    {dead}
                  </span>
                )}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto"><HealthIndicator /></div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}
