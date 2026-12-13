import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RootLayout, { metadata } from "../layout";

vi.mock("../globals.css", () => ({}));
vi.mock("@/components/TokenGate", () => ({
  TokenGate: ({ children }: { children: React.ReactNode }) => <div data-testid="gate">{children}</div>,
}));

describe("RootLayout", () => {
  it("declares page metadata", () => {
    expect(metadata.title).toBe("Aether-Vault Dashboard");
    expect(String(metadata.description)).toContain("model versioning");
  });

  it("wraps its children in the token gate", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<RootLayout><p>inside</p></RootLayout>, { container: document });
    expect(screen.getByTestId("gate")).toContainElement(screen.getByText("inside"));
    errors.mockRestore();
  });
});
