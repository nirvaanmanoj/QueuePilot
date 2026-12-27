import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import type { TaskType } from "../api/types";
import { AddTask, toPayload } from "../pages/AddTask";
import { Workers } from "../pages/Workers";
import { Result } from "./Result";

const TYPES: TaskType[] = [
  { job_type: "data.clean", title: "Clean up a list", description: "d", role: "data", expert_adds: "spot typos", group: "everyday",
    fields: [
      { name: "rows", label: "List", kind: "long_text", help: "", required: true, min: null, max: null },
      { name: "has_header", label: "Has names", kind: "yes_no", help: "", required: false, min: null, max: null },
    ],
  },
  { job_type: "demo.sleep", title: "Take a while", description: "d", role: null, expert_adds: "", group: "test",
    fields: [{ name: "seconds", label: "Seconds", kind: "number", help: "", required: true, min: 0, max: 9 }] },
];
const WORKERS = { available: true, workers: [{
  worker_id: "Ana", hostname: "LAPTOP-SECRET", pid: 13392, concurrency: 4, running: 0,
  running_job_ids: [], started_at: "", last_seen: "", roles: ["writer", "general"] }] };

const posted: { url: string; body: unknown }[] = [];
beforeEach(() => {
  posted.length = 0;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === "POST") posted.push({ url, body: JSON.parse(String(init.body)) });
    const example = /example\?n=(\d+)/.exec(url);
    const body = example ? { rows: `Milk\n${example[1]}`, has_header: true } : url.endsWith("/task-types") ? TYPES : url.endsWith("/workers") ? WORKERS
      : { id: "j1", status: "COMPLETED", result: { summary: "Kept 2 rows." }, last_error: null };
    return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
  }));
});
afterEach(() => vi.unstubAllGlobals());

const show = (state?: unknown) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[{ pathname: "/submit", state }]}><AddTask /></MemoryRouter>
  </QueryClientProvider>,
);

it("every click gives a new example, for the right kind of worker, and sending it shows the result", async () => {
  const { container } = show();
  fireEvent.click(await screen.findByRole("button", { name: "Give me an example" }));
  const again = await screen.findByRole("button", { name: "Give me another example" });
  const list = screen.getByLabelText<HTMLTextAreaElement>("List");
  const first = list.value;
  expect(first).toMatch(/^Milk\n\d+$/);
  expect(screen.getByLabelText("Who should do it?")).toHaveValue("role:data");
  fireEvent.click(again);
  await waitFor(() => expect(list.value).not.toBe(first));
  await screen.findByRole("option", { name: "Ana (writer, general)" });
  expect(screen.queryByText(/basic version/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Who should do it?"), { target: { value: "worker:Ana" } });
  expect(screen.getByText("Ana would do the basic version. Only a data clerk will also spot typos.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Add task" }));

  expect(await screen.findByText("Kept 2 rows.")).toBeInTheDocument();
  expect(posted).toEqual([{ url: "/api/jobs", body: {
    job_type: "data.clean", payload: { rows: list.value, has_header: true }, priority: 5, assigned_worker: "Ana" } }]);
  for (const secret of ["13392", "LAPTOP-SECRET"]) expect(container.textContent).not.toContain(secret);
});

it("warns when nobody on duty has the chosen role", async () => {
  show();
  await screen.findByRole("option", { name: "Ana (writer, general)" });
  fireEvent.change(screen.getByLabelText("Who should do it?"), { target: { value: "role:web" } });
  expect(screen.getByText(/No web checker is running right now/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Who should do it?"), { target: { value: "role:writer" } });
  await waitFor(() => expect(screen.queryByText(/right now/)).toBeNull());
});

it("reopens a failed task's details to fix", async () => {
  show({ job_type: "demo.sleep", payload: { seconds: 99 } });
  expect(await screen.findByLabelText("Seconds")).toHaveValue(99);
});

it("switching task starts a fresh form", async () => {
  show();
  fireEvent.click(await screen.findByLabelText("Take a while"));
  expect(screen.getByLabelText("Seconds")).toHaveValue(null);
  expect(screen.queryByLabelText("List")).toBeNull();
});

it("sends numbers as numbers and leaves empty fields out", () => {
  expect(toPayload(TYPES[1]!.fields, { seconds: "3" })).toEqual({ seconds: 3 });
  expect(toPayload(TYPES[0]!.fields, { rows: " " })).toEqual({ has_header: false });
});

it("shows results without a summary as labelled figures", () => {
  render(<Result result={{ pages: 12, checksum: "abc" }} />);
  expect(screen.getByText("Pages")).toBeInTheDocument();
  expect(screen.queryByText("abc")).toBeNull();
});

it("lists the workers and what they do, without process details", async () => {
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}><MemoryRouter><Workers /></MemoryRouter></QueryClientProvider>,
  );
  expect(await screen.findByRole("heading", { name: "Ana" })).toBeInTheDocument();
  expect(screen.getByText("Reads text and tells you about it.")).toBeInTheDocument();
  for (const secret of ["13392", "LAPTOP-SECRET", "pid"]) expect(container.textContent).not.toContain(secret);
});

it("starts with the right kind of worker, and a finished basic version says so", async () => {
  show();
  expect(await screen.findByLabelText("Who should do it?")).toHaveValue("role:data");
  render(<Result result={{ summary: "s", note: "This is the basic version." }} />);
  expect(screen.getByText("This is the basic version.")).toBeInTheDocument();
});

it("shows lists in a result and leaves out empty ones", () => {
  render(<Result result={{ summary: "s", lists: [{ title: "Team 1", items: ["Ann"] }, { title: "Not working", items: [] }] }} />);
  expect(screen.getByText("Ann")).toBeInTheDocument();
  expect(screen.queryByText("Not working")).toBeNull();
});
