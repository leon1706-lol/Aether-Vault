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

  // the menu button on narrow screens
  var toggle = document.querySelector(".nav-toggle");
  if (nav && toggle) {
    var menu = function (open) {
      nav.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", String(open));
    };
    toggle.addEventListener("click", function () { menu(!nav.classList.contains("open")); });
    nav.querySelectorAll("nav a").forEach(function (a) { a.addEventListener("click", function () { menu(false); }); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && nav.classList.contains("open")) { menu(false); toggle.focus(); }
    });
  }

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
  // every OS has its own fixed link in the page; the script only shows the one that matches
  document.querySelectorAll("[data-os-dl]").forEach(function (a) { a.hidden = a.getAttribute("data-os-dl") !== os; });

  // copy to clipboard with a short confirmation
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var original = btn.textContent;
      var text = btn.getAttribute("data-copy");
      var done = function () {
        btn.textContent = "Copied ✓";
        btn.classList.add("copied");
        setTimeout(function () { btn.textContent = original; btn.classList.remove("copied"); }, 1200);
      };
      if (navigator.clipboard) navigator.clipboard.writeText(text).then(done); else done();
    });
  });

  // product screens: one at a time; without scripting all of them stay on the page
  var tabs = Array.prototype.slice.call(document.querySelectorAll("[role=tab]"));
  var select = function (tab) {
    tabs.forEach(function (other) {
      var on = other === tab;
      other.setAttribute("aria-selected", on ? "true" : "false");
      other.tabIndex = on ? 0 : -1;
      document.getElementById(other.getAttribute("aria-controls")).hidden = !on;
    });
  };
  tabs.forEach(function (tab, i) {
    tab.addEventListener("click", function () { select(tab); });
    tab.addEventListener("keydown", function (e) {
      var step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!step) return;
      var next = tabs[(i + step + tabs.length) % tabs.length];
      select(next);
      next.focus();
    });
  });
  if (tabs.length) select(tabs[0]);

  // terminals: colour prompts, flags, strings, numbers and JSON keys; offer the commands to copy
  var TOKENS = /(^\$ )|((?<![\w.-])--?[a-z][\w-]*)|("[^"]*"(?=\s*:))|("[^"]*")|((?<![\w.-])\+?\d+(?:\.\d+)?%?(?![\w-]))/g;
  var KINDS = ["tk-prompt", "tk-flag", "tk-key", "tk-str", "tk-num"];
  document.querySelectorAll(".art").forEach(function (art) {
    var walker = document.createTreeWalker(art, NodeFilter.SHOW_TEXT), nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    var commands = [];
    art.querySelectorAll("b").forEach(function (b) {
      if (b.textContent.indexOf("$ ") === 0) commands.push(b.textContent.slice(2));
    });
    nodes.forEach(function (node) {
      var text = node.textContent.replace(/^\n/, ""), last = 0, out = document.createDocumentFragment();
      text.replace(TOKENS, function () {
        var match = arguments[0], at = arguments[arguments.length - 2];
        for (var k = 0; k < KINDS.length && arguments[k + 1] === undefined; k++);
        out.appendChild(document.createTextNode(text.slice(last, at)));
        var span = document.createElement("span");
        span.className = KINDS[k];
        span.textContent = match;
        out.appendChild(span);
        last = at + match.length;
        return match;
      });
      out.appendChild(document.createTextNode(text.slice(last)));
      node.parentNode.replaceChild(out, node);
    });
    if (commands.length && navigator.clipboard) {
      var copy = document.createElement("button");
      copy.type = "button";
      copy.className = "art-copy";
      copy.textContent = "Copy";
      copy.addEventListener("click", function () {
        navigator.clipboard.writeText(commands.join("\n")).then(function () {
          copy.textContent = "Copied ✓";
          setTimeout(function () { copy.textContent = "Copy"; }, 1200);
        });
      });
      art.insertBefore(copy, art.firstChild);
    }
  });

  // cards: a soft orange light follows the pointer
  document.querySelectorAll(".card").forEach(function (card) {
    card.addEventListener("pointermove", function (e) {
      var box = card.getBoundingClientRect();
      card.style.setProperty("--mx", (e.clientX - box.left) + "px");
      card.style.setProperty("--my", (e.clientY - box.top) + "px");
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

  // problems page: filter chips, search and sorting
  var list = document.getElementById("problems");
  if (list) {
    var cards = Array.prototype.slice.call(list.children);
    var search = document.getElementById("problem-search"), sort = document.getElementById("problem-sort");
    var chips = Array.prototype.slice.call(document.querySelectorAll(".chip[data-filter]"));
    var active = { severity: "all", status: "all" };
    var number = function (card, name) { return Number(card.getAttribute("data-" + name)); };
    var orders = {
      open: function (a, b) { return number(a, "done") - number(b, "done") || number(b, "score") - number(a, "score") || number(b, "number") - number(a, "number"); },
      severity: function (a, b) { return number(b, "score") - number(a, "score") || number(b, "number") - number(a, "number"); },
      newest: function (a, b) { return number(b, "number") - number(a, "number"); }
    };
    var apply = function () {
      var words = search.value.trim().toLowerCase(), shown = 0;
      cards.slice().sort(orders[sort.value]).forEach(function (card) { list.appendChild(card); });
      cards.forEach(function (card) {
        var status = active.status === "all" || (active.status === "open" ? card.getAttribute("data-done") === "0" : card.getAttribute("data-status") === active.status);
        var ok = status && (active.severity === "all" || card.getAttribute("data-severity") === active.severity)
              && (!words || card.textContent.toLowerCase().indexOf(words) !== -1);
        card.hidden = !ok;
        if (ok) shown += 1;
      });
      document.getElementById("problem-count").textContent = shown + " shown";
    };
    var press = function (chip) {
      var group = chip.getAttribute("data-group");
      active[group] = chip.getAttribute("data-filter");
      chips.forEach(function (c) { if (c.getAttribute("data-group") === group) c.setAttribute("aria-pressed", c === chip ? "true" : "false"); });
      apply();
    };
    chips.forEach(function (chip) { chip.addEventListener("click", function () { press(chip); }); });
    search.addEventListener("input", apply);
    sort.addEventListener("change", apply);
    var wanted = new URLSearchParams(window.location.search).get("status");
    chips.forEach(function (chip) { if (chip.getAttribute("data-group") === "status" && chip.getAttribute("data-filter") === wanted) press(chip); });
  }
})();
