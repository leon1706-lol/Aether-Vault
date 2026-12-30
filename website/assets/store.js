// Narrows the plugin list; without scripting the whole list stays visible.
(function () {
  var form = document.getElementById("store-filter");
  if (!form) return;
  var search = document.getElementById("store-search");
  var label = document.getElementById("store-label");
  var kind = document.getElementById("store-kind");
  var empty = document.getElementById("store-empty");
  var cards = Array.prototype.slice.call(document.querySelectorAll(".plugin"));
  function apply() {
    var words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    var shown = 0;
    cards.forEach(function (card) {
      var match = (!label.value || card.dataset.label === label.value) &&
        (!kind.value || card.dataset.kind === kind.value) &&
        words.every(function (word) { return card.dataset.words.indexOf(word) !== -1; });
      card.hidden = !match;
      if (match) shown += 1;
    });
    empty.hidden = shown !== 0;
  }
  form.hidden = false;
  form.addEventListener("input", apply);
  form.addEventListener("submit", function (event) { event.preventDefault(); });
})();
