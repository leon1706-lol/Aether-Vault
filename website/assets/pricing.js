// The browser copy of av_server.pricing.invoice_lines; both are checked against tests/pricing_cases.json.
(function (root) {
  function roundHalfUp(n, d) { return Math.floor((2 * n + d) / (2 * d)); }

  function invoiceLines(catalog, planId, users, storedGb, discounts, cap) {
    var plan = catalog.plans[planId];
    if (!plan || !(users >= 1) || users % 1 || !(storedGb >= 0) || storedGb % 1) throw new Error("invalid input");
    if (plan.max_users !== null && users > plan.max_users) throw new Error("too many users");
    var percent = Math.max.apply(null, [0].concat(discounts || []));
    var extraUsers = plan.included_users === null ? 0 : Math.max(0, users - plan.included_users);
    var userCents = extraUsers * plan.per_user;
    var included = plan.storage_gb + plan.storage_per_user_gb * users;
    var extraGb = Math.max(0, storedGb - included);
    var storage = Math.min(extraGb * plan.overage_cents_per_gb, cap || 0);
    var discount = roundHalfUp((plan.base + userCents) * percent, 100);
    return { base: plan.base, users: userCents, storage: storage, discount: discount,
             total: plan.base + userCents + storage - discount };
  }

  if (typeof module !== "undefined") { module.exports = { invoiceLines: invoiceLines, roundHalfUp: roundHalfUp }; return; }

  var data = root.document.getElementById("plans");
  if (!data) return;
  var doc = root.document, catalog = JSON.parse(data.textContent);
  var vat = catalog.vat, form = doc.getElementById("calculator");

  function euros(cents) {
    return "\u20ac" + (cents / 100).toLocaleString("en", { minimumFractionDigits: cents % 100 ? 2 : 0, maximumFractionDigits: 2 });
  }
  function company() { var on = doc.querySelector('input[name="buyer"]:checked'); return !!on && on.value === "company"; }

  function prices() {
    doc.querySelectorAll("[data-amount]").forEach(function (el) {
      var net = Number(el.getAttribute("data-amount"));
      el.textContent = euros(company() ? net : net + roundHalfUp(net * vat.basis_points, 10000));
    });
    doc.querySelectorAll("[data-net]").forEach(function (el) {
      var net = Number(el.getAttribute("data-net"));
      var gross = net + roundHalfUp(net * vat.basis_points, 10000);
      el.textContent = company() ? euros(net) + " plus VAT"
        : euros(gross) + " incl. " + vat.basis_points / 100 + "% VAT (" + vat.name + ")";
    });
  }
  function calculate() {
    var out = doc.getElementById("calc-result");
    var id = form.elements.plan.value, plan = catalog.plans[id], users = form.elements.users;
    // A plan for one person takes the number of users out of the question.
    users.disabled = plan.max_users === 1;
    if (users.disabled) users.value = 1;
    var count = Number(users.value), gb = Number(form.elements.storage.value), limit = form.elements.cap.value;
    try {
      // Without a limit the whole extra storage is shown; a limit caps what is charged.
      var cap = limit === "" ? Number.MAX_SAFE_INTEGER : Math.round(Number(limit) * 100);
      var bill = invoiceLines(catalog, id, count, gb, [], cap);
      var vatCents = company() ? 0 : roundHalfUp(bill.total * vat.basis_points, 10000);
      var included = plan.storage_gb + plan.storage_per_user_gb * count;
      var extraGb = Math.max(0, gb - included);
      var parts = [];
      if (bill.base) parts.push("base " + euros(bill.base));
      if (bill.users) parts.push(plan.included_users ? (count - plan.included_users) + " extra users " + euros(bill.users)
        : count + " users " + euros(bill.users));
      parts.push(extraGb ? extraGb.toLocaleString("en") + " GB over the included " + included.toLocaleString("en") + " GB " + euros(bill.storage)
        : included.toLocaleString("en") + " GB storage included");
      if (vatCents) parts.push(vat.name + " VAT " + euros(vatCents));
      var short = bill.storage < extraGb * plan.overage_cents_per_gb;
      lines(out, euros(bill.total + vatCents) + " a month " + (company() ? "plus VAT" : "including VAT"),
            parts.join(" \u00b7 ") + (short ? ". Your limit does not cover all of it: uploads beyond it are refused." : ""));
    } catch (error) {
      lines(out, error.message === "too many users"
        ? plan.title + " allows at most " + plan.max_users + " users. Choose a larger plan."
        : "Enter whole numbers of users and GB.", "");
    }
  }
  function lines(out, total, detail) {
    var small = doc.createElement("small");
    small.textContent = detail;
    out.textContent = total;
    out.appendChild(small);
  }
  function update() { prices(); if (form) calculate(); }
  doc.querySelectorAll('input[name="buyer"]').forEach(function (i) { i.addEventListener("change", update); });
  if (form) { form.addEventListener("input", calculate); form.addEventListener("submit", function (e) { e.preventDefault(); }); }

  var tabs = doc.querySelectorAll("[data-tab]");
  function show(name) {
    tabs.forEach(function (t) { t.setAttribute("aria-pressed", t.getAttribute("data-tab") === name ? "true" : "false"); });
    doc.querySelectorAll("[data-panel]").forEach(function (p) { p.hidden = p.getAttribute("data-panel") !== name; });
  }
  tabs.forEach(function (t) { t.addEventListener("click", function () { show(t.getAttribute("data-tab")); }); });
  if (tabs.length) show(tabs[0].getAttribute("data-tab"));
  update();
})(typeof window === "undefined" ? this : window);
