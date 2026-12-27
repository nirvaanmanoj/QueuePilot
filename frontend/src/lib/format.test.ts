import { formatDuration, percent, timeAgo } from "./format";

describe("formatDuration", () => {
  it.each([
    [null, "—"],
    [0, "0 ms"],
    [432.6, "433 ms"],
    [1500, "1.50 s"],
    [12_340, "12.3 s"],
    [125_000, "2m 5s"],
  ])("%s -> %s", (input, expected) => {
    expect(formatDuration(input)).toBe(expected);
  });
});

describe("timeAgo", () => {
  const now = Date.parse("2026-11-20T12:00:00Z");
  it.each([
    ["2026-11-20T11:59:58Z", "just now"],
    ["2026-11-20T11:59:30Z", "30s ago"],
    ["2026-11-20T11:55:00Z", "5m ago"],
    ["2026-11-20T09:00:00Z", "3h ago"],
    ["2026-11-18T12:00:00Z", "2d ago"],
    ["2026-11-20T12:10:00Z", "in 10m"],
  ])("%s -> %s", (iso, expected) => {
    expect(timeAgo(iso, now)).toBe(expected);
  });

  it("handles missing values", () => {
    expect(timeAgo(null)).toBe("—");
  });
});

describe("helpers", () => {
  it("never divides by zero", () => {
    expect(percent(5, 0)).toBe(0);
    expect(percent(1, 4)).toBe(25);
  });
});
