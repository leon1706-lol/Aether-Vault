import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ConnectPage from "@/areas/accounts/ConnectScreen";
import ImproverPage from "../improver/page";
import RunPage from "../run/page";

const nav = vi.hoisted(() => ({ id: null as string | null }));
const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useSearchParams: () => ({ get: () => nav.id }), useRouter: () => ({ push }) }));
vi.mock("@/areas/runs/RunsPanel", () => ({
  RunsPanel: (p: { initialRunId?: string }) => <div data-testid="runs">run:{p.initialRunId}</div>,
}));
vi.mock("@/areas/agents/ImproverPanel", () => ({ ImproverPanel: () => <div data-testid="improver" /> }));

describe("run and improver routes", () => {
  it("opens the run given in ?id and explains when there is none", () => {
    nav.id = null;
    const { unmount } = render(<RunPage />);
    expect(screen.getByText("No run selected")).toBeInTheDocument();
    unmount();
    nav.id = "abc123";
    render(<RunPage />);
    expect(screen.getByTestId("runs")).toHaveTextContent("run:abc123");
  });

  it("renders the improver panel", () => {
    render(<ImproverPage />);
    expect(screen.getByTestId("improver")).toBeInTheDocument();
  });
});

describe("connect page", () => {
  beforeEach(() => {
    window.localStorage.clear();
    push.mockReset();
  });

  it("saves the URL and token once /api/health answers", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path.endsWith("/api/auth/handoff")) return { ok: true, status: 200, json: async () => ({ code: "c1" }) };
      if (path.endsWith("/api/auth/handoff/redeem")) return { ok: true, status: 200, json: async () => ({ access_token: "avh_x", expires_in: 3600 }) };
      return { ok: true, status: 200, json: async () => ({}) };
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<ConnectPage />);
    const [url, token] = screen.getAllByRole("textbox").concat(document.querySelector("input[type=password]") as HTMLElement);
    await userEvent.clear(url);
    await userEvent.type(url, "http://reg:8000/");
    await userEvent.type(token, " tok ");
    await userEvent.click(screen.getByRole("button", { name: /test and connect/i }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/"));
    expect(window.localStorage.getItem("av.apiUrl")).toBe("http://reg:8000");
    expect(window.localStorage.getItem("aether-vault:api-token")).toBeNull();
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/api/auth/handoff"))).toBe(true);
  });

  it("shows why it could not connect and saves nothing", async () => {
    // The first call is the shell asking for the current server's health; the two after it are the button's.
    const fetchMock = vi.fn().mockRejectedValueOnce("shell").mockResolvedValueOnce({ ok: false, status: 503 }).mockRejectedValueOnce("offline");
    vi.stubGlobal("fetch", fetchMock);
    render(<ConnectPage />);
    await userEvent.click(screen.getByRole("button", { name: /test and connect/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 503");
    await userEvent.click(screen.getByRole("button", { name: /test and connect/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("offline"));
    expect(push).not.toHaveBeenCalled();
    expect(window.localStorage.getItem("av.apiUrl")).toBeNull();
  });
});
