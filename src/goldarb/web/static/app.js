const charts = {};
const DIGITS = "۰۱۲۳۴۵۶۷۸۹";

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

function faDigits(value) {
  return String(value ?? "").replace(/\d/g, (digit) => DIGITS[digit]);
}

function isolate(text) {
  const body = String(text).replace(/^[\u200E\u202A]+/, "").replace(/\u202C$/, "");
  return `\u202A${body}\u202C`;
}

function reasonHtml(text) {
  return esc(reason(text)).replace(/\u202A([^\u202C]*)\u202C/g, '<bdi dir="ltr">$1</bdi>');
}

function num(value) {
  const text = String(value ?? "").trim().replace(/,/g, "");
  if (/^-?\d+(\.\d+)?$/.test(text)) {
    const places = text.includes(".") ? text.split(".")[1].length : 0;
    return isolate(Number(text).toLocaleString("fa-IR", {
      minimumFractionDigits: places,
      maximumFractionDigits: places,
    }));
  }
  return isolate(faDigits(text));
}

function fmt(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return isolate(Number(value).toLocaleString("fa-IR", { maximumFractionDigits: digits }));
}

function fmtAxis(value) {
  const rounded = Math.round(Number(value) * 1e6) / 1e6;
  if (!Number.isFinite(rounded)) return "—";
  const digits = Math.abs(rounded) >= 1000 || Number.isInteger(rounded) ? 0 : 6;
  return isolate(rounded.toLocaleString("fa-IR", {
    maximumFractionDigits: digits,
    minimumFractionDigits: 0,
  }));
}

function gregorianToJalali(gy, gm, gd) {
  const monthDays = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
  const gy2 = gm > 2 ? gy + 1 : gy;
  let days = 355666 + 365 * gy + Math.floor((gy2 + 3) / 4) - Math.floor((gy2 + 99) / 100) + Math.floor((gy2 + 399) / 400) + gd + monthDays[gm - 1];
  let jy = -1595 + 33 * Math.floor(days / 12053);
  days %= 12053;
  jy += 4 * Math.floor(days / 1461);
  days %= 1461;
  if (days > 365) {
    jy += Math.floor((days - 1) / 365);
    days = (days - 1) % 365;
  }
  const jm = days < 186 ? 1 + Math.floor(days / 31) : 7 + Math.floor((days - 186) / 30);
  const jd = 1 + (days < 186 ? days % 31 : (days - 186) % 30);
  return [jy, jm, jd];
}

function when(ts, withTime = true) {
  if (!ts) return "";
  const match = String(ts).match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!match) return faDigits(String(ts).slice(0, 16));
  const [, year, month, day, hour, minute] = match.map(Number);
  const [jy, jm, jd] = gregorianToJalali(year, month, day);
  const pad = (n) => String(n).padStart(2, "0");
  const date = faDigits(`${jy}/${pad(jm)}/${pad(jd)}`);
  return withTime ? `${date} ${faDigits(`${pad(hour)}:${pad(minute)}`)}` : date;
}

const ACTIONS = { BUY: "خرید", SELL: "فروش", HOLD: "نگهداری", WAIT: "انتظار" };
const SIDES = { buy: "خرید", sell: "فروش" };
const VENUES = { gold_18k: "طلای ۱۸ عیار", paxg: "پکس‌گلد", xaut: "تتر گلد", usdt: "تتر" };
const STATES = { ok: "سالم", error: "خطا", skipped: "متوقف", open: "قطع", closed: "بسته", half_open: "نیمه‌باز" };
const BUCKETS = {
  gold_18k: "طلای ۱۸ عیار ایران",
  intl: "طلای جهانی در نوبیتکس",
  usdt: "تتر",
  irt: "ریال",
  reserve: "ذخیره معامله‌نشده",
};
const PROVIDERS = {
  tabangohar: "تابان‌گهر",
  tgju: "تی‌جی‌جی‌یو",
  brsapi: "برس‌ای‌پی‌آی",
  navasan: "نوسان",
  nobitex: "نوبیتکس",
  swissquote: "سوئیس‌کوت",
  binance: "بایننس",
  yahoo: "یاهو",
  goldapi: "گلد ای‌پی‌آی",
  metalsdev: "متالز",
};
const BASIS = { futures: "مبنای آتی", paxg_proxy: "نماینده پکس‌گلد", derived_mesghal: "مشتق از مثقال" };

function venue(name) {
  return VENUES[name] || name;
}

function reason(text) {
  const rules = [
    [/^warming up \((\d+)\/(\d+)\)$/, (_, a, b) => `در حال گرم شدن (${num(a)} از ${num(b)})`],
    [/^This is not a risk-free gap\./, () => "این شکاف بدون ریسک نیست. کارمزد، دفتر سفارش، تسویه، عیار و مبنای آتی یا توکن می‌تواند آن را باز نگه دارد."],
    [/^international pure-gram price is a proxy/, () => "قیمت گرم خالص بین‌المللی نماینده است و دفتر نوبیتکس نیست."],
    [/^domestic 18k quote failed quality checks$/, () => "قیمت ۱۸ عیار از کنترل کیفیت رد شد."],
    [/^gram-drawdown kill switch is latched$/, () => "کلید قطع افت گرم طلا فعال شده است."],
    [/^kill switch wants cash, but the domestic session is closed$/, () => "کلید قطع نقد می‌خواهد، اما نشست داخلی بسته است."],
    [/^cooldown after the last fill$/, () => "فاصله اجباری پس از آخرین معامله."],
    [/^no venue passed the session and quality gates$/, () => "هیچ بازاری از دروازه نشست و کیفیت رد نشد."],
    [/^volatility scaling cut size below the floor$/, () => "مقیاس نوسان، اندازه را از کف پایین‌تر برد."],
    [/^cross-spread z=([-0-9.]+): domestic gold is rich versus international$/, (_, z) => `شکاف نسبی ${num(z)}: طلای داخلی نسبت به جهانی گران است.`],
    [/^cross-spread z=([-0-9.]+): domestic gold is cheap versus international$/, (_, z) => `شکاف نسبی ${num(z)}: طلای داخلی نسبت به جهانی ارزان است.`],
    [/^domestic looks cheap, but the Tehran session is closed or the quote is bad$/, () => "طلای داخلی ارزان به نظر می‌رسد، اما نشست تهران بسته است یا قیمت نامعتبر است."],
    [/^already in (.+)$/, (_, name) => `از قبل در ${venue(name)} هستیم.`],
    [/^switch needs to exit (.+), and that session is closed$/, (_, names) => `جابه‌جایی باید از ${names.split(", ").map(venue).join("، ")} خارج شود و آن نشست بسته است.`],
    [/^OU half-life is ([-0-9.]+) bars$/, (_, n) => `نیمه‌عمر بازگشت ${num(n)} کندل است.`],
    [/^expected edge ([-0-9.]+) bps after costs, versus a ([-0-9.]+) bp margin$/, (_, edge, margin) => `لبه مورد انتظار ${num(edge)} واحد در ده هزار پس از هزینه، در برابر حاشیه ${num(margin)}.`],
    [/^domestic looks sticky versus international gold \(beta ([-0-9.]+)\)$/, (_, beta) => `طلای داخلی نسبت به جهانی چسبنده است (بتا ${num(beta)}).`],
    [/^mean reversion does not clear costs \(edge ([-0-9.]+) bps\)$/, (_, edge) => `بازگشت به میانگین هزینه را پوشش نمی‌دهد (لبه ${num(edge)}).`],
    [/^no switch clears the cost margin; keep the current metal$/, () => "هیچ جابه‌جایی حاشیه هزینه را رد نمی‌کند؛ فلز فعلی می‌ماند."],
    [/^cash stays put: waiting is worth about ([-0-9.]+) bps, above ([-0-9.]+) bps of Toman inflation over the horizon$/, (_, wait, drift) => `نقد می‌ماند: انتظار حدود ${num(wait)} واحد می‌ارزد و از ${num(drift)} واحد تورم تومان در افق بیشتر است.`],
    [/^deploy into (.+), the cheapest pure gram after the fee$/, (_, name) => `ورود به ${venue(name)}، ارزان‌ترین گرم خالص پس از کارمزد.`],
    [/^cash does not beat inflation here \(([-0-9.]+) bps versus ([-0-9.]+) bps\)$/, (_, wait, drift) => `نقد اینجا تورم را شکست نمی‌دهد (${num(wait)} در برابر ${num(drift)}).`],
    [/^smaller discrepancy is visible \(z=([-0-9.]+)\) but it stays inside the entry band$/, (_, z) => `اختلاف کوچک‌تر دیده می‌شود (${num(z)}) اما هنوز داخل باند ورود است و معامله نمی‌شود.`],
    [/^BRSAPI_KEY is not set$/, () => "کلید منبع دوم تنظیم نشده است."],
    [/^NAVASAN_KEY is not set$/, () => "کلید نوسان تنظیم نشده است."],
    [/^GOLDAPI_KEY is not set$/, () => "کلید قیمت جهانی تنظیم نشده است."],
    [/^METALS_DEV_KEY is not set$/, () => "کلید فلزات تنظیم نشده است."],
    [/^(\d+) quotes$/, (_, n) => `${num(n)} قیمت`],
    [/^warming up; unspent cash stays in reserve until the spread is estimated$/, () => "در حال گرم شدن است. نقد خرج‌نشده تا برآورد شکاف در ذخیره می‌ماند."],
    [/^domestic gold is the cheaper pure gram after fees, so buy the 18k gram\. This is not a risk-free gap\.$/, () => "طلای داخلی پس از کارمزد ارزان‌تر است، پس ۱۸ عیار بخرید. این شکاف بدون ریسک نیست."],
    [/^domestic gold is rich versus the token after costs, so sell the 18k gram\. This is not a risk-free gap\.$/, () => "طلای داخلی پس از هزینه نسبت به توکن گران است، پس ۱۸ عیار بفروشید. این شکاف بدون ریسک نیست."],
    [/^the token is the cheaper pure gram after fees, so buy Nobitex gold\. This is not a risk-free gap\.$/, () => "توکن پس از کارمزد ارزان‌تر است، پس طلای نوبیتکس بخرید. این شکاف بدون ریسک نیست."],
    [/^the token is rich versus Tehran after costs, so sell it\. This is not a risk-free gap\.$/, () => "توکن پس از هزینه نسبت به تهران گران است، پس بفروشید. این شکاف بدون ریسک نیست."],
    [/^USDT is cheaper than the free dollar by more than the Nobitex round trip, so park idle rial in USDT$/, () => "تتر از دلار آزاد بیش از هزینه رفت‌وبرگشت نوبیتکس ارزان‌تر است، پس ریال بیکار را در تتر بگذارید."],
    [/^USDT is not cheap versus the free dollar after costs, so idle cash stays in rial$/, () => "تتر پس از هزینه از دلار آزاد ارزان نیست، پس نقد بیکار به ریال می‌ماند."],
    [/^rial cash is spent on the cheaper metal or on USDT when that clears the cost gate$/, () => "ریال خرج فلز ارزان‌تر یا تتر می‌شود، فقط وقتی هزینه را رد کند."],
    [/^volatility or quote quality cuts the amount that can be spent, so this share stays unspent$/, () => "نوسان یا کیفیت قیمت اندازه قابل خرج را کم می‌کند، پس این سهم خرج نمی‌شود."],
    [/^the switch does not clear fees and the spread, so keep the metal already held$/, () => "جابه‌جایی کارمزد و اسپرد را رد نمی‌کند، پس فلز فعلی می‌ماند."],
    [/^no capital is assigned here on this tick$/, () => "در این نوبت سرمایه‌ای اینجا نمی‌نشیند."],
    [/^gram-drawdown kill switch wants cash$/, () => "کلید قطع افت گرم، نقد می‌خواهد."],
    [/^keep the current mix$/, () => "ترکیب فعلی می‌ماند."],
    [/^volatility is not estimated yet; the gram drawdown gate is ([0-9.]+)%$/, (_, n) => `نوسان هنوز برآورد نشده است. دروازه افت گرم ${num(n)} درصد است.`],
    [/^spread volatility ([0-9.]+) versus a ([0-9.]+) target; gram drawdown gate ([0-9.]+)%$/, (_, vol, target, gate) => `نوسان شکاف ${num(vol)} در برابر هدف ${num(target)} است. دروازه افت گرم ${num(gate)} درصد است.`],
    [/^change when z crosses back inside ±([0-9.]+), or the edge falls under the ([0-9.]+) bp margin$/, (_, z, margin) => `وقتی امتیاز شکاف به داخل ±${num(z)} برگردد، یا لبه از حاشیه ${num(margin)} واحد کمتر شود، توصیه عوض می‌شود.`],
  ];
  for (const [pattern, render] of rules) {
    const found = String(text).match(pattern);
    if (found) return render(...found);
  }
  return text;
}

const ltrNumbers = {
  id: "ltrNumbers",
  beforeDraw(chart) {
    chart.ctx.direction = "ltr";
  },
};

function chart(id, config) {
  const ctx = document.getElementById(id);
  config.options = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    ...(config.options || {}),
  };
  config.plugins = [ltrNumbers];
  if (charts[id]) {
    charts[id].data = config.data;
    charts[id].update();
    return;
  }
  charts[id] = new Chart(ctx, config);
}

function axis(kind) {
  return {
    ticks: {
      color: "#a39880",
      maxTicksLimit: kind === "x" ? 4 : 6,
      maxRotation: 0,
      autoSkip: true,
      autoSkipPadding: kind === "x" ? 18 : 4,
      font: { family: "Vazirmatn" },
      callback(value) {
        if ((this.type === "linear" || this.type === "logarithmic") && typeof value === "number") {
          return fmtAxis(value);
        }
        const label = this.getLabelForValue ? this.getLabelForValue(value) : value;
        const text = String(label);
        if (/^-?\d/.test(text)) return num(text);
        return text;
      },
    },
    grid: { color: "#2c281f" },
  };
}

function line(label, data, color, extra = {}) {
  return { label, data, borderColor: color, pointRadius: 0, tension: 0.15, borderWidth: 1.6, ...extra };
}

function tile(label, value) {
  return `<div class="kpi"><span>${esc(label)}</span><strong dir="ltr">${esc(value)}</strong></div>`;
}

function legend() {
  return { rtl: true, labels: { color: "#f3efe4", font: { family: "Vazirmatn" } } };
}

function tip() {
  return {
    backgroundColor: "#1c1a16",
    borderColor: "#3a3428",
    borderWidth: 1,
    titleColor: "#e6c36a",
    bodyColor: "#f3efe4",
    titleFont: { family: "Vazirmatn" },
    bodyFont: { family: "Vazirmatn" },
    callbacks: {
      label(item) {
        const value = item.parsed ? item.parsed.y : null;
        if (value === null || value === undefined || Number.isNaN(value)) return item.dataset.label || "";
        return `${item.dataset.label}: ${fmtAxis(value)}`;
      },
    },
  };
}

function chip(text, cls) {
  return `<span class="${cls || ""}">${esc(text)}</span>`;
}

function bookPlace(row) {
  const parts = [];
  if ((row.grams_18k || 0) > 1e-8) parts.push(VENUES.gold_18k);
  if ((row.paxg_oz || 0) > 1e-10) parts.push(VENUES.paxg);
  if ((row.xaut_oz || 0) > 1e-10) parts.push(VENUES.xaut);
  if ((row.cash || 0) > 1 || !parts.length) parts.push("نقد");
  return parts.join(" و ");
}

function coreQuality(flags) {
  if (!flags) return "نامشخص";
  if (flags.gold_18k === "bad" || flags.xau_usd === "bad") return "نامعتبر";
  const fx = [flags.usd_free, flags.usdt].filter((flag) => flag);
  const intl = [flags.paxg_toman, flags.xaut_toman].filter((flag) => flag);
  if ((fx.length && fx.every((flag) => flag === "bad")) || (intl.length && intl.every((flag) => flag === "bad"))) return "نامعتبر";
  const watched = [flags.gold_18k, flags.xau_usd, fx.find((flag) => flag && flag !== "bad"), intl.find((flag) => flag && flag !== "bad")];
  if (watched.some((flag) => flag === "degraded")) return "یک منبع";
  if (watched.some(Boolean)) return "سالم";
  return "نامشخص";
}

function statusHtml(row) {
  if (!row || !row.ts) return chip("هنوز قیمتی نرسیده است");
  const quality = coreQuality(row.quality);
  const chips = [
    chip(row.in_tehran_hours ? "نشست تهران باز است" : "نشست تهران بسته است", row.in_tehran_hours ? "ok" : ""),
    chip(`نگهداری در ${bookPlace(row)}`),
    chip(`کیفیت قیمت ${quality}`, quality === "نامعتبر" ? "bad" : quality === "سالم" ? "ok" : ""),
  ];
  if (row.half_life != null) chips.push(chip(`نیمه‌عمر ${fmt(row.half_life, 1)} کندل`));
  if (row.killed) chips.push(chip("کلید قطع گرم فعال است", "bad"));
  if (BASIS[row.basis]) chips.push(chip(BASIS[row.basis]));
  return chips.join("");
}

function px(value) {
  if (value == null || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return fmt(n, Math.abs(n) >= 100 ? 0 : 2);
}

function renderAllocation(rows) {
  const host = document.getElementById("alloc");
  if (!host) return;
  if (!rows.length) {
    host.innerHTML = "<h2>تخصیص سرمایه</h2><p class=\"empty\">هنوز سرمایه‌ای برای تقسیم نیست.</p>";
    return;
  }
  const bar = rows.map((row) => `<i class="bar-${esc(row.bucket)}" style="width:${Math.max(0, Number(row.weight) || 0) * 100}%"></i>`).join("");
  const table = rows.map((row) => `<tr>
      <td>${esc(BUCKETS[row.bucket] || row.bucket)}</td>
      <td class="${esc(row.action)}">${esc(ACTIONS[String(row.action || "").toUpperCase()] || SIDES[row.action] || row.action)}</td>
      <td dir="ltr">${fmt((Number(row.weight) || 0) * 100, 1)}٪</td>
      <td dir="ltr">${fmt(row.amount_toman, 0)}</td>
      <td dir="ltr">${px(row.entry)}</td>
      <td dir="ltr">${px(row.exit)}</td>
      <td dir="ltr">${fmt(row.edge_bps, 1)}</td>
      <td>${reasonHtml(row.risk || "")}</td>
      <td>${reasonHtml(row.trigger || "")}</td>
      <td>${reasonHtml(row.reason || "")}</td>
    </tr>`).join("");
  host.innerHTML = `<h2>تخصیص سرمایه</h2><div class="alloc-bar">${bar}</div><div class="table-scroll"><table>
    <tr><th>دارایی</th><th>تصمیم</th><th>سهم</th><th>مبلغ، تومان</th><th>ورود</th><th>خروج</th><th>لبه</th><th>ریسک</th><th>شرط تغییر</th><th>دلیل</th></tr>
    ${table}</table></div>`;
}

function render(body) {
  const k = body.kpis || {};
  const banner = document.getElementById("banner");
  if (body.origin === "synthetic") {
    banner.textContent = "داده ساختگی. این مسیر برای بازدید دفتر ساخته شده و قیمت زنده نیست.";
    banner.classList.remove("hidden");
  } else if (body.origin === "history") {
    banner.textContent = "بازپخش تاریخچه واقعی. پر شدن سفارش روی کندل بعد کاغذی است و دفتر زنده نیست.";
    banner.classList.remove("hidden");
  } else if (body.origin === "live") {
    banner.textContent = "دفتر کاغذی زنده. سفارش تا نوبت بعد پر نمی‌شود و اختلاف قیمت بدون ریسک نیست.";
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
  document.getElementById("clock").textContent = k.ts ? when(k.ts) : "هنوز قیمتی نرسیده است";
  document.getElementById("status").innerHTML = statusHtml(k);
  document.getElementById("quotes").innerHTML = [
    tile("طلای ۱۸ عیار، تومان هر گرم", fmt(k.gold_18k, 0)),
    tile("تتر، تومان", fmt(k.usdt, 0)),
    tile("طلای جهانی، دلار هر اونس", fmt(k.xau_usd, 2)),
    tile("پکس‌گلد نوبیتکس، تتر", fmt(k.paxg_usdt, 2)),
    tile("پکس‌گلد نوبیتکس، تومان", fmt(k.paxg_toman, 0)),
    tile("ارزش منصفانه ۱۸ عیار", fmt(k.fair_free, 0)),
  ].join("");
  document.getElementById("kpis").innerHTML = [
    tile("گرم خالص", fmt(k.pure_grams, 4)),
    tile("نقد، تومان", fmt(k.cash, 0)),
    tile("گرم ۱۸ عیار", fmt(k.gold_18k, 0)),
    tile("ارزش منصفانه با دلار آزاد", fmt(k.fair_free, 0)),
    tile("حباب نسبت به دلار آزاد", k.bubble_free_pct == null ? "—" : fmt(k.bubble_free_pct, 2) + "٪"),
    tile("امتیاز شکاف", fmt(k.z, 2)),
    tile("امتیاز فرصت", fmt(body.score, 1)),
    tile("سیگنال", ACTIONS[k.signal_action] || "—"),
    tile("لبه، ده هزارم", fmt(k.edge_bps, 1)),
  ].join("");
  renderAllocation(k.allocation || []);

  const s = body.series || { ts: [] };
  const first = Date.parse((s.ts || [])[0] || "");
  const last = Date.parse((s.ts || []).at?.(-1) || (s.ts || [])[(s.ts || []).length - 1] || "");
  const withTime = Number.isFinite(first) && Number.isFinite(last) && last - first < 36 * 3600 * 1000;
  const labels = (s.ts || []).map((ts) => when(ts, withTime));
  const scales = { x: axis("x"), y: axis("y") };
  chart("fair", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("۱۸ عیار", s.gold, "#e6c36a"),
        line("منصفانه با دلار آزاد", s.fair_free, "#8fceab"),
        line("منصفانه با تتر", s.fair_usdt, "#8eb4e8"),
      ],
    },
    options: { plugins: { legend: legend(), tooltip: tip() }, interaction: { mode: "index", intersect: false }, scales },
  });
  chart("spread", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("شکاف", s.x, "#e6c36a"),
        line("میانگین", s.x_mean, "#a39880", { borderDash: [4, 4] }),
        line("باند بالا", s.x_upper, "#5c5344"),
        line("باند پایین", s.x_lower, "#5c5344"),
      ],
    },
    options: { plugins: { legend: legend(), tooltip: tip() }, interaction: { mode: "index", intersect: false }, scales },
  });
  const marker = (s.actions || []).map((action, i) => (action === "BUY" || action === "SELL" ? s.pure_grams[i] : null));
  chart("grams", {
    type: "line",
    data: {
      labels,
      datasets: [
        line("گرم خالص", s.pure_grams, "#e6c36a"),
        { label: "معامله", data: marker, borderColor: "#f3efe4", pointRadius: 4, showLine: false },
      ],
    },
    options: { plugins: { legend: legend(), tooltip: tip() }, interaction: { mode: "index", intersect: false }, scales },
  });

  const signals = body.signals || [];
  document.getElementById("signals").innerHTML = signals.length
    ? `<table><tr><th>زمان</th><th>تصمیم</th><th>لبه</th><th>دلیل</th></tr>${signals
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc((row.action || "").toLowerCase())}">${esc(ACTIONS[row.action] || row.action)}</td><td dir="ltr">${fmt(row.expected_edge_bps, 1)}</td><td>${(row.reasons || []).slice(0, 2).map(reasonHtml).join(" ")}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">هنوز سیگنالی ثبت نشده است.</p>';
  const trades = body.trades || [];
  document.getElementById("trades").innerHTML = trades.length
    ? `<table><tr><th>زمان</th><th>سمت</th><th>مقدار</th><th>قیمت</th></tr>${trades
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc(row.side)}">${esc(SIDES[row.side] || row.side)} ${esc(venue(row.instrument))}</td><td dir="ltr">${fmt(row.qty, 4)}</td><td dir="ltr">${fmt(row.price, 0)}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">هنوز معامله‌ای پر نشده است. سیگنال تا نوبت بعد منتظر می‌ماند.</p>';
  const providers = body.providers || [];
  document.getElementById("providers").innerHTML = providers.length
    ? `<table><tr><th>نام</th><th>وضعیت</th></tr>${providers
        .map((row) => {
          const lag = row.latency_ms == null ? "" : ` · ${fmt(row.latency_ms, 0)} میلی‌ثانیه`;
          return `<tr><td>${esc(PROVIDERS[row.name] || row.name)}</td><td class="${esc(row.state)}">${esc(STATES[row.state] || row.state)}${lag}<br><span class="empty">${reasonHtml(row.detail || "")}</span></td></tr>`;
        })
        .join("")}</table>`
    : '<p class="empty">هنوز هیچ منبعی گزارش نداده است.</p>';
}

let seen = "";

async function refresh() {
  const banner = document.getElementById("banner");
  try {
    const response = await fetch("/api/dashboard");
    if (response.status === 429) {
      banner.textContent = "درخواست بیش از حد است. کمی بعد دوباره تلاش کنید.";
      banner.classList.remove("hidden");
      return;
    }
    if (!response.ok) throw new Error(String(response.status));
    const body = await response.json();
    const key = JSON.stringify(body);
    if (key === seen) return;
    seen = key;
    render(body);
  } catch (err) {
    banner.textContent = "ارتباط با دفتر قطع شد. دوباره تلاش می‌شود.";
    banner.classList.remove("hidden");
  }
}

refresh();
setInterval(refresh, 5000);
