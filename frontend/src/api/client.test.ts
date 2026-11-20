import { api, ApiError } from "./client";

function mockFetch(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fn = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("calls the proxied /api path with repeated status filters", async () => {
    const fetchMock = mockFetch(200, { items: [], next_cursor: null });
    await api.listJobs({ status: ["FAILED", "DEAD"], job_type: "demo.echo" }, "abc");
    const url = fetchMock.mock.calls[0]?.[0] as string;
    expect(url.startsWith("/api/jobs?")).toBe(true);
    expect(url).toContain("status=FAILED&status=DEAD");
    expect(url).toContain("job_type=demo.echo");
    expect(url).toContain("cursor=abc");
  });

  it("turns the API error envelope into an ApiError", async () => {
    mockFetch(409, { error: { code: "conflict", message: "key reused", details: { existing_job_id: "j1" } } });
    const err = await api.retryJob("j1").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: "conflict", message: "key reused" });
  });

  it("reports idempotent replays and sends the key header", async () => {
    const fetchMock = mockFetch(200, { id: "j1" }, { "Idempotent-Replayed": "true" });
    const res = await api.submitJob({ job_type: "demo.echo", payload: {} }, "invoice-1");
    expect(res.replayed).toBe(true);
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect((init.headers as Record<string, string>)["Idempotency-Key"]).toBe("invoice-1");
  });

  it("explains when the API is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.stats()).rejects.toMatchObject({ code: "network_error" });
  });
});
