// No dependencies. Everything degrades to a plain page when scripting or motion is off.
(function () {
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // scroll reveal and the product-shot tilt-in
  var io = "IntersectionObserver" in window && !reduced
    ? new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
        });
      }, { rootMargin: "0px 0px -10% 0px" })
    : null;
  document.querySelectorAll(".reveal,.shot").forEach(function (el) {
    if (io) io.observe(el); else el.classList.add("in");
  });
  document.querySelectorAll("[data-stagger]").forEach(function (group) {
    Array.prototype.forEach.call(group.children, function (child, i) {
      child.classList.add("reveal");
      child.style.setProperty("--d", i * 60 + "ms");
      if (io) io.observe(child); else child.classList.add("in");
    });
  });

  // navbar: full width, then a floating pill after 24px
  var nav = document.querySelector(".nav");
  function onScroll() { if (nav) nav.classList.toggle("scrolled", window.scrollY > 24); }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // hero typewriter: 55ms per character, hold 1.6s, delete at 30ms
  var target = document.querySelector("[data-typewriter]");
  if (target && !reduced) {
    var words = JSON.parse(target.getAttribute("data-typewriter"));
    var w = 0, i = 0, deleting = false;
    (function tick() {
      var word = words[w];
      target.textContent = word.slice(0, i);
      var delay = deleting ? 30 : 55;
      if (!deleting && i === word.length) { deleting = true; delay = 1600; }
      else if (deleting && i === 0) { deleting = false; w = (w + 1) % words.length; delay = 300; }
      else i += deleting ? -1 : 1;
      setTimeout(tick, delay);
    })();
  }

  // detected OS for the hero download button
  var hint = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
  var os = /mac/i.test(hint) ? "macOS" : /win/i.test(hint) ? "Windows" : "Linux";
  document.querySelectorAll("[data-os]").forEach(function (el) { el.textContent = os; });
  var link = document.querySelector("[data-os-link]");
  if (link) {
    var map = { Windows: "Aether-Vault_x64-setup.exe", macOS: "Aether-Vault_universal.dmg", Linux: "Aether-Vault_amd64.AppImage" };
    link.setAttribute("href", link.getAttribute("data-base") + map[os]);
  }

  // copy to clipboard with a short confirmation
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var original = btn.textContent;
      var text = btn.getAttribute("data-copy");
      var done = function () { btn.textContent = "Copied"; setTimeout(function () { btn.textContent = original; }, 1200); };
      if (navigator.clipboard) navigator.clipboard.writeText(text).then(done); else done();
    });
  });

  // stat count-up (600ms, ease-out cubic) when first visible
  document.querySelectorAll("[data-count]").forEach(function (el) {
    var end = parseFloat(el.getAttribute("data-count")), suffix = el.getAttribute("data-suffix") || "";
    if (reduced || !("IntersectionObserver" in window)) return;
    var seen = new IntersectionObserver(function (entries) {
      if (!entries[0].isIntersecting) return;
      seen.disconnect();
      var start = performance.now();
      (function frame(now) {
        var t = Math.min(1, (now - start) / 600), eased = 1 - Math.pow(1 - t, 3);
        el.textContent = Math.round(end * eased) + suffix;
        if (t < 1) requestAnimationFrame(frame);
      })(start);
    });
    seen.observe(el);
  });

  // problems page: filter chips
  var chips = document.querySelectorAll(".chip[data-filter]");
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      var group = chip.getAttribute("data-group"), value = chip.getAttribute("data-filter");
      document.querySelectorAll('.chip[data-group="' + group + '"]').forEach(function (c) {
        c.setAttribute("aria-pressed", c === chip ? "true" : "false");
      });
      var active = {};
      document.querySelectorAll('.chip[aria-pressed="true"]').forEach(function (c) { active[c.getAttribute("data-group")] = c.getAttribute("data-filter"); });
      document.querySelectorAll(".problem").forEach(function (card) {
        var ok = (active.severity === "all" || card.getAttribute("data-severity") === active.severity)
              && (active.status === "all" || card.getAttribute("data-status") === active.status);
        card.hidden = !ok;
      });
    });
  });
})();
