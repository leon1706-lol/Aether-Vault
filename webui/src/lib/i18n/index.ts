// Every text of the app and web page by key. `{name}` in a text is filled from `values`.
import en from "./en.json";

export type TextKey = keyof typeof en;

export function t(key: TextKey, values: Record<string, string | number> = {}): string {
  return en[key].replace(/\{(\w+)\}/g, (whole, name: string) => (name in values ? String(values[name]) : whole));
}
