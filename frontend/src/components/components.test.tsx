import { render, screen, within } from "@testing-library/react";

import { JOB_STATUSES } from "../api/types";
import { OutcomeLabel, StatusBadge } from "./StatusBadge";
import { BarList } from "./ui";

describe("StatusBadge", () => {
  it.each(JOB_STATUSES)("shows a text label for %s (never colour alone)", (status) => {
    const { container } = render(<StatusBadge status={status} />);
    expect(container.textContent?.trim().length).toBeGreaterThan(0);
  });

  it("explains the status on hover", () => {
    render(<StatusBadge status="DEAD" />);
    expect(screen.getByText("Dead-letter")).toHaveAttribute("title", "Retries exhausted; needs a human");
  });
});

describe("OutcomeLabel", () => {
  it("labels an attempt that is still running", () => {
    render(<OutcomeLabel outcome={null} />);
    expect(screen.getByText("In progress")).toBeInTheDocument();
  });
  it("labels lease expiry in plain words", () => {
    render(<OutcomeLabel outcome="LEASE_EXPIRED" />);
    expect(screen.getByText("Lease expired")).toBeInTheDocument();
  });
});

describe("BarList", () => {
  it("writes every value as text, so the bars double as a table", () => {
    render(
      <BarList
        ariaLabel="jobs by status"
        items={[
          { key: "a", label: "Completed", value: 1234 },
          { key: "b", label: "Dead-letter", value: 0 },
        ]}
      />,
    );
    const list = screen.getByRole("list", { name: "jobs by status" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Completed");
    expect(rows[0]).toHaveTextContent(new Intl.NumberFormat().format(1234));
    expect(rows[1]).toHaveTextContent("0");
  });
});
