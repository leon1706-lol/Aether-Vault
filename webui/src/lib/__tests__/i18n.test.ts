import { describe, expect, it } from "vitest";

import en from "../i18n/en.json";
import { t } from "../i18n";

describe("texts", () => {
  it("reads a text by its key and fills what it names", () => {
    expect(t("state.retry")).toBe("Retry");
    (en as Record<string, string>)["test.count"] = "{shown} of {total}";
    expect(t("test.count" as "state.retry", { shown: 2 })).toBe("2 of {total}");
    delete (en as Record<string, string>)["test.count"];
  });

  it("keeps the keys sorted, so two people adding texts do not collide", () => {
    expect(Object.keys(en)).toEqual([...Object.keys(en)].sort());
  });
});
