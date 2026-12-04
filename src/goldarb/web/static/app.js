const charts = {};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function fmt(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });
}

function when(ts) {
  return ts ? String(ts).slice(5, 16).replace("T", " ") : "";
}

function chart(id, config) {
  const ctx = document.getElementById(id);
  config.options = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    ...(config.options || {}),
  };
  if (charts[id]) {
    charts[id].data = config.data;
    charts[id].update();
    return;
  }
  charts[id] = new Chart(ctx, config);
}

function axis() {
  return {
    ticks: { color: "#a39880", maxTicksLimit: 6 },
    grid: { color: "#2c281f" },
  };
}

function line(label, data, color, extra = {}) {
  return { label, data, borderColor: color, pointRadius: 0, tension: 0.15, borderWidth: 1.6, ...extra };
}

function tile(label, value) {
  return `<div class="kpi"><span>${label}</span><strong>${value}</strong></div>`;
}

function render(body) {
  const k = body.kpis || {};
  const banner = document.getElementById("banner");
  if (body.origin === "synthetic") {
    banner.textContent = "SYNTHETIC SESSION. These paths were generated so the book can be inspected. They are not live quotes.";
    banner.classList.remove("hidden");
  } else if (body.origin === "history") {
    banner.textContent = "Historical replay. Fills were simulated on the next daily bar. This is not a live book.";
    banner.classList.remove("hidden");
  } else if (body.origin === "live") {
    banner.textContent = "Live paper book. Orders wait for the next refresh before they fill.";
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
  document.getElementById("clock").textContent = k.ts ? k.ts.replace("T", " ").slice(0, 19) + " UTC" : "no ticks yet";
  document.getElementById("kpis").innerHTML = [
    tile("Pure grams", fmt(k.pure_grams, 4)),
    tile("Cash, Toman", fmt(k.cash, 0)),
    tile("18k gram", fmt(k.gold_18k, 0)),
    tile("Fair, free USD", fmt(k.fair_free, 0)),
    tile("Bubble vs free USD", k.bubble_free_pct == null ? "—" : fmt(k.bubble_free_pct, 2) + "%"),
    tile("Cross-spread z", fmt(k.z, 2)),
    tile("Signal", k.signal_action || "—"),
    tile("Edge, bps", fmt(k.edge_bps, 1)),
  ].join("");

  const s = body.series || { ts: [] };
  const labels = (s.ts || []).map((ts) => when(ts));
  chart("fair", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("18k", s.gold, "#e6c36a"),
        line("fair free USD", s.fair_free, "#8fceab"),
        line("fair USDT", s.fair_usdt, "#8eb4e8"),
      ],
    },
    options: { plugins: { legend: { labels: { color: "#f3efe4" } } }, scales: { x: axis(), y: axis() } },
  });
  chart("spread", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("x", s.x, "#e6c36a"),
        line("mean", s.x_mean, "#a39880", { borderDash: [4, 4] }),
        line("band", s.x_upper, "#5c5344"),
        line("band", s.x_lower, "#5c5344"),
      ],
    },
    options: { plugins: { legend: { labels: { color: "#f3efe4" } } }, scales: { x: axis(), y: axis() } },
  });
  const marker = (s.actions || []).map((action, i) => (action === "BUY" || action === "SELL" ? s.pure_grams[i] : null));
  chart("grams", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("pure grams", s.pure_grams, "#e6c36a"),
        { label: "trade", data: marker, borderColor: "#f3efe4", pointRadius: 4, showLine: false },
      ],
    },
    options: { plugins: { legend: { labels: { color: "#f3efe4" } } }, scales: { x: axis(), y: axis() } },
  });

  const signals = body.signals || [];
  document.getElementById("signals").innerHTML = signals.length
    ? `<table><tr><th>When</th><th>Action</th><th>Edge</th><th>Why</th></tr>${signals
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc((row.action || "").toLowerCase())}">${esc(row.action)}</td><td>${fmt(row.expected_edge_bps, 1)}</td><td>${esc((row.reasons || []).slice(0, 2).join(" "))}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">No signals yet.</p>';
  const trades = body.trades || [];
  document.getElementById("trades").innerHTML = trades.length
    ? `<table><tr><th>When</th><th>Side</th><th>Qty</th><th>Price</th></tr>${trades
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc(row.side)}">${esc(row.side)} ${esc(row.instrument)}</td><td>${fmt(row.qty, 4)}</td><td>${fmt(row.price, 0)}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">No fills yet. A signal waits for the next tick.</p>';
  const providers = body.providers || [];
  document.getElementById("providers").innerHTML = providers.length
    ? `<table><tr><th>Name</th><th>State</th></tr>${providers
        .map((row) => `<tr><td>${esc(row.name)}</td><td class="${esc(row.state)}">${esc(row.state)}<br><span class="empty">${esc(row.detail || "")}</span></td></tr>`)
        .join("")}</table>`
    : '<p class="empty">No provider has reported.</p>';
}

async function refresh() {
  const response = await fetch("/api/dashboard");
  render(await response.json());
}

refresh();
setInterval(refresh, 5000);
