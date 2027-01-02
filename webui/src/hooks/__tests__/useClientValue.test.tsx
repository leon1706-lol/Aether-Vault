import { render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Page } from "@/components/Page";
import { TopBar } from "@/components/TopBar";
import { useClientValue } from "../useClientValue";
import { browser, desktop } from "@/components/__tests__/helpers";
import { API_URL_STORAGE_KEY } from "@/lib/config";

function Probe() {
  return <span>{useClientValue(() => "browser", "server")}</span>;
}

beforeEach(() => {
  window.localStorage.clear();
  browser();
  // The shell's health check must not settle after this file's DOM is gone ("window is not defined").
  vi.stubGlobal("fetch", () => new Promise(() => {}));
});
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("useClientValue", () => {
  it("renders the server value first and the browser's value after mount", () => {
    expect(renderToString(<Probe />)).toContain("server");
    render(<Probe />);
    expect(screen.getByText("browser")).toBeInTheDocument();
  });
});

describe("what differs between server and browser", () => {
  const bar = <TopBar health={null} loading={false} onRefresh={() => {}} />;

  it("the top bar's server render ignores a saved registry address and the desktop shell", () => {
    window.localStorage.setItem(API_URL_STORAGE_KEY, "http://saved.test:9000");
    desktop({});
    const html = renderToString(bar);
    expect(html).toContain('title="http://localhost:8000"');
    expect(html).not.toContain("saved.test");
    expect(html).toContain('href="/account"');
  });

  it("then shows the saved address and the account switcher", () => {
    window.localStorage.setItem(API_URL_STORAGE_KEY, "http://saved.test:9000");
    desktop({});
    render(bar);
    expect(screen.getByRole("button", { name: /connection details/ })).toHaveAttribute("title", "http://saved.test:9000");
    expect(screen.queryByRole("link", { name: "Account" })).toBeNull();
  });
});

describe("the screens' links before the first connection", () => {
  it("point to the connect screen instead of bouncing back", () => {
    desktop({});
    render(<Page title="Account">x</Page>);
    expect(screen.getByText(/Connect to a registry first/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Overview" })).toBeNull();
  });

  it("show once the desktop app is connected, and always in a browser", () => {
    desktop({});
    window.localStorage.setItem("av.onboarded", "1");
    const { unmount } = render(<Page title="Account">x</Page>);
    expect(screen.getByRole("link", { name: "Overview" })).toBeInTheDocument();
    unmount();
    browser();
    render(<Page title="Account">x</Page>);
    expect(screen.getByRole("link", { name: "Overview" })).toBeInTheDocument();
  });
});
