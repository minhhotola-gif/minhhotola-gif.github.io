/**
 * newsletter.js — FormSubmit AJAX collector for homepage, category, & article slots.
 * Renders inside [data-newsletter-slot] or binds existing [data-newsletter-form].
 * Guardrail: strictly verifies data.success === "true" || data.success === true.
 */
(function () {
  "use strict";

  var CONFIG_URL = "/data/newsletter_config.json";

  async function loadConfig() {
    var resp = await fetch(CONFIG_URL, { cache: "no-store" });
    if (!resp.ok) {
      throw new Error("Failed to load newsletter config");
    }
    return resp.json();
  }

  function buildNewsletterBox(slot, config) {
    var box = document.createElement("section");
    box.className = "newsletter-box";
    box.setAttribute("aria-label", "Newsletter Signup");

    var heading = document.createElement("h3");
    heading.textContent = config.heading || "Get Our Top Stories & Briefings";

    var subtext = document.createElement("p");
    subtext.textContent =
      config.subtext ||
      "Curated updates delivered directly to your inbox. Unsubscribe anytime.";

    var form = document.createElement("form");
    form.className = "newsletter-form";
    form.setAttribute("data-newsletter-form", "true");

    var row = document.createElement("div");
    row.className = "newsletter-form-row";

    var emailInput = document.createElement("input");
    emailInput.type = "email";
    emailInput.name = "email";
    emailInput.required = true;
    emailInput.autocomplete = "email";
    emailInput.placeholder = "you@example.com";
    emailInput.className = "newsletter-input";
    emailInput.setAttribute("aria-label", "Email address");

    var freqSelect = document.createElement("select");
    freqSelect.name = "frequency";
    freqSelect.className = "newsletter-select";
    freqSelect.setAttribute("aria-label", "Delivery frequency");
    ["Daily", "Every 3 Days", "Weekly"].forEach(function (optLabel) {
      var opt = document.createElement("option");
      opt.value = optLabel;
      opt.textContent = optLabel;
      if ((config.default_frequency || "Every 3 Days") === optLabel) {
        opt.selected = true;
      }
      freqSelect.appendChild(opt);
    });

    var submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "newsletter-submit";
    submitBtn.textContent = "Subscribe";

    row.appendChild(emailInput);
    row.appendChild(freqSelect);
    row.appendChild(submitBtn);

    var statusEl = document.createElement("p");
    statusEl.className = "newsletter-status";
    statusEl.setAttribute("data-newsletter-status", "true");
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");

    form.appendChild(row);
    form.appendChild(statusEl);

    box.appendChild(heading);
    box.appendChild(subtext);
    box.appendChild(form);

    slot.innerHTML = "";
    slot.appendChild(box);
    return form;
  }

  async function handleSubmit(form, endpoint) {
    var emailInput = form.querySelector('input[name="email"]');
    var freqSelect = form.querySelector('select[name="frequency"]');
    var statusEl = form.querySelector("[data-newsletter-status]");
    var email = emailInput ? emailInput.value.trim() : "";
    var frequency = freqSelect ? freqSelect.value : "Every 3 Days";

    if (!email || email.indexOf("@") === -1) {
      if (statusEl) statusEl.textContent = "Please enter a valid email address.";
      return;
    }

    if (!endpoint) {
      if (statusEl) statusEl.textContent = "Newsletter endpoint is not configured.";
      return;
    }

    if (statusEl) statusEl.textContent = "Subscribing...";

    try {
      var resp = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Accept": "application/json"
        },
        body: JSON.stringify({
          email: email,
          frequency: frequency,
          category: (document.body && document.body.dataset && document.body.dataset.category) || "general",
          _subject: "New Newsletter Subscriber",
          _template: "table"
        })
      });
      var data = await resp.json();

      if (data && (data.success === "true" || data.success === true)) {
        if (statusEl) statusEl.textContent = "Subscribed! Check your inbox soon.";
        form.reset();
      } else {
        if (statusEl) statusEl.textContent = "Subscription could not be confirmed. Please try again.";
      }
    } catch (err) {
      if (statusEl) statusEl.textContent = "Network error. Please try again later.";
    }
  }

  function bindForm(form, endpoint) {
    if (form.dataset.newsletterBound === "1") return;
    form.dataset.newsletterBound = "1";
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      handleSubmit(form, endpoint);
    });
  }

  async function initNewsletter() {
    var slots = document.querySelectorAll("[data-newsletter-slot]");
    var existingForms = document.querySelectorAll("[data-newsletter-form]");
    if (!slots.length && !existingForms.length) return;

    var config;
    try {
      config = await loadConfig();
    } catch (e) {
      return;
    }

    slots.forEach(function (slot) {
      var existingInside = slot.querySelector("[data-newsletter-form]");
      if (!existingInside) {
        var form = buildNewsletterBox(slot, config);
        bindForm(form, config.endpoint);
      }
    });

    document.querySelectorAll("[data-newsletter-form]").forEach(function (form) {
      bindForm(form, config.endpoint);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initNewsletter);
  } else {
    initNewsletter();
  }
})();
