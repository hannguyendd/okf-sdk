import { QueryClient } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { createBackend } from "../test/fakeBackend";
import { server } from "../test/setup";

function start(hash: string, history?: Record<string, Record<string, unknown>[]>) {
  const backend = createBackend();
  if (history) Object.assign(backend.history, history);
  server.use(backend.handler);
  window.location.hash = hash;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<App client={client} />);
  return { backend, user: userEvent.setup() };
}

const calls = async () => within(await screen.findByRole("list", { name: "Calls" }));

describe("history", () => {
  it("opens from the header and lists calls newest first with friendly names", async () => {
    const { user } = start("#/w/w/");
    await user.click(await screen.findByRole("link", { name: "History" }));
    expect(window.location.hash).toBe("#/w/w/history");
    const rows = (await calls()).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("aria-label"))).toEqual(["get failed", "patch ok", "search ok"]);
    expect(within(rows[0]).getAllByText("FileNotFoundError: nope").length).toBeGreaterThan(0);
    // a successful concept call links to the concept; the failed one doesn't
    expect(within(rows[1]).getByRole("link", { name: "tables/users" })).toHaveAttribute("href", "#/w/w/c/tables/users");
    expect(within(rows[0]).queryByRole("link")).not.toBeInTheDocument();
    expect(within(rows[1]).getByText("portal")).toBeInTheDocument();
  });

  it("filters by source and failures", async () => {
    const { user, backend } = start("#/w/w/history");
    await calls();
    await user.click(screen.getByRole("radio", { name: "Agents (MCP)" }));
    await waitFor(async () => expect((await calls()).getAllByRole("listitem")).toHaveLength(2));
    await user.click(screen.getByRole("checkbox", { name: "Only failures" }));
    await waitFor(async () => expect((await calls()).getAllByRole("listitem")).toHaveLength(1));
    expect(backend.calls.some((c) => c.path.includes("/history?") && c.path.includes("source=mcp") && c.path.includes("errors=1"))).toBe(true);
  });

  it("pages back through older calls", async () => {
    const { user } = start("#/w/w/history", {
      w: Array.from({ length: 60 }, (_, i) => ({
        id: i + 1, ts: "2026-12-09T10:00:00.000+00:00", source: "mcp", tool: "list", client: null, run_id: "r",
        ok: true, status: null, error: null, duration_ms: 1, args: {}, result: { count: 0, sample: [] },
      })),
    });
    expect(await (await calls()).findAllByRole("listitem")).toHaveLength(50);
    await user.click(screen.getByRole("button", { name: "Older calls" }));
    await waitFor(async () => expect((await calls()).getAllByRole("listitem")).toHaveLength(60));
    expect(screen.queryByRole("button", { name: "Older calls" })).not.toBeInTheDocument();
  });

  it("says so when there is no history", async () => {
    start("#/w/empty/history");
    expect(await screen.findByText(/Nothing in the history yet/)).toBeInTheDocument();
  });
});
