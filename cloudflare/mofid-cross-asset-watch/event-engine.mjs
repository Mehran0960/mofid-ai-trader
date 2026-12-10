const MONTHS = {
  january: 1, february: 2, march: 3, april: 4, may: 5, june: 6,
  july: 7, august: 8, september: 9, october: 10, november: 11, december: 12
};

const RULES = [
  ["MONETARY_POLICY", /\b(fomc|federal reserve|central bank|interest rate|rate decision|ecb|bank of england|boj|monetary policy|policy rate|quantitative easing|quantitative tightening)\b|نرخ بهره|بانک مرکزی|سیاست پولی|پایه پولی/i],
  ["INFLATION", /\b(cpi|pce|ppi|inflation|consumer price|producer price|wage growth|price pressures)\b|تورم|شاخص قیمت|هزینه زندگی/i],
  ["GROWTH", /\b(gdp|payrolls|employment|unemployment|retail sales|industrial production|pmi|recession|consumer spending|business activity)\b|رشد اقتصادی|اشتغال|تولید ناخالص/i],
  ["FINANCIAL_STABILITY", /\b(bank run|bank failure|bank stress|financial stability|credit crunch|credit spread|liquidity stress|systemic risk|capital adequacy|sovereign default|debt crisis|funding stress)\b|بحران بانکی|ریسک سیستمی|ثبات مالی|بحران بدهی|نقدینگی بانکی/i],
  ["FISCAL_POLICY", /\b(budget deficit|fiscal policy|government debt|debt ceiling|sovereign debt|public spending|tax policy|government borrowing)\b|کسری بودجه|سیاست مالی|بدهی دولت|مالیات|اوراق دولتی/i],
  ["TRADE_POLICY", /\b(tariff|tariffs|trade war|trade restriction|export control|import duty|trade deal|customs duty)\b|تعرفه|جنگ تجاری|محدودیت صادرات|محدودیت واردات/i],
  ["GEOPOLITICS", /\b(war|military|missile|troops|naval|sanction|sanctions|ceasefire|invasion|conflict|strait of hormuz|red sea|taiwan|ukraine|iran|israel|shipping disruption|supply disruption)\b|جنگ|تحریم|تنش|ناو|موشک|تنگه هرمز|اختلال کشتیرانی/i],
  ["ENERGY", /\b(oil|crude|brent|wti|natural gas|opec|petroleum|energy supply|pipeline|lng|refinery|oil production)\b|نفت|گاز|انرژی|اوپک|پالایشگاه/i],
  ["COMMODITIES", /\b(gold|silver|copper|aluminum|wheat|corn|soybean|commodity|commodities|precious metals)\b|طلا|نقره|مس|آلومینیوم|کالا|فلزات گرانبها/i],
  ["FX", /\b(fx|foreign exchange|currency|dollar|euro|yen|yuan|exchange rate|devaluation|foreign reserves)\b|ارز|دلار|یورو|نرخ ارز|ذخایر ارزی|کاهش ارزش پول/i],
  ["RATES", /\b(treasury yield|bond yield|yield curve|auction|government bond|bond market|real yield)\b|بازده اوراق|حراج اوراق|بازار بدهی/i],
  ["EQUITIES", /\b(stock market|equities|shares|s&p 500|nasdaq|dow jones|equity index|stock exchange|market rally|market selloff)\b|بورس|سهام|شاخص کل|بازار سرمایه/i],
  ["CRYPTO", /\b(bitcoin|crypto|cryptocurrency|ethereum|digital assets|spot etf|stablecoin)\b|بیت.?کوین|رمزارز|دارایی دیجیتال/i]
];
const PRIMARY = new Set(["fed_monetary", "bls_economic_data", "eia_press", "eia_today", "ecb_press", "ecb_stats", "bis_press", "bis_data_releases", "boj_news", "cbi_news"]);
const IMPACT_KEYS = ["gold", "oil", "usd", "risk_assets", "iran_fx", "tehran_equities", "crypto"];
const DIRECTIONS = new Set(["BULLISH", "BEARISH", "NEUTRAL", "UNCERTAIN"]);
const HORIZONS = new Set(["INTRADAY", "DAYS", "WEEKS", "UNSPECIFIED"]);
const CATEGORIES = new Set(["MONETARY_POLICY", "INFLATION", "GROWTH", "FINANCIAL_STABILITY", "FISCAL_POLICY", "TRADE_POLICY", "GEOPOLITICS", "ENERGY", "COMMODITIES", "FX", "RATES", "EQUITIES", "CRYPTO", "OTHER"]);
const MACRO_RELEVANCE = /\b(econom(?:y|ic|ics)|financial|finance|market|markets|central bank|interest rate|policy rate|inflation|cpi|pce|ppi|gdp|payroll|employment|unemployment|treasury|bond|yield|credit|liquidity|bank|debt|deficit|currency|dollar|euro|yen|yuan|exchange rate|forex|fx|gold|silver|copper|oil|crude|brent|wti|opec|natural gas|energy|commodity|commodities|stock market|equities|shares|equity index|bitcoin|crypto|cryptocurrency|ethereum|etf|tariff|sanction|sanctions|trade war|export control|shipping|strait of hormuz|red sea|iran|israel|ukraine|taiwan|geopolitical|sovereign|default|imf|world bank|bis|ecb|boj|fomc|federal reserve|fed)\b|اقتصاد|اقتصادی|مالی|بازار|بانک مرکزی|نرخ بهره|تورم|شاخص قیمت|اشتغال|بیکاری|تولید ناخالص|اوراق|بازده|اعتبار|نقدینگی|بانک|بدهی|کسری بودجه|ارز|دلار|یورو|نرخ ارز|طلا|نقره|مس|نفت|گاز|انرژی|اوپک|بورس|سهام|شاخص کل|بیت.?کوین|رمزارز|صندوق|تعرفه|تحریم|جنگ|تنگه هرمز|کشتیرانی|صادرات|واردات/i;
const OFF_TOPIC = /\b(athletics|baseball|basketball|football|soccer|nfl|nba|nhl|mlb|hockey|college sports|sports betting|funeral|mortuary|obituary|racing|race results|wedding|celebrity gossip)\b|فوتبال|بسکتبال|والیبال|ورزشی|درگذشت|مراسم خاکسپاری/i;

function decode(value = "") {
  return String(value).replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/&nbsp;/gi, " ").replace(/&amp;/gi, "&").replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">").replace(/&quot;/gi, '"').replace(/&apos;/gi, "'")
    .replace(/&#39;/g, "'").replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)));
}

function clean(value = "") {
  const text = String(value).replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/<script\b[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]*>/g, " ");
  return decode(text).replace(/\s+/g, " ").trim();
}

function textTag(block, tag) {
  const re = new RegExp("<(?:[a-z0-9_-]+:)?" + tag + "(?:\\s[^>]*)?>([\\s\\S]*?)</(?:[a-z0-9_-]+:)?" + tag + ">", "i");
  const m = String(block).match(re);
  return m ? clean(m[1]) : "";
}

function linkTag(block) {
  const atom = String(block).match(/<link\b[^>]*href=["']([^"']+)["'][^>]*>/i);
  if (atom) return decode(atom[1]).trim();
  return textTag(block, "link");
}

function httpUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

export function classifyMacroEvent(value = "") {
  const source = String(value);
  for (const [category, pattern] of RULES) if (pattern.test(source)) return category;
  return "OTHER";
}

export function isRelevantMacroArticle(row = {}) {
  if (String(row.source_tier || "").toUpperCase() === "PRIMARY") return true;
  const text = String(row.title || "") + " " + String(row.snippet || "");
  if (!MACRO_RELEVANCE.test(text)) return false;
  if (OFF_TOPIC.test(text) && !/\b(financial|econom|market|inflation|central bank|interest rate|oil|gold|currency|trade policy|tariff|sanction)\b|اقتصاد|مالی|بازار|تورم|نرخ ارز|نرخ بهره|بانک مرکزی|طلا|نفت|تحریم/i.test(text)) return false;
  return true;
}

export function parseFeedXml(xml, metadata, capturedAt = Date.now(), maxAgeDays = 14) {
  const source = String(xml || "").replace(/\r\n[ \t]/g, "").replace(/\n[ \t]/g, "");
  const blocks = [...source.matchAll(/<(item|entry)\b[^>]*>([\s\S]*?)<\/\1>/gi)];
  const output = [];
  for (const match of blocks.slice(0, 40)) {
    const block = match[2];
    const title = textTag(block, "title").slice(0, 500);
    const url = httpUrl(linkTag(block));
    const dateText = textTag(block, "pubDate") || textTag(block, "published") || textTag(block, "updated") || textTag(block, "date");
    const published = Date.parse(dateText);
    const snippet = (textTag(block, "description") || textTag(block, "summary") || textTag(block, "content")).slice(0, 1200);
    const sourceName = (textTag(block, "source") || metadata.publisher || "").slice(0, 120);
    if (!title || !url) continue;
    if (Number.isFinite(published) && (published > capturedAt + 5 * 60000 || capturedAt - published > maxAgeDays * 86400000)) continue;
    output.push({
      feed_id: metadata.id, url, title, snippet, source: sourceName || null,
      published_at_ms: Number.isFinite(published) ? published : null,
      captured_at_ms: capturedAt, source_tier: metadata.tier || "AGGREGATED",
      category: metadata.category || classifyMacroEvent(title + " " + snippet)
    });
  }
  return output;
}

function unfoldIcs(value = "") {
  return String(value).replace(/\r?\n[ \t]/g, "").replace(/\r/g, "");
}

function unescapeIcs(value = "") {
  return String(value).replace(/\\n/gi, "\n").replace(/\\,/g, ",")
    .replace(/\\;/g, ";").replace(/\\\\/g, "\\").trim();
}

function parseYmd(value) {
  const match = String(value).match(/^(\d{4})(\d{2})(\d{2})$/);
  if (!match) return null;
  return {year: Number(match[1]), month: Number(match[2]), day: Number(match[3])};
}

function localTimeToUtc(dateText, timeText, timeZone) {
  const date = parseYmd(dateText);
  const time = String(timeText).match(/^(\d{2})(\d{2})(\d{2})?$/);
  if (!date || !time) return null;
  const target = Date.UTC(date.year, date.month - 1, date.day, Number(time[1]), Number(time[2]), Number(time[3] || 0));
  let guess = target;
  const formatter = new Intl.DateTimeFormat("en-US", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  });
  for (let i = 0; i < 3; i++) {
    const parts = Object.fromEntries(formatter.formatToParts(new Date(guess))
      .filter(x => x.type !== "literal").map(x => [x.type, Number(x.value)]));
    const shown = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
    guess += target - shown;
  }
  return guess;
}

function calendarRecord(sourceId, sourceUrl, name, category, country, date, timeMs, zone, precision, raw) {
  const slug = String(name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 70);
  return {
    event_id: sourceId + ":" + date + ":" + slug,
    source_id: sourceId, source_url: sourceUrl, event_name: String(name).slice(0, 250),
    event_category: category || classifyMacroEvent(name), country_code: country,
    scheduled_date: date, scheduled_at_ms: Number.isFinite(timeMs) ? timeMs : null,
    time_zone: zone, time_precision: precision, status: "SCHEDULED", raw_text: String(raw || "").slice(0, 1000)
  };
}

export function parseBlsIcsEvents(ics, nowMs = Date.now()) {
  const events = [];
  const blocks = unfoldIcs(ics).split(/BEGIN:VEVENT/i).slice(1);
  for (const block of blocks) {
    const body = block.split(/END:VEVENT/i)[0] || "";
    const start = body.split("\n").find(x => /^DTSTART(?:;[^:]*)?:/i.test(x));
    const summary = body.split("\n").find(x => /^SUMMARY(?:;[^:]*)?:/i.test(x));
    if (!start || !summary) continue;
    const colon = start.indexOf(":");
    const params = start.slice(0, colon);
    const value = start.slice(colon + 1).trim();
    const zoneMatch = params.match(/TZID=([^;:]+)/i);
    let zone = zoneMatch ? zoneMatch[1] : "America/New_York";
    const name = unescapeIcs(summary.slice(summary.indexOf(":") + 1));
    let date = null, timeMs = null, precision = "DATE_ONLY";
    if (/^\d{8}$/.test(value)) {
      const p = parseYmd(value);
      if (!p) continue;
      date = p.year + "-" + String(p.month).padStart(2, "0") + "-" + String(p.day).padStart(2, "0");
    } else {
      const utc = value.match(/^(\d{8})T(\d{6})Z$/i);
      const local = value.match(/^(\d{8})T(\d{4})(\d{2})?$/i);
      const p = parseYmd(utc ? utc[1] : local && local[1]);
      if (!p) continue;
      date = p.year + "-" + String(p.month).padStart(2, "0") + "-" + String(p.day).padStart(2, "0");
      if (utc) zone = "UTC";
      timeMs = utc
        ? Date.UTC(p.year, p.month - 1, p.day, Number(utc[2].slice(0, 2)), Number(utc[2].slice(2, 4)), Number(utc[2].slice(4, 6)))
        : localTimeToUtc(local[1], local[2] + (local[3] || ""), zone);
      if (timeMs !== null) precision = "MINUTE";
    }
    const day = Date.parse(date + "T00:00:00Z");
    if (day < nowMs - 14 * 86400000 || day > nowMs + 200 * 86400000) continue;
    events.push(calendarRecord("bls_calendar", "https://www.bls.gov/schedule/news_release/bls.ics",
      name, classifyMacroEvent(name), "US", date, timeMs, zone, precision, start + " | " + summary));
  }
  return events;
}


export function parseFedBoardCalendarHtml(html, nowMs = Date.now()) {
  const text = clean(String(html || "")).replace(/\s+/g, " ");
  const monthMatch = text.match(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})\b/i);
  if (!monthMatch) return [];
  const month = MONTHS[monthMatch[1].toLowerCase()];
  const year = Number(monthMatch[2]);
  const start = text.indexOf("FOMC Meetings");
  if (start < 0) return [];
  const nextBoard = text.indexOf("Board Meetings", start);
  const nextStats = text.indexOf("Statistical Releases", start);
  const ends = [nextBoard, nextStats].filter(x => x >= 0);
  const end = ends.length ? Math.min(...ends) : Math.min(text.length, start + 5000);
  const block = text.slice(start, end);
  const decision = block.match(/(\d{1,2}:\d{2})\s*([ap])\.m\.\s*FOMC Meeting\b[\s\S]{0,180}?Press Conference\s+(\d{1,2})/i);
  const press = block.match(/(\d{1,2}:\d{2})\s*([ap])\.m\.\s*FOMC Press Conference\s+(\d{1,2})/i);
  const events = [];
  const add = (match, name) => {
    if (!match) return;
    const day = Number(match[3]);
    const date = year + "-" + String(month).padStart(2, "0") + "-" + String(day).padStart(2, "0");
    const hhmm = match[1].split(":").map(Number);
    const hour = (hhmm[0] % 12) + (match[2].toLowerCase() === "p" ? 12 : 0);
    const timeMs = localTimeToUtc(
      String(year) + String(month).padStart(2, "0") + String(day).padStart(2, "0"),
      String(hour).padStart(2, "0") + String(hhmm[1]).padStart(2, "0") + "00",
      "America/New_York"
    );
    const dayMs = Date.parse(date + "T00:00:00Z");
    if (dayMs < nowMs - 14 * 86400000 || dayMs > nowMs + 200 * 86400000) return;
    events.push(calendarRecord(
      "fed_board_calendar",
      "https://www.federalreserve.gov/newsevents/calendar.htm",
      name,
      "MONETARY_POLICY",
      "US",
      date,
      timeMs,
      "America/New_York",
      "MINUTE",
      match[0]
    ));
  };
  add(decision, "FOMC policy decision and statement");
  add(press, "FOMC press conference");
  return events;
}

export function parseFomcCalendarHtml(html, nowMs = Date.now()) {
  const plain = clean(String(html).replace(/<script\b[\s\S]*?<\/script>/gi, " ")).replace(/\s+/g, " ");
  const sections = [...plain.matchAll(/\b(20\d{2})\s+FOMC Meetings([\s\S]*?)(?=\b20\d{2}\s+FOMC Meetings|$)/gi)];
  const events = [];
  for (const section of sections) {
    const year = Number(section[1]);
    const pattern = /\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\s*[-–]\s*(\d{1,2})\s*\*?/gi;
    for (const m of section[2].matchAll(pattern)) {
      const month = MONTHS[m[1].toLowerCase()];
      const day = Number(m[3]);
      const date = year + "-" + String(month).padStart(2, "0") + "-" + String(day).padStart(2, "0");
      const dateMs = Date.parse(date + "T00:00:00Z");
      if (dateMs < nowMs - 14 * 86400000 || dateMs > nowMs + 500 * 86400000) continue;
      events.push(calendarRecord("fomc_calendar", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        "FOMC policy decision date (" + m[1] + " " + day + ", " + year + ")", "MONETARY_POLICY", "US",
        date, null, "America/New_York", "DATE_ONLY", m[0]));
    }
  }
  return events;
}

export function parseBeaScheduleHtml(html, nowMs = Date.now()) {
  const sourceUrl = "https://www.bea.gov/news/schedule";
  const content = String(html || "");
  const yearMatch = clean(content).match(/\bYear\s+(20\d{2})\b/i) || content.match(/<option(?=[^>]*selected)[^>]*>(20\d{2})<\/option>/i) || content.match(/value=["'](20\d{2})["'](?=[^>]*selected)/i);
  const defaultYear = yearMatch ? Number(yearMatch[1]) : new Date(nowMs).getUTCFullYear();
  const events = [];
  for (const row of content.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)) {
    const rowHtml = row[1];
    const rowText = clean(rowHtml);
    const m = rowText.match(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\s+(\d{1,2}:\d{2})\s*(AM|PM)\b([\s\S]*)/i);
    if (!m) continue;
    const month = MONTHS[m[1].toLowerCase()];
    const day = Number(m[2]);
    const parts = m[3].split(":").map(Number);
    const suffix = m[4].toUpperCase();
    const hour = (parts[0] % 12) + (suffix === "PM" ? 12 : 0);
    const date = defaultYear + "-" + String(month).padStart(2, "0") + "-" + String(day).padStart(2, "0");
    const timeMs = localTimeToUtc(String(defaultYear) + String(month).padStart(2, "0") + String(day).padStart(2, "0"),
      String(hour).padStart(2, "0") + String(parts[1]).padStart(2, "0") + "00", "America/New_York");
    const dateMs = Date.parse(date + "T00:00:00Z");
    if (dateMs < nowMs - 14 * 86400000 || dateMs > nowMs + 200 * 86400000) continue;
    const links = [...rowHtml.matchAll(/<a\b[^>]*href=["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi)];
    const meaningful = links.find(x => !/^view$/i.test(clean(x[2])));
    const url = meaningful
      ? (meaningful[1].startsWith("http") ? meaningful[1] : new URL(meaningful[1], "https://www.bea.gov").href)
      : sourceUrl;
    let name = clean(meaningful ? meaningful[2] : m[5]).replace(/\s*View\s*$/i, "").trim();
    if (!name) name = "BEA economic release";
    events.push(calendarRecord("bea_calendar", url, name, classifyMacroEvent(name), "US", date,
      timeMs, "America/New_York", "MINUTE", rowText));
  }
  return events;
}


export function parseGdeltArticles(payload, capturedAt = Date.now(), maxAgeHours = 24) {
  const articles = Array.isArray(payload?.articles) ? payload.articles : [];
  const output = [];
  for (const article of articles.slice(0, 100)) {
    const url = httpUrl(article?.url || "");
    const title = String(article?.title || "").trim().slice(0, 500);
    const stamp = String(article?.seendate || "").match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$/i);
    if (!url || !title || !stamp) continue;
    const published = Date.UTC(
      Number(stamp[1]), Number(stamp[2]) - 1, Number(stamp[3]),
      Number(stamp[4]), Number(stamp[5]), Number(stamp[6])
    );
    if (!Number.isFinite(published) || published > capturedAt + 5 * 60000 ||
        capturedAt - published > maxAgeHours * 3600000) continue;
    let domain = String(article?.domain || "");
    if (!domain) {
      try { domain = new URL(url).hostname; } catch {}
    }
    domain = domain.toLowerCase().replace(/^www\./, "").slice(0, 120);
    output.push({
      feed_id: "gdelt_global",
      url,
      title,
      snippet: "",
      source: domain || null,
      published_at_ms: published,
      captured_at_ms: capturedAt,
      source_tier: "AGGREGATED",
      category: classifyMacroEvent(title)
    });
  }
  return output;
}


export function toGlobalMacroNewsDbRecord(row) {
  const url = httpUrl(row?.url);
  const feedId = typeof row?.feed_id === "string" ? row.feed_id.trim() : "";
  const title = typeof row?.title === "string" ? row.title.trim() : "";
  const capturedAt = row?.captured_at_ms == null ? NaN : Number(row.captured_at_ms);
  if (!url || !feedId || !title || !Number.isSafeInteger(capturedAt) || capturedAt <= 0) return null;

  const publishedAt = row?.published_at_ms == null ? null : Number(row.published_at_ms);
  return {
    article_id: url,
    feed_id: feedId.slice(0, 120),
    title: title.slice(0, 500),
    source: typeof row?.source === "string" && row.source.trim() ? row.source.trim().slice(0, 120) : null,
    url,
    published_at_ms: Number.isFinite(publishedAt) ? Math.trunc(publishedAt) : null,
    captured_at_ms: capturedAt,
    snippet: typeof row?.snippet === "string" ? row.snippet.slice(0, 1200) : null,
    source_tier: String(row?.source_tier || (PRIMARY.has(feedId) ? "PRIMARY" : "AGGREGATED")).toUpperCase(),
    category: CATEGORIES.has(row?.category) ? row.category : classifyMacroEvent(title)
  };
}


function parseFirstJsonObject(text) {
  const source = String(text || "");
  const start = source.indexOf("{");
  if (start < 0) return null;
  let depth = 0, inString = false, escaped = false;
  for (let i = start; i < source.length; i++) {
    const char = source[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === "\\") escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === "{") depth++;
    else if (char === "}") {
      depth--;
      if (depth === 0) {
        try {
          const value = JSON.parse(source.slice(start, i + 1));
          return value && typeof value === "object" && !Array.isArray(value) ? value : null;
        } catch {
          return null;
        }
      }
    }
  }
  return null;
}

export function decodeAIAnalysisOutput(result) {
  const queue = [
    result?.response,
    result?.choices?.[0]?.message?.content,
    result?.output_text,
    result?.result?.response,
    result?.result?.output_text
  ];
  let raw = "";
  while (queue.length) {
    const candidate = queue.shift();
    if (typeof candidate === "string") {
      if (!raw) raw = candidate;
      const parsed = parseFirstJsonObject(candidate);
      if (parsed) return {analysis: parsed, raw: candidate.slice(0, 5000)};
    } else if (candidate && typeof candidate === "object" && !Array.isArray(candidate)) {
      if (Array.isArray(candidate.events)) {
        let serialized = "";
        try { serialized = JSON.stringify(candidate); } catch {}
        return {analysis: candidate, raw: serialized.slice(0, 5000)};
      }
      for (const key of ["response", "output_text", "content", "text"]) {
        if (candidate[key] !== undefined) queue.push(candidate[key]);
      }
      if (!raw) {
        try { raw = JSON.stringify(candidate); } catch {}
      }
    }
  }
  return {analysis: null, raw: String(raw || "").slice(0, 5000)};
}

export function normalizeAIAnalysis(analysis) {
  if (!analysis || typeof analysis !== "object" || Array.isArray(analysis) ||
      !Array.isArray(analysis.events)) return null;
  const cleanText = (value, max) => {
    if (typeof value !== "string") return "";
    const text = value.trim().replace(/\s+/g, " ");
    if (text.length < 8 || text === "..." || text === "…" || /\|/.test(text)) return "";
    return text.slice(0, max);
  };
  const summary = cleanText(analysis.summary_fa, 800);
  if (!summary) return null;
  const events = [];
  for (const event of analysis.events.slice(0, 4)) {
    if (!event || typeof event !== "object" || Array.isArray(event)) continue;
    const ids = Array.isArray(event.headline_ids)
      ? [...new Set(event.headline_ids.map(Number).filter(x => Number.isInteger(x) && x > 0))]
      : [];
    if (ids.length < 1 || ids.length > 3) continue;
    // Workers AI sometimes returns the seven impact fields directly on the
    // event instead of nesting them under "impacts". Accept both shapes.
    const headline = cleanText(event.headline, 300);
    const reason = cleanText(event.reason_fa, 500);
    if (!reason ||
        !CATEGORIES.has(event.category) || !HORIZONS.has(event.horizon)) continue;
    // The final evidence validator fills an omitted headline from its cited
    // source row, so an absent model-supplied title is not treated as evidence.
    const sourceImpacts = event.impacts && typeof event.impacts === "object" && !Array.isArray(event.impacts)
      ? event.impacts : event;
    const impacts = {};
    let validImpacts = true;
    for (const key of IMPACT_KEYS) {
      if (!DIRECTIONS.has(sourceImpacts[key])) {
        validImpacts = false;
        break;
      }
      impacts[key] = sourceImpacts[key];
    }
    if (!validImpacts) continue;
    events.push({
      headline_ids: ids,
      headline,
      category: event.category,
      horizon: event.horizon,
      impacts,
      reason_fa: reason
    });
  }
  if (analysis.events.length > 0 && events.length === 0) return null;
  const safeList = value => {
    const values = Array.isArray(value) ? value : (typeof value === "string" ? [value] : []);
    return values.filter(x => typeof x === "string").map(x => cleanText(x, 300)).filter(Boolean).slice(0, 4);
  };
  return {
    summary_fa: summary,
    events,
    risks_fa: safeList(analysis.risks_fa),
    missing_evidence_fa: safeList(analysis.missing_evidence_fa)
  };
}

function publisherKey(publisher, sourceUrl) {
  try {
    const host = new URL(sourceUrl).hostname.toLowerCase().replace(/^www\./, "");
    if (host && host !== "news.google.com" && host !== "google.com") {
      if (host === "wsj.com" || host.endsWith(".wsj.com")) return "wsj";
      if (host === "reuters.com" || host.endsWith(".reuters.com")) return "reuters";
      if (host === "apnews.com" || host.endsWith(".apnews.com")) return "associatedpress";
      if (host === "bbc.com" || host.endsWith(".bbc.com") || host === "bbc.co.uk" || host.endsWith(".bbc.co.uk")) return "bbc";
      if (host === "bloomberg.com" || host.endsWith(".bloomberg.com")) return "bloomberg";
      if (host === "ft.com" || host.endsWith(".ft.com")) return "financialtimes";
      return host;
    }
  } catch {}
  const name = String(publisher || "").toLowerCase()
    .replace(/\b(the|news|media|group|network|inc|ltd|co)\b/g, "")
    .replace(/[^a-z0-9]+/g, "");
  if (!name || name === "unknown" || name === "googlenews") return "";
  if (name === "wsj" || name === "wallstreetjournal") return "wsj";
  if (name.startsWith("reuters")) return "reuters";
  if (name === "ap" || name === "associatedpress") return "associatedpress";
  if (name === "bbc" || name === "bbcnews") return "bbc";
  if (name.startsWith("bloomberg")) return "bloomberg";
  if (name === "ft" || name === "financialtimes") return "financialtimes";
  return name;
}

export function validateAIEventAssessments(analysis, headlines) {
  const byId = new Map(headlines.map(row => [Number(row.id), row]));
  const output = [];
  for (const event of (Array.isArray(analysis && analysis.events) ? analysis.events.slice(0, 6) : [])) {
    let ids = Array.isArray(event.headline_ids) ? event.headline_ids :
      (Array.isArray(event.source_headline_ids) ? event.source_headline_ids :
        (event.headline_id !== undefined ? [event.headline_id] : []));
    ids = [...new Set(ids.map(Number).filter(x => Number.isInteger(x) && byId.has(x)))];
    if (!ids.length) continue;
    const sources = ids.map(id => byId.get(id));
    const publishers = new Set(sources.map(x => publisherKey(x.source, x.url)).filter(Boolean));
    const official = sources.some(x => PRIMARY.has(String(x.feed_id || "")));
    const corroborated = publishers.size >= 2;
    const impactsIn = event.impacts || {};
    const conditional = {}, impacts = {};
    for (const key of IMPACT_KEYS) {
      conditional[key] = DIRECTIONS.has(impactsIn[key]) ? impactsIn[key] : "UNCERTAIN";
      impacts[key] = corroborated ? conditional[key] : "UNCERTAIN";
    }
    output.push({
      category: CATEGORIES.has(event.category) ? event.category : "OTHER",
      horizon: HORIZONS.has(event.horizon) ? event.horizon : "UNSPECIFIED",
      headline_ids: ids,
      headline: String(event.headline || sources[0].title).slice(0, 300),
      evidence_status: corroborated ? "MULTI_PUBLISHER_CORROBORATED" : official ? "OFFICIAL_PRIMARY_SOURCE" : "SINGLE_SOURCE_UNCONFIRMED",
      evidence_strength: corroborated ? "HIGHER_BUT_UNCALIBRATED" : official ? "PRIMARY_SOURCE_FACT_ONLY" : "LOW",
      independent_publisher_count: publishers.size,
      sources: sources.map(x => ({feed_id:x.feed_id, publisher:x.source || "unknown", url:x.url, published_at_ms:x.published_at_ms || null})),
      impacts, conditional_impacts: conditional,
      impact_status: "HYPOTHESIS_ONLY_NOT_MARKET_CONFIRMED",
      interpretation_fa: typeof event.reason_fa === "string" ? event.reason_fa.slice(0, 500) : "",
      model_confidence: "NOT_CALIBRATED", probability: null,
      action_gate: "BLOCKED_PENDING_MARKET_AND_PORTFOLIO_CONFIRMATION"
    });
  }
  return output;
}

export function computeReleaseSurprise(actual, consensus, tolerance = 0) {
  const present = value => value !== null && value !== undefined && String(value).trim() !== "";
  const a = Number(actual), e = Number(consensus), t = Number(tolerance);
  if (!present(actual) || !present(consensus) || !present(tolerance) || !Number.isFinite(a) || !Number.isFinite(e) || !Number.isFinite(t) || t < 0) {
    return {status:"NOT_CALCULABLE", direction:"UNKNOWN", difference:null, reason:"ACTUAL_OR_CONSENSUS_MISSING_OR_INVALID"};
  }
  const difference = a - e;
  const direction = Math.abs(difference) <= t ? "IN_LINE" : difference > 0 ? "ABOVE_EXPECTATION" : "BELOW_EXPECTATION";
  return {status:"CALCULATED", direction, difference:Number(difference.toFixed(8)), actual:a, consensus:e,
    tolerance:t, interpretation:"RAW_SURPRISE_ONLY_NO_ASSET_DIRECTION_OR_TRADE_SIGNAL"};
}


const CONTEXT_MAX_AGE = Object.freeze({
  monitorRunMs: 30 * 60_000,
  quoteSnapshotMs: 30 * 60_000,
  newsCaptureMs: 30 * 60_000,
  aiAnalysisMs: 60 * 60_000,
  calendarSyncMs: 12 * 60 * 60_000
});

const MIN_FRESH_QUOTE_COUNT = 3;

function validEpoch(value) {
  const number = typeof value === "string" && !/^\d+$/.test(value)
    ? Date.parse(value) : Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

function ageMs(nowMs, value) {
  const timestamp = validEpoch(value);
  if (timestamp === null || timestamp > nowMs + 5 * 60_000) return null;
  return Math.max(0, nowMs - timestamp);
}

/**
 * Creates one shared, read-only research context for downstream brokers.
 * It intentionally never emits BUY/SELL instructions or calibrated probabilities.
 */
export function buildTradingContextSnapshot({
  asOfMs = Date.now(),
  latestRun = null,
  quoteSnapshot = null,
  latestNews = null,
  latestAiAnalysis = null,
  calendarSync = null,
  upcomingCalendar = [],
  priceAnalysis = null,
  sourceHealth = []
} = {}) {
  if (!Number.isSafeInteger(asOfMs) || asOfMs <= 0 ||
      !Array.isArray(upcomingCalendar)) {
    throw new Error("TRADING_CONTEXT_INPUT_INVALID");
  }

  const runAgeMs = ageMs(asOfMs, latestRun?.started_at_ms);
  const quoteAgeMs = ageMs(asOfMs, quoteSnapshot?.captured_at_ms);
  const newsAgeMs = ageMs(asOfMs, latestNews?.captured_at_ms);
  const aiAgeMs = ageMs(asOfMs, latestAiAnalysis?.analyzed_at_ms);
  const calendarAgeMs = ageMs(asOfMs, calendarSync?.last_success_ms);

  const quoteCount = Math.max(0, Number(quoteSnapshot?.quote_count) || 0);
  const freshQuoteCount = Math.max(0, Number(quoteSnapshot?.fresh_quote_count) || 0);
  const closedQuoteCount = Math.max(0, Number(quoteSnapshot?.closed_quote_count) || 0);
  const expectedQuoteCount = 15;
  const quoteCoverage = quoteCount / expectedQuoteCount;
  const freshQuoteCoverage = freshQuoteCount / expectedQuoteCount;
  const recentNewsCount = Math.max(0, Number(latestNews?.recent_count) || 0);
  const newsArticleCount = Math.max(0, Number(latestNews?.article_count) || 0);
  const aiStatus = String(latestAiAnalysis?.status || "NOT_ANALYZED");
  const monitorStatus = String(latestRun?.status || "NOT_RUN");
  const calendarStatus = String(calendarSync?.error_code ? "PARTIAL" :
    calendarSync?.last_success_ms ? "OK" : "UNAVAILABLE");
  const sourceRows = Array.isArray(sourceHealth) ? sourceHealth : [];
  const recentSourceRows = sourceRows.filter(row => {
    const successAt = validEpoch(row?.last_success_ms);
    return successAt !== null && successAt <= asOfMs &&
      asOfMs - successAt <= 45 * 60_000;
  });
  const freshPrimarySourceCount = recentSourceRows.filter(row =>
    String(row.tier || "").toUpperCase() === "PRIMARY").length;
  const freshAggregatedSourceCount = recentSourceRows.filter(row =>
    String(row.tier || "").toUpperCase() === "AGGREGATED").length;
  const primarySourcesFresh = freshPrimarySourceCount >= 2 &&
    freshAggregatedSourceCount >= 1 && recentSourceRows.length >= 3;

  let aiDocument = null;
  if (aiStatus === "OK" && typeof latestAiAnalysis?.analysis_json === "string") {
    try {
      const parsed = JSON.parse(latestAiAnalysis.analysis_json);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed) &&
          Array.isArray(parsed.events)) {
        aiDocument = parsed;
      }
    } catch {
      aiDocument = null;
    }
  }

  const monitorFresh = runAgeMs !== null && runAgeMs <= CONTEXT_MAX_AGE.monitorRunMs &&
    monitorStatus === "OK";
  const quotesFresh = quoteAgeMs !== null && quoteAgeMs <= CONTEXT_MAX_AGE.quoteSnapshotMs &&
    quoteCoverage >= 0.7 && freshQuoteCount >= MIN_FRESH_QUOTE_COUNT;
  const newsFresh = newsAgeMs !== null && newsAgeMs <= CONTEXT_MAX_AGE.newsCaptureMs &&
    recentNewsCount > 0;
  const aiFresh = aiAgeMs !== null && aiAgeMs <= CONTEXT_MAX_AGE.aiAnalysisMs &&
    aiStatus === "OK" && aiDocument !== null;
  const calendarFresh = calendarAgeMs !== null &&
    calendarAgeMs <= CONTEXT_MAX_AGE.calendarSyncMs;

  const qualityChecks = {
    monitor: monitorFresh,
    quotes: quotesFresh,
    news: newsFresh,
    ai: aiFresh,
    calendar: calendarFresh,
    primary_sources: primarySourcesFresh
  };
  const readyChecks = monitorFresh && quotesFresh && newsFresh && aiFresh && calendarFresh && primarySourcesFresh;
  const market = priceAnalysis && typeof priceAnalysis === "object"
    ? priceAnalysis : {status:"UNCONFIRMED", globalRegime:"UNCONFIRMED", assets:{}};
  const events = aiDocument ? aiDocument.events.slice(0, 6) : [];
  const risks = aiDocument && Array.isArray(aiDocument.risks_fa)
    ? aiDocument.risks_fa.slice(0, 6) : [];
  const missingEvidence = aiDocument && Array.isArray(aiDocument.missing_evidence_fa)
    ? aiDocument.missing_evidence_fa.slice(0, 6) : [];
  const headlines = Array.isArray(latestNews?.rows)
    ? latestNews.rows.slice(0, 20).map(row => ({
      feed_id: String(row.feed_id || ""),
      title: String(row.title || "").slice(0, 300),
      source: String(row.source || "").slice(0, 120),
      url: httpUrl(row.url),
      published_at_ms: validEpoch(row.published_at_ms),
      captured_at_ms: validEpoch(row.captured_at_ms)
    })).filter(row => row.title && row.url)
    : [];

  const calendar = upcomingCalendar.slice(0, 20).map(row => ({
    event_id: String(row.event_id || ""),
    source_id: String(row.source_id || ""),
    event_name: String(row.event_name || "").slice(0, 250),
    event_category: CATEGORIES.has(row.event_category) ? row.event_category : "OTHER",
    country_code: String(row.country_code || ""),
    scheduled_date: String(row.scheduled_date || ""),
    scheduled_at_ms: validEpoch(row.scheduled_at_ms),
    time_zone: String(row.time_zone || ""),
    time_precision: String(row.time_precision || "DATE_ONLY"),
    status: String(row.status || ""),
    captured_at_ms: validEpoch(row.captured_at_ms)
  })).filter(row => row.event_id && row.scheduled_date);

  const aiAgeAtAnalysisMs = ageMs(asOfMs, aiDocument?.as_of);
  const status = readyChecks && market.status === "RESEARCH_CONTEXT_ONLY"
    ? "RESEARCH_CONTEXT_READY" : "DEGRADED";
  return {
    schema_version: 1,
    service: "mofid-cross-asset-watch",
    as_of_ms: asOfMs,
    as_of: new Date(asOfMs).toISOString(),
    status,
    purpose: "SHARED_CROSS_ASSET_RESEARCH_CONTEXT_ONLY",
    freshness: {
      max_age_ms: CONTEXT_MAX_AGE,
      monitor_run_age_ms: runAgeMs,
      monitor_run_status: monitorStatus,
      quote_snapshot_age_ms: quoteAgeMs,
      quote_count: quoteCount,
      fresh_quote_count: freshQuoteCount,
      minimum_fresh_quote_count: MIN_FRESH_QUOTE_COUNT,
      closed_last_quote_count: closedQuoteCount,
      quote_coverage: Number(quoteCoverage.toFixed(4)),
      fresh_quote_coverage: Number(freshQuoteCoverage.toFixed(4)),
      news_capture_age_ms: newsAgeMs,
      recent_news_count: recentNewsCount,
      stored_news_count: newsArticleCount,
      ai_analysis_age_ms: aiAgeMs,
      ai_analysis_status: aiStatus,
      ai_analysis_as_of_age_ms: aiAgeAtAnalysisMs,
      calendar_sync_age_ms: calendarAgeMs,
      calendar_sync_status: calendarStatus,
      quality_checks: qualityChecks
    },
    market_regime: {
      status: String(market.status || "UNCONFIRMED"),
      direction: String(market.globalRegime || "UNCONFIRMED"),
      score: Number.isFinite(Number(market.score)) ? Number(market.score) : null,
      assets: market.assets && typeof market.assets === "object" ? market.assets : {},
      iran_local_market: String(market.iranLocalMarket ||
        "LOCAL_MARKET_CONFIRMATION_REQUIRED"),
      warning: String(market.warning ||
        "Global indicators are research context, not causal forecasts or standalone buy/sell signals.")
    },
    event_analysis: aiDocument ? {
      as_of: String(aiDocument.as_of || ""),
      evidence_scope: String(aiDocument.evidence_scope || ""),
      summary_fa: String(aiDocument.summary_fa || "").slice(0, 1000),
      events,
      risks_fa: risks,
      missing_evidence_fa: missingEvidence,
      calibration_status: "NOT_CALIBRATED",
      model_confidence: "NOT_CALIBRATED",
      probability: null,
      action: "NO_AUTOMATED_TRADE"
    } : null,
    recent_headlines: headlines,
    source_health: sourceRows.slice(0, 30).map(row => ({
      source_id: String(row.source_id || ""),
      source_name: String(row.source_name || "").slice(0, 120),
      tier: String(row.tier || "AGGREGATED"),
      category: String(row.category || "OTHER"),
      last_attempt_ms: validEpoch(row.last_attempt_ms),
      last_success_ms: validEpoch(row.last_success_ms),
      last_item_count: Math.max(0, Number(row.last_item_count) || 0),
      last_accepted_count: Math.max(0, Number(row.last_accepted_count) || 0),
      error_code: row.error_code ? String(row.error_code).slice(0, 100) : null
    })),
    calendar: {
      last_success_ms: validEpoch(calendarSync?.last_success_ms),
      last_event_count: Math.max(0, Number(calendarSync?.last_event_count) || 0),
      error_code: calendarSync?.error_code ? String(calendarSync.error_code).slice(0, 180) : null,
      upcoming_events: calendar
    },
    decision_authority: {
      buy_sell_instruction: null,
      order_authorized: false,
      live_orders_enabled: false,
      probability: null,
      calibration_status: "NOT_CALIBRATED",
      requires_asset_specific_market_confirmation: true,
      requires_portfolio_and_execution_risk_gates: true,
      action_gate: readyChecks
        ? "BLOCKED_PENDING_ASSET_SPECIFIC_MARKET_AND_PORTFOLIO_CONFIRMATION"
        : "BLOCKED_STALE_OR_INCOMPLETE_CENTRAL_CONTEXT"
    }
  };
}
