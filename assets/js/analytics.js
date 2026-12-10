/**
 * analytics.js — GoatCounter + GA4 dual-layer measurement loader.
 * Dynamically loads /data/analytics_config.json and initializes configured trackers.
 */
(function () {
  "use strict";

  var CONFIG_URL = "/data/analytics_config.json";

  function loadGoatCounter(siteCode) {
    var code = (siteCode || "").trim();
    if (!code || code === "your-site-code") return;
    if (document.querySelector('script[data-goatcounter]')) return;

    var s = document.createElement("script");
    s.async = true;
    s.src = "//gc.zgo.at/count.js";
    s.setAttribute("data-goatcounter", "https://" + encodeURIComponent(code) + ".goatcounter.com/count");
    document.head.appendChild(s);
  }

  function loadGA4(measurementId) {
    var id = (measurementId || "").trim();
    if (!id || id === "G-XXXXXXXXXX" || !/^G-[A-Z0-9]+$/i.test(id)) return;
    if (window.gtag) return;

    var s = document.createElement("script");
    s.async = true;
    s.src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(id);
    document.head.appendChild(s);

    window.dataLayer = window.dataLayer || [];
    window.gtag = function () {
      window.dataLayer.push(arguments);
    };
    window.gtag("js", new Date());
    window.gtag("config", id);
  }

  async function initAnalytics() {
    try {
      var resp = await fetch(CONFIG_URL, { cache: "no-store" });
      if (!resp.ok) return;
      var config = await resp.json();
      if (!config || typeof config !== "object") return;
      loadGoatCounter(config.goatcounter_site);
      loadGA4(config.ga4_measurement_id);
    } catch (e) {
      // Analytics failure must never disrupt page rendering
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAnalytics);
  } else {
    initAnalytics();
  }
})();
