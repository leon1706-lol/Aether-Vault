import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { EmptyState, ErrorState } from "@/ui/States";

it("EmptyState shows its title and optional hint", () => {
  const { rerender } = render(<EmptyState title="Nothing here" />);
  expect(screen.getByRole("status")).toHaveTextContent("Nothing here");
  rerender(<EmptyState title="Nothing here" hint="Try av run start" />);
  expect(screen.getByText("Try av run start")).toBeInTheDocument();
});

it("ErrorState offers Retry only when it can retry", async () => {
  const retry = vi.fn();
  const { rerender } = render(<ErrorState message="boom" />);
  expect(screen.getByRole("alert")).toHaveTextContent("boom");
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<ErrorState message="boom" onRetry={retry} />);
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledOnce();
});
