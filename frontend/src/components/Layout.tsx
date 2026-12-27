import { NavLink, Outlet } from "react-router";

import { useHealth, useStats } from "../api/hooks";

const NAV = [
  { to: "/", label: "Overview" },
  { to: "/jobs", label: "Tasks" },
  { to: "/dead-letter", label: "Needs attention" },
];

/** Silent while everything works; speaks up only when it doesn't. */
function Trouble() {
  const { data, isError } = useHealth();
  if (!isError && (!data || data.status === "ok")) return null;
  return (
    <p role="alert" className="border-b border-bad px-5 py-2 text-center text-sm text-bad">
      {isError
        ? "QueuePilot isn't answering. If you just started it, give it a minute; otherwise run Start QueuePilot again."
        : "Part of QueuePilot is down. Tasks are safe, but may take longer to start."}
    </p>
  );
}

export function Layout() {
  const { data: stats } = useStats();
  const attention = stats?.by_status.DEAD ?? 0;

  return (
    <div className="min-h-screen">
      <Trouble />
      <header className="mx-auto max-w-5xl px-5 pt-6">
        <div className="flex flex-wrap items-baseline gap-x-7 gap-y-3 border-b-2 border-ink pb-3">
        <NavLink to="/" className="text-lg font-semibold">QueuePilot</NavLink>
        <nav className="order-3 flex w-full gap-5 sm:order-none sm:w-auto">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `whitespace-nowrap underline-offset-[6px] hover:underline ${isActive ? "font-semibold underline decoration-2" : "text-soft"}`}
            >
              {item.label}{item.to === "/dead-letter" && attention > 0 && ` (${attention})`}
            </NavLink>
          ))}
        </nav>
        <NavLink to="/submit" className="ml-auto bg-accent px-4 py-1.5 font-semibold text-on-accent hover:opacity-90">
          Add a task
        </NavLink>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-5 py-8">
        <Outlet />
      </main>
      <footer className="mx-auto max-w-5xl px-5 pt-6 pb-10">
        <NavLink to="/workers" className="text-soft underline underline-offset-4 hover:text-ink">About the workers</NavLink>
      </footer>
    </div>
  );
}
