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
    doc.querySelectorAll("[data-net]").forEach(function (el) {
      var net = Number(el.getAttribute("data-net"));
      var gross = net + roundHalfUp(net * vat.basis_points, 10000);
      el.textContent = company() ? euros(net) + " plus VAT"
        : euros(gross) + " incl. " + vat.basis_points / 100 + "% VAT (" + vat.name + ")";
    });
  }
  function calculate() {
    var out = doc.getElementById("calc-result");
    var plan = form.elements.plan.value;
    try {
      var bill = invoiceLines(catalog, plan, Number(form.elements.users.value), Number(form.elements.storage.value), [],
                              Math.round(Number(form.elements.cap.value) * 100));
      var total = company() ? bill.total : bill.total + roundHalfUp(bill.total * vat.basis_points, 10000);
      out.textContent = euros(total) + " a month " + (company() ? "plus VAT" : "including VAT")
        + (bill.storage ? " (" + euros(bill.storage) + " net of it for extra storage)" : "");
    } catch (error) {
      out.textContent = error.message === "too many users"
        ? catalog.plans[plan].title + " allows at most " + catalog.plans[plan].max_users + " users."
        : "Enter whole numbers of users and GB.";
    }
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
