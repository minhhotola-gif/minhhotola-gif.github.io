/**
 * promo.js — Category-aware affiliate product card & UTM rotation module.
 * Loads /data/promo_products.json, matches document.body.dataset.category
 * (falling back to "general"), appends UTM params, and renders sidebar,
 * inline, and mobile sticky promo widgets.
 */
(function () {
  "use strict";

  var CONFIG_URL = "/data/promo_products.json";
  var DISMISS_KEY = "news_sticky_promo_dismissed";

  function buildUtmUrl(baseUrl, source, medium, campaign, content) {
    try {
      var url = new URL(baseUrl, window.location.origin);
      if (/(^|\.)amazon\.com$/.test(url.hostname)) return url.toString();
      url.searchParams.set("utm_source", source || "brightlifewire");
      url.searchParams.set("utm_medium", medium || "affiliate_card");
      url.searchParams.set("utm_campaign", campaign || "evergreen");
      if (content) {
        url.searchParams.set("utm_content", content);
      }
      return url.toString();
    } catch (e) {
      return baseUrl;
    }
  }

  function isValidAffiliateUrl(rawUrl) {
    var val = String(rawUrl || "").trim().toLowerCase();
    if (!val || val === "#" || val.indexOf("your-store.com") !== -1 || val.indexOf("example.com") !== -1) {
      return false;
    }
    return val.indexOf("https://") === 0 || val.indexOf("http://") === 0;
  }

  function resolveProductUrls(data) {
    var tag = String((data && data.amazon_tag) || "").trim();
    var categories = (data && data.categories) || {};
    Object.keys(categories).forEach(function (key) {
      categories[key].forEach(function (product) {
        if (!product.url && product.amazon_search && tag) {
          product.url = "https://www.amazon.com/s?k=" + encodeURIComponent(product.amazon_search) +
            "&tag=" + encodeURIComponent(tag);
        }
      });
    });
  }

  function pickProducts(data, category) {
    var categories = (data && data.categories) || {};
    var matched = Array.isArray(categories[category]) ? categories[category].filter(function (p) {
      return p && isValidAffiliateUrl(p.url);
    }) : [];
    if (matched.length > 0) {
      return matched;
    }
    var fallback = Array.isArray(categories.general) ? categories.general.filter(function (p) {
      return p && isValidAffiliateUrl(p.url);
    }) : [];
    return fallback;
  }

  function renderCard(product, defaults, disclosure, layout) {
    var card = document.createElement("aside");
    card.className = "promo-card" + (layout === "inline" ? " promo-inline" : " promo-sidebar");
    card.setAttribute("aria-label", "Partner Recommendation");

    var header = document.createElement("div");
    header.className = "promo-card-header";

    var badge = document.createElement("span");
    badge.className = "promo-badge";
    badge.textContent = product.badge || "Recommended";

    var tag = document.createElement("span");
    tag.className = "promo-disclosure-tag";
    tag.textContent = "Partner Link";

    header.appendChild(badge);
    header.appendChild(tag);

    var title = document.createElement("h3");
    title.textContent = product.title || "Featured Reader Resource";

    var desc = document.createElement("p");
    desc.textContent = product.description || "";

    var cta = document.createElement("a");
    cta.className = "promo-cta";
    cta.href = buildUtmUrl(
      product.url || "#",
      defaults.utm_source,
      layout === "inline" ? "inline_promo" : defaults.utm_medium,
      product.utm_campaign || defaults.utm_campaign,
      product.utm_content || product.id
    );
    cta.target = "_blank";
    cta.rel = "sponsored noopener noreferrer";
    cta.textContent = product.cta_text || "Learn More";

    var note = document.createElement("p");
    note.className = "promo-disclosure-note";
    note.textContent = disclosure || "Editorial Partner: We may earn a commission from qualifying links.";

    card.appendChild(header);
    card.appendChild(title);
    card.appendChild(desc);
    card.appendChild(cta);
    card.appendChild(note);
    return card;
  }

  function renderStickyBar(product, defaults) {
    try {
      if (window.sessionStorage && sessionStorage.getItem(DISMISS_KEY) === "1") {
        return;
      }
    } catch (e) {
      // Ignore storage access errors
    }

    var container = document.querySelector("[data-promo-sticky]");
    if (!container) {
      container = document.createElement("div");
      container.setAttribute("data-promo-sticky", "true");
      document.body.appendChild(container);
    }

    container.className = "mobile-sticky-promo";
    container.innerHTML = "";

    var textWrap = document.createElement("div");
    textWrap.className = "mobile-sticky-promo-text";

    var title = document.createElement("div");
    title.className = "mobile-sticky-promo-title";
    title.textContent = product.title || "Reader Pick";

    var sub = document.createElement("div");
    sub.className = "mobile-sticky-promo-sub";
    sub.textContent = (product.badge ? product.badge + " · " : "") + "Partner Link";

    textWrap.appendChild(title);
    textWrap.appendChild(sub);

    var cta = document.createElement("a");
    cta.className = "mobile-sticky-promo-btn";
    cta.href = buildUtmUrl(
      product.url || "#",
      defaults.utm_source,
      "mobile_sticky",
      product.utm_campaign || defaults.utm_campaign,
      product.utm_content || product.id
    );
    cta.target = "_blank";
    cta.rel = "sponsored noopener noreferrer";
    cta.textContent = product.cta_text || "View";

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "mobile-sticky-promo-close";
    closeBtn.setAttribute("aria-label", "Dismiss recommendation");
    closeBtn.textContent = "\u00d7";
    closeBtn.addEventListener("click", function () {
      container.hidden = true;
      try {
        if (window.sessionStorage) {
          sessionStorage.setItem(DISMISS_KEY, "1");
        }
      } catch (e) {
        // Ignore storage errors
      }
    });

    container.appendChild(textWrap);
    container.appendChild(cta);
    container.appendChild(closeBtn);
  }

  async function initPromo() {
    var slots = document.querySelectorAll("[data-promo-slot]");
    var stickyHost = document.querySelector("[data-promo-sticky]");
    if (!slots.length && !stickyHost) return;

    var data;
    try {
      var resp = await fetch(CONFIG_URL, { cache: "no-store" });
      if (!resp.ok) return;
      data = await resp.json();
    } catch (e) {
      return;
    }

    if (!data || data.enabled === false) {
      return;
    }

    resolveProductUrls(data);

    var category = (document.body && document.body.dataset && document.body.dataset.category) || "general";
    var products = pickProducts(data, category);
    if (!products.length) return;

    var defaults = data.utm_defaults || {};
    var disclosure = data.disclosure || "";

    slots.forEach(function (slot, idx) {
      var layout = slot.getAttribute("data-promo-layout") || (idx === 0 ? "sidebar" : "inline");
      var product = products[idx % products.length];
      slot.innerHTML = "";
      slot.appendChild(renderCard(product, defaults, disclosure, layout));
    });

    renderStickyBar(products[0], defaults);
  }

  window.SitePromo = {
    buildUtmUrl: buildUtmUrl,
    init: initPromo
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initPromo);
  } else {
    initPromo();
  }
})();
