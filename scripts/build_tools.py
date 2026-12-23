"""
build_tools.py — Static calculator pages under /tools/. Each page explains its
formula, shows its assumptions as editable inputs, and links the official source.
"""

from __future__ import annotations

import html
from typing import Any

_POWER_BODY = """
<p>To run essentials through an outage, add up each device's watts multiplied by the hours it actually runs, then add a margin for conversion losses. Change the numbers below to match the labels on your own appliances.</p>
<form class="tool-form" id="tool" data-tool="power">
  <table class="tool-table">
    <thead><tr><th>Device</th><th>Watts</th><th>Hours in use</th><th>% of time running</th></tr></thead>
    <tbody>
      <tr><td>Refrigerator</td><td><input type="number" min="0" value="150" aria-label="Refrigerator watts"></td><td><input type="number" min="0" value="24" aria-label="Refrigerator hours"></td><td><input type="number" min="0" max="100" value="33" aria-label="Refrigerator percent running"></td></tr>
      <tr><td>Wi-Fi router</td><td><input type="number" min="0" value="12" aria-label="Router watts"></td><td><input type="number" min="0" value="24" aria-label="Router hours"></td><td><input type="number" min="0" max="100" value="100" aria-label="Router percent running"></td></tr>
      <tr><td>LED lights</td><td><input type="number" min="0" value="30" aria-label="Lights watts"></td><td><input type="number" min="0" value="6" aria-label="Lights hours"></td><td><input type="number" min="0" max="100" value="100" aria-label="Lights percent running"></td></tr>
      <tr><td>Phone and laptop charging</td><td><input type="number" min="0" value="65" aria-label="Charging watts"></td><td><input type="number" min="0" value="4" aria-label="Charging hours"></td><td><input type="number" min="0" max="100" value="100" aria-label="Charging percent running"></td></tr>
      <tr><td>Other device</td><td><input type="number" min="0" value="0" aria-label="Other watts"></td><td><input type="number" min="0" value="0" aria-label="Other hours"></td><td><input type="number" min="0" max="100" value="100" aria-label="Other percent running"></td></tr>
    </tbody>
  </table>
  <label>Usable share of rated capacity (%) <input type="number" id="efficiency" min="1" max="100" value="85"></label>
  <output class="tool-result" id="result" aria-live="polite"></output>
</form>
<h2>How the calculation works</h2>
<p>Energy needed = watts &times; hours &times; share of time running, added up for every device. Dividing by the usable share covers what is lost converting battery power to household AC. The 85% starting value is our assumption; use the figure in your power station's manual if it gives one.</p>
<p>A refrigerator is plugged in all day but its compressor cycles on and off. The U.S. Department of Energy suggests dividing the plugged-in time by three to estimate running time, which is why the default is 33%.</p>
<h2>Check the output rating too</h2>
<p>Capacity (watt-hours) tells you how long a unit lasts. Output (watts) tells you what it can run at once. The power station's continuous output must be higher than the combined watts shown above, and motors such as refrigerator compressors briefly draw more when they start, so compare the unit's surge rating with your appliance's label or manual.</p>
<h2>If you cannot power the fridge</h2>
<p>The CDC says a closed refrigerator keeps food safe for up to 4 hours, a full freezer for 48 hours, and a half-full freezer for 24 hours.</p>
"""

_AIR_BODY = """
<p>Match the air purifier's smoke CADR (clean air delivery rate) to your room. ENERGY STAR's rule of thumb is a CADR of at least two-thirds of the floor area in square feet, assuming an 8-foot ceiling.</p>
<form class="tool-form" id="tool" data-tool="air">
  <label>Room length (ft) <input type="number" id="length" min="1" value="15"></label>
  <label>Room width (ft) <input type="number" id="width" min="1" value="20"></label>
  <label>Ceiling height (ft) <input type="number" id="height" min="6" step="0.5" value="8"></label>
  <output class="tool-result" id="result" aria-live="polite"></output>
</form>
<h2>How the calculation works</h2>
<p>Minimum CADR = length &times; width &times; 2/3. For ceilings above 8 feet we scale the result by height &divide; 8, because the purifier has more air to clean. ENERGY STAR's own example: a smoke CADR of 200 suits a room of up to 300 square feet.</p>
<p>The air changes figure is CADR &times; 60 &divide; room volume. It shows how many times an hour the purifier could clean a volume of air equal to the room.</p>
<h2>When to go bigger</h2>
<ul>
  <li>You often have heavy wildfire smoke: ENERGY STAR advises a higher CADR.</li>
  <li>You want to run the unit on a quieter, lower speed. CADR is measured at the highest speed.</li>
  <li>The room opens onto a hallway or kitchen. Measure the whole connected space.</li>
</ul>
<p>The EPA notes that portable air cleaners are designed for a single room or area and cannot remove all pollutants, so keep dealing with the source of the pollution as well.</p>
"""

_SAVINGS_BODY = """
<p>Treasury bill interest is exempt from state and local income tax; savings account interest is not. That can make a T-bill with a lower headline yield pay more after tax. Enter today's rates from your bank and from TreasuryDirect to compare.</p>
<form class="tool-form" id="tool" data-tool="savings">
  <label>Amount ($) <input type="number" id="amount" min="0" value="10000"></label>
  <label>Savings account APY (%) <input type="number" id="apy" min="0" step="0.01" value="4"></label>
  <label>T-bill yield (%) <input type="number" id="tbill" min="0" step="0.01" value="4"></label>
  <label>Federal tax bracket (%) <input type="number" id="fed" min="0" max="60" step="0.1" value="22"></label>
  <label>State and local tax rate (%) <input type="number" id="state" min="0" max="20" step="0.1" value="5"></label>
  <output class="tool-result" id="result" aria-live="polite"></output>
</form>
<p><strong>The rates above are placeholders, not current offers.</strong> Replace them with the numbers you are quoted.</p>
<h2>How the calculation works</h2>
<p>After-tax savings interest = amount &times; APY &times; (1 &minus; federal rate &minus; state rate). After-tax T-bill interest = amount &times; yield &times; (1 &minus; federal rate). The break-even APY is the savings rate that would match the T-bill after tax. It is a one-year estimate that ignores deductions for state tax and assumes a T-bill is renewed at the same yield.</p>
<h2>What the numbers do not show</h2>
<ul>
  <li>A savings account rate can change at any time. A T-bill's return is fixed until it matures.</li>
  <li>Savings can usually be withdrawn when you need them. Selling a T-bill early means accepting the market price.</li>
  <li>The FDIC insures deposits up to $250,000 per depositor, per insured bank, per ownership category. T-bills are backed by the U.S. government instead.</li>
</ul>
<p>This is general information, not tax or investment advice.</p>
"""

TOOLS: list[dict[str, Any]] = [
    {
        "slug": "power-station-size-calculator",
        "title": "Power Station Size Calculator for Blackouts",
        "description": "Work out how many watt-hours you need to run a fridge, router and lights in an outage. Editable wattages and a clear formula.",
        "category": "home-energy-prep",
        "body": _POWER_BODY,
        "sources": [
            ("Energy.gov: Estimating Appliance Energy Use", "https://www.energy.gov/energysaver/articles/estimating-appliance-and-home-electronic-energy-use"),
            ("CDC: Protect Yourself During a Power Outage", "https://www.cdc.gov/natural-disasters/response/what-to-do-protect-yourself-during-a-power-outage.html"),
        ],
    },
    {
        "slug": "air-purifier-size-calculator",
        "title": "Air Purifier Size Calculator (CADR by Room)",
        "description": "Enter your room size to get the minimum smoke CADR using ENERGY STAR's two-thirds rule, adjusted for ceiling height.",
        "category": "health-wellness",
        "body": _AIR_BODY,
        "sources": [
            ("ENERGY STAR: How to Choose a Room Air Cleaner", "https://www.energystar.gov/products/ask-the-experts/how-choose-room-air-cleaner"),
            ("ENERGY STAR: Air Cleaners in High-Risk Wildfire Areas", "https://www.energystar.gov/products/ask-the-experts/air-cleaner-can-be-helpful-high-risk-wildfire-areas"),
            ("EPA: Air Cleaners and Air Filters in the Home", "https://www.epa.gov/indoor-air-quality-iaq/air-cleaners-and-air-filters-home"),
        ],
    },
    {
        "slug": "savings-vs-treasury-bill-calculator",
        "title": "Savings Account vs. T-Bill After-Tax Calculator",
        "description": "Compare a savings account APY with a Treasury bill yield after federal and state tax, and see the break-even rate.",
        "category": "money-economy",
        "body": _SAVINGS_BODY,
        "sources": [
            ("IRS Topic 403: Interest Received", "https://www.irs.gov/taxtopics/tc403"),
            ("FDIC: Understanding Deposit Insurance", "https://www.fdic.gov/resources/deposit-insurance/understanding-deposit-insurance"),
        ],
    },
]


def render_tool_card(tool: dict[str, Any]) -> str:
    """Render a tool as a card for the homepage, hub and article pages."""
    return f"""<article class="article-card">
  <div class="article-card-body">
    <div><span class="category-pill">Calculator</span></div>
    <h3 class="article-card-title"><a href="/tools/{tool['slug']}/">{html.escape(tool['title'])}</a></h3>
    <p class="article-card-summary">{html.escape(tool['description'])}</p>
  </div>
</article>"""


def render_tool_body(tool: dict[str, Any], related_html: str = "") -> str:
    """Render the main content of one calculator page."""
    sources = "\n    ".join(
        f'<li><a href="{html.escape(url, quote=True)}" rel="noopener" target="_blank">{html.escape(name)}</a></li>'
        for name, url in tool["sources"]
    )
    return f"""<div class="editorial-layout">
  <article>
    <div class="breadcrumb"><a href="/">Home</a> &rsaquo; <a href="/tools/">Tools</a></div>
    <header class="article-header"><h1>{html.escape(tool['title'])}</h1></header>
    <div class="article-body">{tool['body']}</div>
    <div data-promo-slot="true" data-promo-layout="inline"></div>
    <aside class="source-box"><h3>Sources</h3><ul>
    {sources}
    </ul></aside>
    {related_html}
  </article>
  <aside class="article-sidebar"><div data-promo-slot="true" data-promo-layout="sidebar"></div></aside>
</div>
<script src="/assets/js/tools.js" defer></script>"""


def render_tools_hub() -> str:
    """Render the /tools/ index content."""
    cards = "\n".join(render_tool_card(t) for t in TOOLS)
    return f"""<div class="breadcrumb"><a href="/">Home</a> &rsaquo; Tools</div>
<div class="section-header" style="margin-top: 8px;"><h1>Free Calculators</h1></div>
<p class="article-dek">Every calculator shows its formula and sources, and runs in your browser. Nothing you enter is sent to us.</p>
<div class="card-grid">
{cards}
</div>"""
