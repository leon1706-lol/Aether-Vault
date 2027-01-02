import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { UnauthorizedError } from "@/lib/api";
import { useResource } from "../useResource";

describe("useResource", () => {
  it("is loading until the answer is in, and again when the key changes", async () => {
    const load = vi.fn(async () => ["a"]);
    const hook = renderHook(({ key }) => useResource(load, { key }), { initialProps: { key: "one" } });
    expect(hook.result.current).toMatchObject({ loading: true, data: null, empty: false });
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    expect(hook.result.current).toMatchObject({ data: ["a"], error: null, empty: false, signedOut: false });
    hook.rerender({ key: "two" });
    expect(hook.result.current.loading).toBe(true);
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("names an empty answer and a lost sign-in", async () => {
    const empty = renderHook(() => useResource(async () => []));
    await waitFor(() => expect(empty.result.current.empty).toBe(true));
    const out = renderHook(() => useResource(() => Promise.reject(new UnauthorizedError())));
    await waitFor(() => expect(out.result.current.signedOut).toBe(true));
    expect(out.result.current.error).toContain("access token");
  });

  it("drops the answer to an earlier question", async () => {
    const answers: ((value: string) => void)[] = [];
    const load = () => new Promise<string>((resolve) => answers.push(resolve));
    const hook = renderHook(({ key }) => useResource(load, { key }), { initialProps: { key: "one" } });
    hook.rerender({ key: "two" });
    await act(async () => answers[1]("two"));
    await act(async () => answers[0]("one"));
    expect(hook.result.current.data).toBe("two");
  });

  it("loads again on its own while it is live", async () => {
    vi.useFakeTimers();
    try {
      const load = vi.fn().mockResolvedValueOnce(1).mockRejectedValueOnce(new Error("down")).mockResolvedValue(3);
      const hook = renderHook(() => useResource(load, { every: 1000 }));
      await act(() => vi.advanceTimersByTimeAsync(0));
      expect(hook.result.current.data).toBe(1);
      await act(() => vi.advanceTimersByTimeAsync(1000));
      expect(hook.result.current).toMatchObject({ data: 1, error: "down" });
      await act(() => vi.advanceTimersByTimeAsync(2000)); // the next try waits twice as long
      expect(hook.result.current).toMatchObject({ data: 3, error: null });
      hook.unmount();
    } finally {
      vi.useRealTimers();
    }
  });
});
