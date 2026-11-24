import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";

import type { WorkersResponse } from "../api/types";
import { WorkersPanel } from "./WorkersPanel";

function renderWith(body: WorkersResponse) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }),
  ));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><WorkersPanel /></QueryClientProvider>);
}

const worker = (id: string, pid: number, running: number) => ({
  worker_id: id, hostname: "LAPTOP-SECRET", pid, concurrency: 4, running,
  running_job_ids: ["7222b8af-ea7e-43b2-8e6f-57167cefd41f"], started_at: "", last_seen: "",
});

afterEach(() => vi.unstubAllGlobals());

describe("WorkersPanel", () => {
  it("summarises capacity without exposing process internals", async () => {
    const { container } = renderWith({ available: true, workers: [worker("worker-1", 13392, 2), worker("worker-2", 6556, 1)] });

    expect(await screen.findByText("Healthy · 2 workers active")).toBeInTheDocument();
    expect(screen.getByText("3 of 8 slots busy")).toBeInTheDocument();
    const text = container.textContent ?? "";
    for (const secret of ["worker-1", "13392", "6556", "pid", "LAPTOP-SECRET", "7222b8af"]) {
      expect(text).not.toContain(secret);
    }
  });

  it("says plainly when nothing is processing", async () => {
    renderWith({ available: true, workers: [] });
    expect(await screen.findByText("Paused")).toBeInTheDocument();
  });

  it("reassures when status can't be checked", async () => {
    renderWith({ available: false, workers: [] });
    expect(await screen.findByText("Status unavailable")).toBeInTheDocument();
  });
});
