export const money = (cents: number, currency = "eur") =>
  new Intl.NumberFormat("en", { style: "currency", currency: currency.toUpperCase() }).format(cents / 100);

export const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
