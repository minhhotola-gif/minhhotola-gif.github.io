/**
 * tools.js — Calculators for /tools/ pages. Runs entirely in the browser.
 */
(function () {
  "use strict";

  function clamp(value, min, max) {
    var n = Number(value);
    if (!isFinite(n)) n = 0;
    return Math.min(Math.max(n, min), max);
  }

  function field(id, min, max) {
    return clamp(document.getElementById(id).value, min, max);
  }

  function fmt(n) {
    return Math.round(n).toLocaleString("en-US");
  }

  function money(n) {
    return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
  }

  // rows: [{ watts, hours, percent }]
  function powerNeeds(rows, usablePercent) {
    var energy = 0;
    var load = 0;
    rows.forEach(function (row) {
      energy += row.watts * row.hours * row.percent / 100;
      if (row.hours > 0) load += row.watts;
    });
    return { energy: energy, capacity: energy / (usablePercent / 100), load: load };
  }

  function airNeeds(length, width, height) {
    var cadr = length * width * 2 / 3 * Math.max(height / 8, 1);
    return { area: length * width, cadr: cadr, airChanges: cadr * 60 / (length * width * height) };
  }

  function savingsComparison(amount, apy, tbill, fed, state) {
    var keepSavings = 1 - fed / 100 - state / 100;
    var keepTbill = 1 - fed / 100;
    return {
      savings: amount * apy / 100 * keepSavings,
      tbill: amount * tbill / 100 * keepTbill,
      breakEvenApy: tbill * keepTbill / keepSavings
    };
  }

  var renderers = {
    power: function (form) {
      var rows = Array.prototype.map.call(form.querySelectorAll("tbody tr"), function (tr) {
        var inputs = tr.querySelectorAll("input");
        return {
          watts: clamp(inputs[0].value, 0, 100000),
          hours: clamp(inputs[1].value, 0, 10000),
          percent: clamp(inputs[2].value, 0, 100)
        };
      });
      var r = powerNeeds(rows, field("efficiency", 1, 100));
      return "Look for at least " + fmt(r.capacity) + " Wh of rated capacity. Your devices use about " +
        fmt(r.energy) + " Wh, and up to " + fmt(r.load) + " W if everything runs at once.";
    },
    air: function () {
      var r = airNeeds(field("length", 1, 1000), field("width", 1, 1000), field("height", 6, 40));
      return "Look for a smoke CADR of at least " + fmt(Math.ceil(r.cadr)) + " for this " + fmt(r.area) +
        " sq ft room. That is about " + r.airChanges.toFixed(1) + " air changes an hour.";
    },
    savings: function () {
      var r = savingsComparison(field("amount", 0, 1e9), field("apy", 0, 100), field("tbill", 0, 100),
        field("fed", 0, 60), field("state", 0, 20));
      var gap = Math.abs(r.tbill - r.savings);
      var winner = gap < 0.005 ? "Both pay the same after tax." :
        (r.tbill > r.savings ? "The T-bill" : "The savings account") + " pays " + money(gap) + " more after tax.";
      return "Savings account: " + money(r.savings) + " a year after tax. T-bill: " + money(r.tbill) + ". " + winner +
        " Break-even savings APY: " + r.breakEvenApy.toFixed(2) + "%.";
    }
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { powerNeeds: powerNeeds, airNeeds: airNeeds, savingsComparison: savingsComparison };
    return;
  }

  function init() {
    var form = document.getElementById("tool");
    if (!form) return;
    var render = renderers[form.getAttribute("data-tool")];
    var output = document.getElementById("result");
    function update() {
      output.textContent = render(form);
    }
    form.addEventListener("input", update);
    form.addEventListener("submit", function (event) {
      event.preventDefault();
    });
    update();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
