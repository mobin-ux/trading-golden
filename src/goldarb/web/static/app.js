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

function tehranParts(date) {
  const fmt = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  const parts = {};
  for (const part of fmt.formatToParts(date)) parts[part.type] = part.value;
  if (parts.hour === "24") parts.hour = "00";
  return parts;
}

function when(ts, withTime = true) {
  if (!ts) return "";
  let text = String(ts).trim();
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(text) && !/[zZ]$/.test(text) && !/[+-]\d{2}:\d{2}$/.test(text)) {
    text += "Z";
  }
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return faDigits(String(ts).slice(0, 16));
  const parts = tehranParts(date);
  const [jy, jm, jd] = gregorianToJalali(Number(parts.year), Number(parts.month), Number(parts.day));
  const pad = (n) => String(n).padStart(2, "0");
  const label = faDigits(`${jy}/${pad(jm)}/${pad(jd)}`);
  return withTime ? `${label} ${faDigits(`${parts.hour}:${parts.minute}`)}` : label;
}

const ACTIONS = { BUY: "خرید", SELL: "فروش", HOLD: "نگهداری", WAIT: "انتظار" };
const SIDES = { buy: "خرید", sell: "فروش" };
const VENUES = { gold_18k: "طلای ۱۸ عیار", paxg: "پکس‌گلد", xaut: "تترگلد", usdt: "تتر", cash: "نقد" };
const STATES = { ok: "فعال", error: "خطا", skipped: "غیرفعال", open: "قطع موقت", closed: "بسته", half_open: "در حال آزمایش" };
const FRESH = { fresh: "تازه", delayed: "با تأخیر", stale: "کهنه", missing: "ناموجود" };
const BUCKETS = {
  gold_18k: "طلای ۱۸ عیار ایران",
  intl: "طلای توکن‌شده نوبیتکس",
  usdt: "تتر",
  irt: "ریال",
  reserve: "ذخیره نقد",
};
const PROVIDERS = {
  tabangohar: "تابان‌گهر",
  tgju: "طلا و ارز",
  brsapi: "منبع بازار",
  navasan: "نوسان",
  nobitex: "نوبیتکس",
  swissquote: "سوئیس‌کوت",
  goldspot: "انس نقدی",
  binance: "بایننس",
  yahoo: "یاهو",
  goldapi: "گلد‌ای‌پی‌آی",
  metalsdev: "متالز",
};
const BASIS = { futures: "آتی، نه نقدی", paxg_proxy: "توکن، نه انس نقدی", derived_mesghal: "محاسبه‌شده از مثقال" };

function venue(name) {
  return VENUES[name] || name;
}

function reason(text) {
  const rules = [
    [/^warming up \((\d+)\/(\d+)\)$/, (_, a, b) => `در حال جمع‌آوری داده (${num(a)} از ${num(b)})`],
    [/^This is not a risk-free gap\./, () => "این اختلاف سود قطعی نیست. کارمزد، عمق بازار، زمان تسویه، عیار و تفاوت نقدی با آتی یا توکن می‌تواند فاصله را باز نگه دارد."],
    [/^international pure-gram price is a proxy/, () => "قیمت گرم خالص جهانی از دفتر نوبیتکس نیامده و فقط برآورد است."],
    [/^domestic 18k quote failed quality checks$/, () => "قیمت طلای ۱۸ عیار از کنترل کیفیت رد شد."],
    [/^gram-drawdown kill switch is latched$/, () => "به‌خاطر افت موجودی طلا، خرید جدید متوقف شده است."],
    [/^kill switch wants cash, but the domestic session is closed$/, () => "باید به نقد برگردیم، اما بازار طلای تهران بسته است."],
    [/^cooldown after the last fill$/, () => "بعد از آخرین معامله، فاصله اجباری هنوز تمام نشده است."],
    [/^no venue passed the session and quality gates$/, () => "هیچ بازاری هم باز است و هم قیمت قابل قبول دارد."],
    [/^volatility scaling cut size below the floor$/, () => "به‌خاطر نوسان، اندازه معامله از حداقل مجاز کمتر شد."],
    [/^cross-spread z=([-0-9.]+): domestic gold is rich versus international$/, (_, z) => `فاصله ${num(z)}: طلای داخل از طلای جهانی گران‌تر است.`],
    [/^cross-spread z=([-0-9.]+): domestic gold is cheap versus international$/, (_, z) => `فاصله ${num(z)}: طلای داخل از طلای جهانی ارزان‌تر است.`],
    [/^domestic looks cheap, but the Tehran session is closed or the quote is bad$/, () => "طلای داخل ارزان به نظر می‌رسد، اما بازار تهران بسته است یا قیمت قابل اعتماد نیست."],
    [/^already in (.+), the cheaper pure gram$/, (_, name) => `الان در ${venue(name)} هستیم؛ این بازار گرم خالص ارزان‌تری می‌دهد.`],
    [/^already in (gold_18k|paxg|xaut|usdt|cash)$/, (_, name) => `الان در ${venue(name)} هستیم.`],
    [/^switch needs to exit (.+), and that session is closed$/, (_, names) => `برای جابه‌جایی باید از ${names.split(", ").map(venue).join("، ")} خارج شویم و آن بازار بسته است.`],
    [/^OU half-life is ([-0-9.]+) bars$/, (_, n) => `زمان تقریبی بازگشت به میانگین ${num(n)} نوبت است.`],
    [/^expected edge ([-0-9.]+) bps after costs, versus a ([-0-9.]+) bp margin$/, (_, edge, margin) => `صرف مورد انتظار بعد از هزینه ${num(edge)} در ده‌هزار است و حداقل لازم ${num(margin)} است.`],
    [/^domestic looks sticky versus international gold \(beta ([-0-9.]+)\)$/, (_, beta) => `طلای داخل نسبت به طلای جهانی کند حرکت می‌کند (ضریب ${num(beta)}).`],
    [/^mean reversion does not clear costs \(edge ([-0-9.]+) bps\)$/, (_, edge) => `برگشت به میانگین هزینه معامله را پوشش نمی‌دهد (صرف ${num(edge)}).`],
    [/^no switch clears the cost margin; keep the current metal$/, () => "جابه‌جایی بین بازارها به‌صرفه نیست؛ همان طلا می‌ماند."],
    [/^cash stays put: waiting is worth about ([-0-9.]+) bps, above ([-0-9.]+) bps of Toman inflation over the horizon$/, (_, wait, drift) => `نقد می‌ماند. نگه داشتن پول حدود ${num(wait)} در ده‌هزار می‌ارزد و از اثر تورم تومان در این بازه (${num(drift)}) بیشتر است.`],
    [/^deploy into (.+), the cheapest pure gram after the fee$/, (_, name) => `ورود به ${venue(name)}؛ ارزان‌ترین گرم خالص بعد از کارمزد.`],
    [/^cash does not beat inflation here \(([-0-9.]+) bps versus ([-0-9.]+) bps\)$/, (_, wait, drift) => `نگه داشتن نقد اینجا تورم را جبران نمی‌کند (${num(wait)} در برابر ${num(drift)}).`],
    [/^smaller discrepancy is visible \(z=([-0-9.]+)\) but it stays inside the entry band$/, (_, z) => `اختلاف کوچک دیده می‌شود (${num(z)}) اما هنوز به حد ورود نرسیده و معامله نمی‌شود.`],
    [/^Tehran gold is ([-0-9.]+) percent rich versus token gold$/, (_, n) => `طلای تهران ${num(n)} درصد از طلای توکن گران‌تر است.`],
    [/^Tehran gold is ([-0-9.]+) percent cheap versus token gold$/, (_, n) => `طلای تهران ${num(n)} درصد از طلای توکن ارزان‌تر است.`],
    [/^Tehran gold is ([-0-9.]+) percent rich versus spot gold$/, (_, n) => `طلای تهران ${num(n)} درصد از انس نقدی گران‌تر است.`],
    [/^Tehran gold is ([-0-9.]+) percent cheap versus spot gold$/, (_, n) => `طلای تهران ${num(n)} درصد از انس نقدی ارزان‌تر است.`],
    [/^token gold is ([-0-9.]+) percent rich versus spot gold$/, (_, n) => `طلای توکن ${num(n)} درصد از انس نقدی گران‌تر است.`],
    [/^token gold is ([-0-9.]+) percent cheap versus spot gold$/, (_, n) => `طلای توکن ${num(n)} درصد از انس نقدی ارزان‌تر است.`],
    [/^Tehran is rich versus spot, but the token is richer still$/, () => "تهران نسبت به انس گران است، اما توکن از آن هم گران‌تر است. فروش به توکن وزن طلا را کم می‌کند."],
    [/^level z=([-0-9.]+)$/, (_, z) => `نمره فاصله در پنجره بلند ${num(z)} است.`],
    [/^cross-spread z=([-0-9.]+)$/, (_, z) => `نمره فاصله کوتاه‌مدت ${num(z)} است و خودش دلیل جابه‌جایی نیست.`],
    [/^(.+) is the cheaper pure gram, but that session is closed; cash waits instead of buying the richer open venue$/, (_, name) => `${venue(name)} گرم خالص ارزان‌تری دارد، اما آن بازار بسته است. نقد می‌ماند و بازار گران‌ترِ باز خریده نمی‌شود.`],
    [/^Tehran gold is cheaper, but that session is closed; keep (.+) until the switch can fill$/, (_, names) => `طلای تهران ارزان‌تر است، اما آن بازار بسته است. ${names.split(", ").map(venue).join("، ")} تا زمان جابه‌جایی می‌ماند.`],
    [/^move (.+) into (.+): the round trip adds ([-0-9.]+) percent of gold weight after costs$/, (_, source, target, gain) => `از ${venue(source)} به ${venue(target)} بروید. این رفت‌وبرگشت بعد از هزینه حدود ${num(gain)} درصد به وزن طلا اضافه می‌کند.`],
    [/^the other market does not add gold weight after costs$/, () => "بازار دیگر، بعد از کارمزد و اختلاف خریدوفروش، وزن طلا را زیاد نمی‌کند."],
    [/^deploy into (.+), the cheaper pure gram; cash does not add gold weight$/, (_, name) => `ورود به ${venue(name)}؛ این بازار گرم خالص ارزان‌تری می‌دهد و نگه داشتن تومان وزن طلا را زیاد نمی‌کند.`],
    [/^change when a round trip adds more than ([-0-9.]+) bp of gold weight after costs$/, (_, margin) => `اگر رفت‌وبرگشت بعد از هزینه بیش از ${num(margin)} در ده‌هزار به وزن طلا اضافه کند، سرمایه جابه‌جا می‌شود.`],
    [/^switch needs more than ([-0-9.]+) bp of gold weight after costs$/, (_, margin) => `جابه‌جایی تازه وقتی انجام می‌شود که بعد از هزینه بیش از ${num(margin)} در ده‌هزار به وزن طلا اضافه شود.`],
    [/^switch edge ([-0-9.]+) percent stays inside the entry band of ([-0-9.]+) bp$/, (_, gain, band) => `صرف ${num(gain)} درصد از حد ورود ${num(band)} در ده‌هزار کمتر است؛ طلای فعلی می‌ماند.`],
    [/^token gap disagrees with spot gold while USDT is away from the free dollar$/, () => "فاصله توکن با انس نقدی یکی نیست و اختلاف تتر با دلار آزاد می‌تواند آن را ساخته باشد. جابه‌جایی انجام نمی‌شود."],
    [/^the visible book cannot fill the switch$/, () => "دفتر سفارشِ دیده‌شده برای پر کردن این جابه‌جایی حجم ندارد."],
    [/^the cheaper gram is not confirmed on consecutive ticks$/, () => "گرم ارزان‌تر هنوز در دو نوبت پشت‌سرهم تأیید نشده است."],
    [/^cash waits until the cheaper gram is confirmed on consecutive ticks$/, () => "نقد می‌ماند تا گرم ارزان‌تر در دو نوبت پشت‌سرهم تأیید شود."],
    [/^open venues ranked by pure-gram cost: (.+)$/, (_, names) => `بازارهای باز، از ارزان به گران بر حسب گرم خالص: ${names.split(", ").map(venue).join("، ")}.`],
    [/^best switch (.+) to (.+) adds ([-0-9.]+) bp after costs$/, (_, source, target, gain) => `بهترین جابه‌جایی از ${venue(source)} به ${venue(target)} بعد از هزینه ${num(gain)} در ده‌هزار به وزن طلا اضافه می‌کند.`],
    [/^spot gold is unavailable, so the futures print is shown and is not traded$/, () => "انس نقدی در دسترس نیست. قیمت آتی فقط نمایش داده می‌شود و با آن معامله نمی‌کنیم."],
    [/^BRSAPI_KEY is not set$/, () => "کلید منبع بازار تنظیم نشده است."],
    [/^NAVASAN_KEY is not set$/, () => "کلید نوسان تنظیم نشده است."],
    [/^GOLDAPI_KEY is not set$/, () => "کلید قیمت جهانی تنظیم نشده است."],
    [/^METALS_DEV_KEY is not set$/, () => "کلید فلزات تنظیم نشده است."],
    [/^(\d+) quotes$/, (_, n) => `${num(n)} قیمت`],
    [/^not offered in this region$/, () => "این منبع در این منطقه سرویس نمی‌دهد. قیمت توکن از نوبیتکس خوانده می‌شود."],
    [/^unreachable$/, () => "از این سرور به این منبع وصل نمی‌شویم. انس نقدی از طلا و ارز خوانده می‌شود."],
    [/^circuit open$/, () => "اتصال قطع است و کمی بعد دوباره تلاش می‌شود."],
    [/^warming up; unspent cash stays in reserve until the spread is estimated$/, () => "هنوز داده کافی جمع نشده است. پول خرج‌نشده تا مشخص شدن فاصله قیمت در ذخیره نقد می‌ماند."],
    [/^domestic gold is the cheaper pure gram after fees, so buy the 18k gram\. This is not a risk-free gap\.$/, () => "بعد از کارمزد، طلای داخل ارزان‌تر است؛ پس ۱۸ عیار بخرید. این اختلاف سود قطعی نیست."],
    [/^domestic gold is rich versus the token after costs, so sell the 18k gram\. This is not a risk-free gap\.$/, () => "بعد از هزینه، طلای داخل از توکن گران‌تر است؛ پس ۱۸ عیار بفروشید. این اختلاف سود قطعی نیست."],
    [/^the token is the cheaper pure gram after fees, so buy Nobitex gold\. This is not a risk-free gap\.$/, () => "بعد از کارمزد، توکن ارزان‌تر است؛ پس طلای نوبیتکس بخرید. این اختلاف سود قطعی نیست."],
    [/^the token is rich versus Tehran after costs, so sell it\. This is not a risk-free gap\.$/, () => "بعد از هزینه، توکن از طلای تهران گران‌تر است؛ پس بفروشید. این اختلاف سود قطعی نیست."],
    [/^USDT is cheaper than the free dollar by more than the Nobitex round trip, so park idle rial in USDT$/, () => "تتر از دلار آزاد بیش از هزینه رفت‌وبرگشت نوبیتکس ارزان‌تر است؛ پس ریال بیکار را به تتر تبدیل کنید."],
    [/^USDT is not cheap versus the free dollar after costs, so idle cash stays in rial$/, () => "بعد از هزینه، تتر از دلار آزاد ارزان‌تر نیست؛ پس پول بیکار ریال می‌ماند."],
    [/^rial cash is spent on the cheaper metal or on USDT when that clears the cost gate$/, () => "ریال فقط وقتی خرج طلای ارزان‌تر یا تتر می‌شود که هزینه معامله را پوشش بدهد."],
    [/^volatility or quote quality cuts the amount that can be spent, so this share stays unspent$/, () => "نوسان یا کیفیت قیمت، مبلغ قابل معامله را کم کرده است؛ این بخش خرج نمی‌شود."],
    [/^the switch does not clear fees and the spread, so keep the metal already held$/, () => "جابه‌جایی، کارمزد و اختلاف خریدوفروش را پوشش نمی‌دهد؛ طلای فعلی می‌ماند."],
    [/^no capital is assigned here on this tick$/, () => "در این نوبت پولی به این بخش نمی‌رسد."],
    [/^gram-drawdown kill switch wants cash$/, () => "به‌خاطر افت موجودی طلا، باید به نقد برگردیم."],
    [/^keep the current mix$/, () => "ترکیب فعلی می‌ماند."],
    [/^volatility is not estimated yet; the gram drawdown gate is ([0-9.]+)%$/, (_, n) => `نوسان هنوز برآورد نشده است. اگر موجودی طلا ${num(n)} درصد افت کند، خرید متوقف می‌شود.`],
    [/^spread volatility ([0-9.]+) versus a ([0-9.]+) target; gram drawdown gate ([0-9.]+)%$/, (_, vol, target, gate) => `نوسان فاصله ${num(vol)} است و هدف ${num(target)} است. اگر موجودی طلا ${num(gate)} درصد افت کند، خرید متوقف می‌شود.`],
    [/^change when z crosses back inside ±([0-9.]+), or the edge falls under the ([0-9.]+) bp margin$/, (_, z, margin) => `اگر نمره فاصله به داخل ±${num(z)} برگردد، یا صرف از ${num(margin)} در ده‌هزار کمتر شود، توصیه عوض می‌شود.`],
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

function tile(label, value, note, cls) {
  const extra = note ? `<em>${esc(note)}</em>` : "";
  return `<div class="kpi ${cls || ""}"><span>${esc(label)}</span><strong dir="ltr">${esc(value)}</strong>${extra}</div>`;
}

function signed(value, digits = 0) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  const number = Number(value);
  const text = Math.abs(number).toLocaleString("fa-IR", { maximumFractionDigits: digits });
  if (number > 0) return isolate(`+${text}`);
  if (number < 0) return isolate(`−${text}`);
  return isolate(text);
}

function pct(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  return `${signed(Number(value) * 100, 2)}٪`;
}

function tone(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number === 0) return "";
  return number > 0 ? "buy" : "sell";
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
  if (flags.gold_18k === "bad") return "نامعتبر";
  const fx = [flags.usd_free, flags.usdt].filter((flag) => flag);
  const intl = [flags.paxg_toman, flags.xaut_toman].filter((flag) => flag);
  if ((fx.length && fx.every((flag) => flag === "bad")) || (intl.length && intl.every((flag) => flag === "bad"))) return "نامعتبر";
  if (flags.xau_usd === "bad") return "یک منبع";
  const watched = [flags.gold_18k, flags.xau_usd, fx.find((flag) => flag && flag !== "bad"), intl.find((flag) => flag && flag !== "bad")];
  if (watched.some((flag) => flag === "degraded")) return "یک منبع";
  if (watched.some(Boolean)) return "سالم";
  return "نامشخص";
}

function spotNote(row) {
  const names = String(row.xau_source || "").split(",").map((name) => PROVIDERS[name.trim()] || name.trim()).filter(Boolean);
  const kind = row.basis === "futures" ? "آتی، نه نقدی" : "نقدی";
  const fresh = FRESH[row.xau_freshness] || "";
  const stamp = row.xau_quote_ts ? when(row.xau_quote_ts) : "";
  return [kind, names.join("، "), fresh, stamp].filter(Boolean).join(" · ");
}

function parseStamp(ts) {
  if (!ts) return null;
  let text = String(ts).trim();
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(text) && !/[zZ]$/.test(text) && !/[+-]\d{2}:\d{2}$/.test(text)) {
    text += "Z";
  }
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? null : date;
}

function tickAgeChip(ts) {
  const date = parseStamp(ts);
  if (!date) return "";
  const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
  if (seconds < 45) return chip("قیمت تازه", "ok");
  if (seconds < 180) return chip(`آخرین قیمت ${fmt(seconds, 0)} ثانیه پیش`);
  return chip(`قیمت ${fmt(Math.round(seconds / 60), 0)} دقیقه کهنه است`, "bad");
}

function waitingConfirm(arb) {
  return Boolean(arb && arb.awaiting_confirmation);
}

function statusHtml(row, storage, scan) {
  if (!row || !row.ts) return chip("هنوز قیمتی نرسیده است");
  const quality = coreQuality(row.quality);
  const action = { switch: "جابه‌جایی", hold: "نگهداری", wait: "صبر", deploy: "ورود" }[(scan && scan.action) || ""] || "";
  const chips = [
    chip(row.in_tehran_hours ? "بازار تهران باز است" : "بازار تهران بسته است", row.in_tehran_hours ? "ok" : ""),
    chip(`موقعیت: ${bookPlace(row)}`),
    chip(`تصمیم: ${ACTIONS[row.signal_action] || "—"}`, row.signal_action === "BUY" || row.signal_action === "SELL" ? "ok" : ""),
    chip(
      quality === "سالم" ? "قیمت‌ها تأیید شد" : quality === "نامعتبر" ? "قیمت نامعتبر است" : quality === "یک منبع" ? "قیمت از یک منبع" : "کیفیت قیمت مشخص نیست",
      quality === "نامعتبر" ? "bad" : quality === "سالم" ? "ok" : "",
    ),
    tickAgeChip(row.ts),
  ];
  if (action) chips.push(chip(`سنجش بازار: ${action}`, scan.action === "switch" ? "ok" : ""));
  if (row.half_life != null) chips.push(chip(`بازگشت تقریبی ${fmt(row.half_life, 1)} نوبت`));
  if (row.killed) chips.push(chip("خرید به‌خاطر افت طلا متوقف است", "bad"));
  if (BASIS[row.basis]) chips.push(chip(BASIS[row.basis]));
  if (storage) chips.push(chip(storage.durable ? "ذخیره پایدار" : "ذخیره محلی", storage.ok ? "ok" : "bad"));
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
    host.innerHTML = "<h2>تقسیم سرمایه</h2><p class=\"empty\">هنوز سرمایه‌ای برای تقسیم نیست.</p>";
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
  host.innerHTML = `<h2>تقسیم سرمایه</h2><div class="alloc-bar">${bar}</div><div class="table-scroll"><table>
    <tr><th>دارایی</th><th>تصمیم</th><th>سهم</th><th>مبلغ، تومان</th><th>ورود</th><th>خروج</th><th>صرف</th><th>ریسک</th><th>شرط تغییر</th><th>دلیل</th></tr>
    ${table}</table></div>`;
}

let lastBody = null;

function marketVisible() {
  const panel = document.getElementById("panel-market");
  return !panel || !panel.classList.contains("hidden");
}

function moneyRow(cells) {
  return `<tr>${cells.map((cell) => `<td>${cell}</td>`).join("")}</tr>`;
}

function renderPeriods(book) {
  const host = document.getElementById("periods");
  if (!host) return;
  const rows = book.periods || [];
  if (!rows.length) {
    host.innerHTML = "";
    return;
  }
  host.innerHTML = rows.map((row) => {
    const note = row.complete ? "از ابتدای این بازه" : "دفتر از این بازه جوان‌تر است؛ تغییر از وزن اولیه";
    return tile(row.label, row.delta == null ? "—" : signed(row.delta, 4) + " گرم", `${note} · ${pct(row.pct)}`, tone(row.delta));
  }).join("");
}

function renderJournal() {
  const host = document.getElementById("journal");
  if (!host) return;
  const signals = (lastBody && lastBody.signals) || [];
  host.innerHTML = signals.length
    ? `<h2>دفتر تصمیم‌ها</h2><div class="table-scroll"><table>
        <tr><th>زمان</th><th>تصمیم</th><th>صرف</th><th>دلیل</th></tr>
        ${signals.map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc((row.action || "").toLowerCase())}">${esc(ACTIONS[row.action] || row.action)}</td><td dir="ltr">${fmt(row.expected_edge_bps, 1)}</td><td>${(row.reasons || []).map(reasonHtml).join(" ")}</td></tr>`).join("")}
      </table></div>`
    : '<p class="empty">هنوز تصمیمی ثبت نشده است.</p>';
}

function renderDesk(book) {
  const overview = document.getElementById("overview");
  if (!overview) return;
  if (!book || !book.ready) {
    const empty = '<p class="empty">هنوز ثبتی در دفتر نیست.</p>';
    overview.innerHTML = empty;
    document.getElementById("overview-change").innerHTML = "";
    document.getElementById("assets").innerHTML = empty;
    document.getElementById("periods").innerHTML = "";
    document.getElementById("pnl").innerHTML = "";
    document.getElementById("performance").innerHTML = "";
    document.getElementById("journal").innerHTML = "";
    document.getElementById("cashflow").innerHTML = "";
    document.getElementById("cash-entries").innerHTML = "";
    document.getElementById("ledger").innerHTML = empty;
    document.getElementById("decision").innerHTML = empty;
    return;
  }
  const wealth = book.wealth || {};
  const change = book.change || {};
  const pnl = book.pnl || {};
  const flow = book.cashflow || {};
  const performance = book.performance || {};
  const decision = book.decision || {};
  const mandate = book.mandate || {};
  const since = book.since_open || {};
  overview.innerHTML = [
    tile("ارزش روز دارایی‌ها، تومان", fmt(wealth.toman, 0)),
    tile("ثروت گرمی", fmt(wealth.gram_wealth, 4), "معیار تصمیم"),
    tile("وزن اولیه، گرم خالص", fmt(mandate.initial_pure_grams, 4), "ثبت اول، بدون تغییر"),
    tile("تغییر از وزن اولیه", signed(since.delta, 4), pct(since.pct), tone(since.delta)),
    tile("طلای خالص، گرم", fmt(wealth.pure_grams, 4)),
    tile("نقد، تومان", fmt(wealth.cash, 0)),
  ].join("");
  renderPeriods(book);
  document.getElementById("overview-change").innerHTML = [
    tile("تغییر ارزش تومانی از اولین ثبت", signed(change.toman, 0), pct(change.toman_pct), tone(change.toman)),
    tile("تغییر ثروت گرمی از اولین ثبت", signed(change.gram_wealth, 4), pct(change.gram_wealth_pct), tone(change.gram_wealth)),
    tile("سود تحقق‌یافته، تومان", signed(pnl.realized_toman, 0), "", tone(pnl.realized_toman)),
    tile("سود تحقق‌نیافته، تومان", signed(pnl.unrealized_toman, 0), pnl.basis_complete ? "" : "بهای تمام‌شده با موجودی جور نیست", tone(pnl.unrealized_toman)),
  ].join("");

  const assets = book.assets || [];
  document.getElementById("assets").innerHTML = assets.length
    ? `<h2>صورت دارایی</h2><div class="table-scroll"><table>
        <tr><th>دارایی</th><th>مقدار</th><th>قیمت</th><th>ارزش، تومان</th><th>بها</th><th>تحقق‌نیافته</th><th>سهم</th></tr>
        ${assets.map((row) => moneyRow([
          esc(VENUES[row.id] || BUCKETS[row.id] || row.id),
          `<span dir="ltr">${fmt(row.qty, row.id === "cash" ? 0 : 4)}</span> ${esc(row.unit || "")}`,
          `<span dir="ltr">${px(row.price)}</span>`,
          `<span dir="ltr">${fmt(row.value, 0)}</span>`,
          `<span dir="ltr">${fmt(row.cost, 0)}</span>`,
          `<span dir="ltr" class="${tone(row.unrealized)}">${signed(row.unrealized, 0)}</span>`,
          `<span dir="ltr">${row.weight == null ? "—" : fmt(row.weight * 100, 1) + "٪"}</span>`,
        ])).join("")}
      </table></div>`
    : '<p class="empty">قیمت روز برای ارزش‌گذاری دارایی کافی نیست.</p>';

  document.getElementById("pnl").innerHTML = [
    tile("سود تحقق‌یافته", signed(pnl.realized_toman, 0), "از فروش‌هایی که بهای تمام‌شده دارند", tone(pnl.realized_toman)),
    tile("سود تحقق‌نیافته", signed(pnl.unrealized_toman, 0), "ارزش روز منهای بها", tone(pnl.unrealized_toman)),
    tile("کارمزد پرداختی", fmt(pnl.fees_toman, 0), "تومان"),
    tile("بیشترین افت ثروت گرمی", pct(performance.max_drawdown), "از اوج ثبت‌شده"),
  ].join("");
  const win = performance.win_rate == null ? "—" : fmt(performance.win_rate * 100, 0) + "٪";
  renderJournal();
  document.getElementById("performance").innerHTML = `<h2>گزارش عملکرد</h2><div class="table-scroll"><table>
      <tr><th>ثبت قیمت</th><th>معامله</th><th>خرید</th><th>فروش</th><th>فروش سودده</th><th>کارمزد، تومان</th></tr>
      <tr>
        <td dir="ltr">${fmt(performance.ticks, 0)}</td>
        <td dir="ltr">${fmt(performance.trades, 0)}</td>
        <td dir="ltr">${fmt(performance.buys, 0)}</td>
        <td dir="ltr">${fmt(performance.sells, 0)}</td>
        <td dir="ltr">${win}</td>
        <td dir="ltr">${fmt(performance.fees_toman, 0)}</td>
      </tr>
    </table></div>`;

  document.getElementById("cashflow").innerHTML = [
    tile("نقد در اولین ثبت", fmt(flow.opening_cash, 0)),
    tile("نقد الان", fmt(flow.closing_cash, 0)),
    tile("ورود از فروش", fmt(flow.inflow, 0)),
    tile("خروج برای خرید", fmt(flow.outflow, 0)),
    tile("خالص معامله‌ها", signed(flow.net_trades, 0), "بعد از کارمزد", tone(flow.net_trades)),
    tile("کارمزد", fmt(flow.fees, 0)),
  ].join("");
  const entries = flow.entries || [];
  document.getElementById("cash-entries").innerHTML = entries.length
    ? `<h2>حرکت نقد هر معامله</h2><div class="table-scroll"><table>
        <tr><th>زمان</th><th>شرح</th><th>اثر بر نقد</th><th>نقد بعد</th></tr>
        ${entries.map((row) => `<tr>
          <td class="when">${esc(when(row.ts))}</td>
          <td class="${esc(row.side)}">${esc(SIDES[row.side] || row.side)} ${esc(venue(row.instrument))}</td>
          <td dir="ltr" class="${tone(row.cash_impact)}">${signed(row.cash_impact, 0)}</td>
          <td dir="ltr">${fmt(row.cash_after, 0)}</td>
        </tr>`).join("")}
      </table></div>`
    : '<p class="empty">هنوز نقدی جابه‌جا نشده است.</p>';

  const ledger = book.ledger || [];
  document.getElementById("ledger").innerHTML = ledger.length
    ? `<h2>سابقه معاملات</h2><div class="table-scroll"><table>
        <tr><th>زمان</th><th>طرف</th><th>مقدار</th><th>قیمت</th><th>مبلغ</th><th>کارمزد</th><th>سود تحقق‌یافته</th><th>نقد بعد</th><th>گرم خالص بعد</th></tr>
        ${ledger.map((row) => `<tr>
          <td class="when">${esc(when(row.ts))}</td>
          <td class="${esc(row.side)}">${esc(SIDES[row.side] || row.side)} ${esc(venue(row.instrument))}</td>
          <td dir="ltr">${fmt(row.qty, 4)}</td>
          <td dir="ltr">${fmt(row.price, 0)}</td>
          <td dir="ltr">${fmt(row.notional_toman, 0)}</td>
          <td dir="ltr">${fmt(row.fee_toman, 0)}</td>
          <td dir="ltr" class="${tone(row.realized_toman)}">${signed(row.realized_toman, 0)}</td>
          <td dir="ltr">${fmt(row.cash_after, 0)}</td>
          <td dir="ltr">${fmt(row.pure_grams_after, 4)}</td>
        </tr>`).join("")}
      </table></div>`
    : '<p class="empty">هنوز معامله‌ای ثبت نشده است.</p>';

  const steps = decision.steps || [];
  const arb = (lastBody && lastBody.arb) || {};
  const headline = decision.killed
    ? "به‌خاطر افت موجودی طلا، خرید جدید متوقف است."
    : arb.clears
      ? `طلا را از ${venue(arb.move_from)} به ${venue(arb.move_to)} ببرید. این جابه‌جایی بعد از هزینه حدود ${fmt(arb.gain_pct, 2)} درصد به وزن طلا اضافه می‌کند.`
      : arb.session_blocked
        ? `جابه‌جایی از ${venue(arb.move_from)} به ${venue(arb.move_to)} بعد از هزینه به‌صرفه است، اما بازار تهران بسته است.`
          : arb.wait_for && !(arb.held || []).includes(arb.wait_for)
          ? `${venue(arb.wait_for)} ارزان‌تر است. تا باز شدن آن بازار، خرید بازار گران‌تر انجام نمی‌شود.`
          : arb.fx_blocked
            ? "فاصله توکن با انس نقدی یکی نیست. تا وقتی اختلاف تتر این فاصله را توضیح می‌دهد، جابه‌جایی انجام نمی‌شود."
            : waitingConfirm(arb)
              ? "گرم ارزان‌تر هنوز در دو نوبت پشت‌سرهم تأیید نشده است."
              : steps.length
        ? "برای نزدیک شدن به هدف، این جابه‌جایی‌ها پیشنهاد می‌شود. اختلاف قیمت سود قطعی نیست."
        : "بعد از هزینه، جابه‌جایی وزن طلا را زیاد نمی‌کند.";
  const stepRows = steps.length
    ? `<div class="table-scroll"><table>
        <tr><th>دارایی</th><th>کار</th><th>ارزش الان</th><th>هدف</th><th>فاصله</th><th>دلیل</th></tr>
        ${steps.map((row) => `<tr>
          <td>${esc(BUCKETS[row.bucket] || row.bucket)}</td>
          <td class="${esc(row.action)}">${esc(SIDES[row.action] || ACTIONS[String(row.action || "").toUpperCase()] || row.action)}</td>
          <td dir="ltr">${fmt(row.now_toman, 0)}</td>
          <td dir="ltr">${fmt(row.target_toman, 0)}</td>
          <td dir="ltr" class="${tone(row.gap_toman)}">${signed(row.gap_toman, 0)}</td>
          <td>${reasonHtml(row.reason || "")}</td>
        </tr>`).join("")}
      </table></div>`
    : "";
  const why = ((lastBody && lastBody.kpis && lastBody.kpis.reasons) || []).map(reasonHtml);
  const whyHtml = why.length ? `<ul>${why.map((row) => `<li>${row}</li>`).join("")}</ul>` : "";
  document.getElementById("decision").innerHTML = `<h2>تصمیم این نوبت: ${esc(ACTIONS[decision.action] || "—")}</h2><p>${esc(headline)}</p>${whyHtml}${stepRows}`;
}

function renderScan(scan) {
  const host = document.getElementById("scan");
  if (!host) return;
  if (!scan || !Array.isArray(scan.venues) || !scan.venues.length) {
    host.innerHTML = '<p class="empty">هنوز قیمت بازارها برای سنجش کافی نیست.</p>';
    return;
  }
  const action = { switch: "جابه‌جایی", hold: "نگهداری", wait: "صبر", deploy: "ورود" }[scan.action] || scan.action || "—";
  const best = scan.best_switch;
  const bestText = best
    ? `از ${venue(best.source)} به ${venue(best.target)}؛ ${fmt(best.gain_bps, 1)} در ده‌هزار`
    : "جابه‌جاییِ بعد از هزینه، وزن طلا را زیاد نمی‌کند";
  const criteria = scan.criteria || {};
  const plan = scan.plan || {};
  const held = new Set(scan.held || plan.held || []);
  const confirmText = waitingConfirm(plan)
    ? "گرم ارزان‌تر هنوز تأیید نشده"
    : plan.confirmed
      ? "جابه‌جایی در دو نوبت تأیید شده"
      : "برای نگهداری فعلی تأیید جدا لازم نیست";
  const venueRows = scan.venues.map((row) => {
    const cls = [held.has(row.venue) ? "held" : "", row.rank === 1 ? "cheapest" : ""].filter(Boolean).join(" ");
    return `<tr class="${cls}">
      <td>${esc(venue(row.venue))}${held.has(row.venue) ? " · الان در دفتر" : ""}</td>
      <td dir="ltr">${row.rank == null ? "—" : fmt(row.rank, 0)}</td>
      <td>${row.open ? "باز" : row.quoted ? "بسته" : "نامعتبر"}</td>
      <td>${esc({ good: "خوب", degraded: "یک منبع", bad: "نامعتبر" }[row.quality] || row.quality || "—")}</td>
      <td dir="ltr">${px(row.bid)}</td>
      <td dir="ltr">${px(row.ask)}</td>
      <td dir="ltr">${fmt(row.buy_cost, 0)}</td>
      <td dir="ltr">${fmt(row.sell_proceeds, 0)}</td>
    </tr>`;
  }).join("");
  const blockers = { quality: "کیفیت قیمت", session: "بازار بسته", depth: "عمق دفتر", costs: "هزینه" };
  const switchRows = (scan.switches || []).map((row) => `<tr>
      <td>از ${esc(venue(row.source))} به ${esc(venue(row.target))}</td>
      <td dir="ltr">${fmt(row.gain_bps, 1)}</td>
      <td dir="ltr">${fmt(row.hurdle_bps, 1)}</td>
      <td class="${row.clears ? "buy" : ""}">${row.clears ? "انجام شود" : "انجام نشود"}</td>
      <td>${esc((row.blockers || []).map((name) => blockers[name] || name).join("، ") || "—")}</td>
    </tr>`).join("");
  host.innerHTML = `
    <p>تصمیم این نوبت: ${esc(action)}. ${esc(bestText)}.</p>
    <p>حد نگه داشتن ${fmt(criteria.hold_margin_bps, 0)} در ده‌هزار، حد ورود ${fmt(criteria.hurdle_bps, 0)} در ده‌هزار، لغزش ${fmt(criteria.slippage_bps, 0)} در ده‌هزار، تأیید ${fmt(criteria.confirm_bars, 0)} نوبت. ${esc(confirmText)}.</p>
    <div class="table-scroll"><table>
      <tr><th>بازار</th><th>رتبه</th><th>وضعیت</th><th>کیفیت</th><th>خرید</th><th>فروش</th><th>هزینه خرید هر گرم خالص</th><th>دریافتی فروش هر گرم خالص</th></tr>
      ${venueRows}
    </table></div>
    <div class="table-scroll"><table>
      <tr><th>جابه‌جایی</th><th>صرف، در ده‌هزار</th><th>حد ورود</th><th>نتیجه</th><th>مانع</th></tr>
      ${switchRows}
    </table></div>`;
}

function renderArb(arb) {
  const host = document.getElementById("arb");
  if (!host) return;
  if (!arb || (arb.cross_pct == null && arb.spot_pct == null && arb.token_pct == null && arb.gain_pct == null)) {
    host.innerHTML = '<p class="empty">هنوز قیمت دو بازار برای سنجش حباب کافی نیست.</p>';
    return;
  }
  const move = arb.clears
    ? `از ${venue(arb.move_from)} به ${venue(arb.move_to)}؛ هر ۱۰۰ گرم خالص حدود ${fmt(arb.gain_pct, 2)} گرم بیشتر`
    : arb.session_blocked
      ? "جابه‌جایی به‌صرفه است، اما بازار تهران بسته است"
        : arb.wait_for && !(arb.held || []).includes(arb.wait_for)
          ? `${venue(arb.wait_for)} ارزان‌تر است و تا باز شدن آن بازار صبر می‌شود`
          : arb.fx_blocked
            ? "فاصله توکن با انس نقدی یکی نیست"
            : waitingConfirm(arb)
              ? "گرم ارزان‌تر هنوز تأیید نشده است"
              : "بعد از کارمزد و اختلاف خریدوفروش، جابه‌جایی وزن طلا را زیاد نمی‌کند";
  const bubble = (value, rich, cheap) => {
    if (value == null || !Number.isFinite(Number(value))) return ["", ""];
    if (value > 0) return [rich, "sell"];
    if (value < 0) return [cheap, "buy"];
    return ["هم‌قیمت", ""];
  };
  const cross = bubble(arb.cross_pct, "تهران گران‌تر است", "تهران ارزان‌تر است");
  const spot = bubble(arb.spot_pct, "۱۸ عیار از انس نقدی گران‌تر است", "۱۸ عیار از انس نقدی ارزان‌تر است");
  const token = bubble(arb.token_pct, "پکس‌گلد از انس گران‌تر است", "پکس‌گلد از انس ارزان‌تر است");
  const hurdle = arb.hurdle_bps == null ? "—" : fmt(arb.hurdle_bps, 0);
  const hold = arb.hold_margin_bps == null ? "" : `حد نگه داشتن ${fmt(arb.hold_margin_bps, 0)} در ده‌هزار`;
  host.innerHTML = [
    tile("حباب تهران نسبت به توکن", arb.cross_pct == null ? "—" : fmt(arb.cross_pct, 2) + "٪", cross[0], cross[1]),
    tile("حباب تهران نسبت به انس", arb.spot_pct == null ? "—" : fmt(arb.spot_pct, 2) + "٪", spot[0], spot[1]),
    tile("حباب توکن نسبت به انس", arb.token_pct == null ? "—" : fmt(arb.token_pct, 2) + "٪", token[0], token[1]),
    tile("جابه‌جایی سرمایه", arb.clears ? "انجام شود" : arb.session_blocked || (arb.wait_for && !(arb.held || []).includes(arb.wait_for)) ? "صبر" : "نگه دارید", move, arb.clears ? "buy" : ""),
    tile("حد ورود جابه‌جایی", hurdle, hold, ""),
  ].join("");
}

function render(body) {
  lastBody = body;
  const k = body.kpis || {};
  const banner = document.getElementById("banner");
  if (body.origin === "synthetic") {
    banner.textContent = "این اعداد نمونه هستند و قیمت زنده بازار نیستند.";
    banner.classList.remove("hidden");
  } else if (body.origin === "history") {
    banner.textContent = "بازپخش تاریخچه واقعی. سفارش کاغذی در کندل بعد بررسی می‌شود.";
    banner.classList.remove("hidden");
  } else if (body.origin === "live") {
    banner.textContent = "دفتر آزمایشی با قیمت زنده. سفارش در نوبت بعد بررسی می‌شود و اختلاف قیمت سود قطعی نیست.";
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
  document.getElementById("clock").textContent = k.ts ? when(k.ts) : "منتظر اولین قیمت";
  document.getElementById("status").innerHTML = statusHtml(k, body.storage, body.scan);
  renderArb(body.arb);
  renderScan(body.scan);
  const spreadNote = (bid, ask, fallback) => {
    if (bid == null && ask == null) return fallback || "";
    return `خرید ${fmt(bid, 0)} · فروش ${fmt(ask, 0)}`;
  };
  document.getElementById("quotes").innerHTML = [
    tile("طلای ۱۸ عیار، تومان هر گرم", fmt(k.gold_18k, 0), spreadNote(k.gold_18k_bid, k.gold_18k_ask)),
    tile("تتر، تومان", fmt(k.usdt, 0)),
    tile("انس جهانی نقدی، دلار", fmt(k.xau_usd, 2), spotNote(k)),
    tile("پکس‌گلد، توکن نوبیتکس، تتر", fmt(k.paxg_usdt, 2), "قیمت توکن، جدا از انس نقدی"),
    tile("پکس‌گلد، توکن نوبیتکس، تومان", fmt(k.paxg_toman, 0), spreadNote(k.paxg_bid, k.paxg_ask, "قابل معامله در نوبیتکس")),
    tile("تترگلد، توکن نوبیتکس، تومان", fmt(k.xaut_toman, 0), spreadNote(k.xaut_bid, k.xaut_ask, "قابل معامله در نوبیتکس")),
    tile("ارزش منصفانه ۱۸ عیار، تومان", fmt(k.fair_free, 0), k.basis === "futures" ? "چون انس نقدی نیست، این عدد از آتی آمده" : ""),
  ].join("");
  document.getElementById("kpis").innerHTML = [
    tile("طلای خالص، گرم", fmt(k.pure_grams, 4)),
    tile("نقد، تومان", fmt(k.cash, 0)),
    tile("قیمت ۱۸ عیار، تومان", fmt(k.gold_18k, 0)),
    tile("ارزش منصفانه با دلار آزاد", fmt(k.fair_free, 0)),
    tile("اختلاف با ارزش منصفانه", k.bubble_free_pct == null ? "—" : fmt(k.bubble_free_pct, 2) + "٪"),
    tile("نمره فاصله از میانگین", fmt(k.z_level == null ? k.z : k.z_level, 2), k.z == null ? "" : `نمره کوتاه‌مدت ${fmt(k.z, 2)}`),
    tile("امتیاز موقعیت", fmt(body.score, 1)),
    tile("تصمیم", ACTIONS[k.signal_action] || "—"),
    tile("صرف احتمالی", fmt(k.edge_bps, 1), "در ده‌هزار"),
  ].join("");
  renderAllocation(k.allocation || []);

  renderDesk(body.books || {});
  if (!marketVisible()) return;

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
        line("فاصله", s.x, "#e6c36a"),
        line("میانگین", s.x_mean, "#a39880", { borderDash: [4, 4] }),
        line("سقف", s.x_upper, "#5c5344"),
        line("کف", s.x_lower, "#5c5344"),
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
    ? `<table><tr><th>زمان</th><th>تصمیم</th><th>صرف</th><th>دلیل</th></tr>${signals
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc((row.action || "").toLowerCase())}">${esc(ACTIONS[row.action] || row.action)}</td><td dir="ltr">${fmt(row.expected_edge_bps, 1)}</td><td>${(row.reasons || []).map(reasonHtml).join(" ")}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">هنوز سیگنالی ثبت نشده است.</p>';
  const trades = body.trades || [];
  document.getElementById("trades").innerHTML = trades.length
    ? `<table><tr><th>زمان</th><th>طرف</th><th>مقدار</th><th>قیمت</th></tr>${trades
        .map((row) => `<tr><td class="when">${esc(when(row.ts))}</td><td class="${esc(row.side)}">${esc(SIDES[row.side] || row.side)} ${esc(venue(row.instrument))}</td><td dir="ltr">${fmt(row.qty, 4)}</td><td dir="ltr">${fmt(row.price, 0)}</td></tr>`)
        .join("")}</table>`
    : '<p class="empty">هنوز معامله‌ای انجام نشده است. سفارش کاغذی در نوبت بعد بررسی می‌شود.</p>';
  const providers = body.providers || [];
  document.getElementById("providers").innerHTML = providers.length
    ? `<table><tr><th>نام</th><th>وضعیت</th></tr>${providers
        .map((row) => {
          const lag = row.latency_ms == null ? "" : ` · ${fmt(row.latency_ms, 0)} میلی‌ثانیه`;
          return `<tr><td>${esc(PROVIDERS[row.name] || row.name)}</td><td class="${esc(row.state)}">${esc(STATES[row.state] || row.state)}${lag}<br><span class="empty">${reasonHtml(row.detail || "")}</span></td></tr>`;
        })
        .join("")}</table>`
    : '<p class="empty">هنوز منبعی گزارش نداده است.</p>';
}

document.getElementById("desk").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button || !button.dataset.desk) return;
  const name = button.dataset.desk;
  document.querySelectorAll("[data-panel]").forEach((panel) => {
    panel.classList.toggle("hidden", panel.dataset.panel !== name);
  });
  document.querySelectorAll("#desk button").forEach((item) => {
    const on = item === button;
    item.classList.toggle("on", on);
    item.setAttribute("aria-pressed", on ? "true" : "false");
  });
  if (name === "market" && lastBody) render(lastBody);
});

let seen = "";
let loading = false;

async function refresh() {
  if (loading) return;
  loading = true;
  const banner = document.getElementById("banner");
  try {
    const response = await fetch("/api/dashboard");
    if (response.status === 429) {
      banner.textContent = "درخواست‌ها زیاد شده است. چند لحظه دیگر دوباره تلاش کنید.";
      banner.classList.remove("hidden");
      return;
    }
    if (!response.ok) throw new Error(String(response.status));
    const body = await response.json();
    const key = JSON.stringify(body);
    if (key === seen) {
      if (lastBody) document.getElementById("status").innerHTML = statusHtml(lastBody.kpis || {}, lastBody.storage, lastBody.scan);
      return;
    }
    seen = key;
    render(body);
  } catch (err) {
    banner.textContent = "اتصال قطع شد. دوباره تلاش می‌کنیم.";
    banner.classList.remove("hidden");
  } finally {
    loading = false;
  }
}

refresh();
setInterval(refresh, 5000);
