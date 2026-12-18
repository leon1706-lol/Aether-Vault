// The website's price calculator, run against its real script, template and plan file.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";

const read = (path: string) => readFileSync(`${process.cwd()}/../${path}`, "utf-8");
const form = () => document.getElementById("calculator") as HTMLFormElement;
const result = () => document.getElementById("calc-result")!.textContent;

function set(values: Record<string, string>) {
  for (const [name, value] of Object.entries(values)) (form().elements.namedItem(name) as HTMLInputElement).value = value;
  form().dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  const template = read("website/templates/pricing.html");
  const calculator = template.slice(template.indexOf('<form class="calc"'), template.indexOf("</form>") + 7);
  const catalog = JSON.parse(read("python/av_server/plans.json"));
  const plans = JSON.stringify({ plans: catalog.plans, vat: { name: "Germany", basis_points: 1900 } });
  document.body.innerHTML = `${calculator}<script type="application/json" id="plans">${plans}</script>`;
  new Function("module", read("website/assets/pricing.js"))(undefined);
});

describe("price calculator", () => {
  it("shows a total and what it is made of", () => {
    expect(result()).toContain("€53.55 a month including VAT");
    expect(result()).toContain("3 users €45 · 750 GB storage included · Germany VAT €8.55");
  });

  it("charges for data over the included amount, up to the limit", () => {
    set({ users: "1", storage: "1000" });
    expect(result()).toContain("750 GB over the included 250 GB €22.50");
    set({ cap: "10" });
    expect(result()).toContain("€10");
    expect(result()).toContain("uploads beyond it are refused");
  });

  it("fixes the users at one for Pro and counts extra users for Enterprise", () => {
    set({ plan: "pro" });
    expect((form().elements.namedItem("users") as HTMLInputElement).disabled).toBe(true);
    expect(result()).toContain("€9.52");
    set({ plan: "enterprise", users: "12" });
    expect(result()).toContain("base €499 · 2 extra users €58");
  });

  it("says what is wrong with the input", () => {
    set({ users: "9" });
    expect(result()).toContain("Team allows at most 5 users");
    set({ users: "" });
    expect(result()).toBe("Enter whole numbers of users and GB.");
  });
});
