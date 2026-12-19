import { useEffect, useState } from "react";

/**
 * A value only the browser knows (saved settings, the desktop shell). The first render, on the server and on the client,
 * uses `server`, so hydration matches; the real value arrives in an effect right after.
 */
export function useClientValue<T>(read: () => T, server: T): T {
  const [value, setValue] = useState<T>(server);
  useEffect(() => {
    setValue(read());
    // `read` is a module-level reader; reading once after mount is the point.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return value;
}
