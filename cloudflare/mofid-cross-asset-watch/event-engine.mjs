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
  ["EQUITIES", /\b(stock markets?|equities|shares|s&p 500|nasdaq|dow jones|equity indexes?|stock exchange|market rally|market selloff)\b|بورس|سهام|شاخص کل|بازار سرمایه/i],
  ["CRYPTO", /\b(bitcoin|crypto|cryptocurrency|ethereum|digital assets|spot etf|stablecoin)\b|بیت.?کوین|رمزارز|دارایی دیجیتال/i]
];
const PRIMARY = new Set(["fed_monetary", "bls_economic_data", "eia_press", "eia_today", "ecb_press", "ecb_stats", "bis_press", "bis_data_releases", "boj_news", "cbi_news"]);
const IMPACT_KEYS = ["gold", "oil", "usd", "risk_assets", "iran_fx", "tehran_equities", "crypto"];
const DIRECTIONS = new Set(["BULLISH", "BEARISH", "NEUTRAL", "UNCERTAIN"]);
const HORIZONS = new Set(["INTRADAY", "DAYS", "WEEKS", "MONTHS", "LONG_TERM", "UNSPECIFIED"]);
const CATEGORIES = new Set(["MONETARY_POLICY", "INFLATION", "GROWTH", "FINANCIAL_STABILITY", "FISCAL_POLICY", "TRADE_POLICY", "GEOPOLITICS", "ENERGY", "COMMODITIES", "FX", "RATES", "EQUITIES", "CRYPTO", "OTHER"]);
const MACRO_RELEVANCE = /\b(econom(?:y|ic|ics)|financial|finance|market|markets|central bank|interest rate|policy rate|inflation|cpi|pce|ppi|gdp|payroll|employment|unemployment|treasury|bond|yield|credit|liquidity|bank|debt|deficit|currency|dollar|euro|yen|yuan|exchange rate|forex|fx|gold|silver|copper|oil|crude|brent|wti|opec|natural gas|energy|commodity|commodities|stock market|equities|shares|equity index|bitcoin|crypto|cryptocurrency|ethereum|etf|tariff|sanction|sanctions|trade war|export control|shipping|strait of hormuz|red sea|iran|israel|ukraine|taiwan|geopolitical|sovereign|default|imf|world bank|bis|ecb|boj|fomc|federal reserve|fed)\b|اقتصاد|اقتصادی|مالی|بازار|بانک مرکزی|نرخ بهره|تورم|شاخص قیمت|اشتغال|بیکاری|تولید ناخالص|اوراق|بازده|اعتبار|نقدینگی|بانک|بدهی|کسری بودجه|ارز|دلار|یورو|نرخ ارز|طلا|نقره|مس|نفت|گاز|انرژی|اوپک|بورس|سهام|شاخص کل|بیت.?کوین|رمزارز|صندوق|تعرفه|تحریم|جنگ|تنگه هرمز|کشتیرانی|صادرات|واردات/i;
const OFF_TOPIC = /\b(athletics|baseball|basketball|football|soccer|nfl|nba|nhl|mlb|hockey|college sports|sports betting|funeral|mortuary|obituary|racing|race results|wedding|celebrity gossip)\b|فوتبال|بسکتبال|والیبال|ورزشی|درگذشت|مراسم خاکسپاری/i;
const NON_MARKET_LITERAL = /\b(silver alert|obituary|funeral|mortuary|missing person|celebrity gossip)\b/i;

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
  // Common entity-name collisions are not financial events (e.g. "Silver Alert"
  // and a person named Brent in an obituary). Reject these before keyword matching.
  if (NON_MARKET_LITERAL.test(text)) return false;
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
      // Search feeds are often topic queries, not event labels. Prefer the
      // headline's actual subject, then its snippet, and use the feed category
      // only when the article text itself cannot be classified.
      category: (() => {
        const titleCategory = classifyMacroEvent(title);
        if (titleCategory !== "OTHER") return titleCategory;
        const snippetCategory = classifyMacroEvent(snippet);
        if (snippetCategory !== "OTHER") return snippetCategory;
        return CATEGORIES.has(metadata.category) ? metadata.category : "OTHER";
      })()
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
    const zoneAliases = new Map([
      ["US-Eastern", "America/New_York"],
      ["US/Eastern", "America/New_York"],
      ["EST5EDT", "America/New_York"]
    ]);
    zone = zoneAliases.get(zone) || zone;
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
      ? [...new Set(event.headline_ids.map(Number).filter(x => Number.isInteger(x) && x > 0))].slice(0, 3)
      : [];
    // The model occasionally cites more than three candidate headlines.
    // Keep a bounded, deterministic subset and let the independent evidence
    // validator decide whether they really corroborate the same event.
    if (ids.length < 1) continue;
    // Workers AI sometimes returns the seven impact fields directly on the
    // event instead of nesting them under "impacts". Accept both shapes.
    const headline = cleanText(event.headline, 300);
    // Workers AI may emit this exact title-cased alias even when prompted for reason_fa.
    // Normalize it once here; downstream validation always receives canonical reason_fa.
    const reason = cleanText(event.reason_fa, 500) ||
      cleanText(event.Persian_reason_fa, 500) ||
      cleanText(event.persian_reason_fa, 500);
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


const EVENT_MATCH_STOPWORDS = new Set([
  "the","and","for","with","from","into","onto","over","under","after","before","amid",
  "this","that","these","those","their","there","here","where","when","what","which",
  "who","why","how","has","have","had","was","were","are","is","be","been","being",
  "will","would","could","should","may","might","can","not","but","also","than","then",
  "while","during","because","about","according","says","said","say","announces","announced",
  "announce","reported","report","reports","update","updates","latest","breaking","new",
  "news","official","press","release","statement","interview","figures","figure","data",
  "today","yesterday","tomorrow","week","month","year","years","daily","monthly",
  "market","markets","economic","economy","financial","global","world","policy","monetary"
]);

function eventTitleTokens(row = {}) {
  let title = clean(String(row.title || "")).toLowerCase();
  title = title
    .replace(/\bunited states\b|\bu\.s\.\b|\bu\.s\b/g, " usa ")
    .replace(/\bfederal reserve\b/g, " fed ")
    .replace(/\beuropean central bank\b/g, " ecb ")
    .replace(/\bbank of japan\b/g, " boj ")
    .replace(/\bcentral bank\b/g, " centralbank ")
    .replace(/\bstrait of hormuz\b/g, " hormuz ");
  const tokens = title.match(/[a-z0-9\u0600-\u06ff]+/g) || [];
  return new Set(tokens.filter(token =>
    token.length >= 3 && !EVENT_MATCH_STOPWORDS.has(token)
  ));
}

export function sameUnderlyingEvent(sources) {
  if (!Array.isArray(sources) || sources.length < 2) return false;
  const anchor = eventTitleTokens(sources[0]);
  if (anchor.size < 2) return false;
  return sources.slice(1).every(row => {
    const other = eventTitleTokens(row);
    if (other.size < 2) return false;
    let shared = 0;
    for (const token of anchor) if (other.has(token)) shared++;
    const denominator = Math.min(anchor.size, other.size);
    return shared >= 2 && denominator > 0 && shared / denominator >= 0.35;
  });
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
    const independentlyPublished = publishers.size >= 2;
    const eventMatched = independentlyPublished && sameUnderlyingEvent(sources);
    const impactsIn = event.impacts || {};
    const conditional = {}, impacts = {};
    for (const key of IMPACT_KEYS) {
      conditional[key] = DIRECTIONS.has(impactsIn[key]) ? impactsIn[key] : "UNCERTAIN";
      impacts[key] = eventMatched ? conditional[key] : "UNCERTAIN";
    }
    output.push({
      category: CATEGORIES.has(event.category) ? event.category : "OTHER",
      horizon: HORIZONS.has(event.horizon) ? event.horizon : "UNSPECIFIED",
      headline_ids: ids,
      headline: String(event.headline || sources[0].title).slice(0, 300),
      evidence_status: eventMatched ? "MULTI_PUBLISHER_CORROBORATED" : independentlyPublished ? "MULTI_PUBLISHER_EVENT_MISMATCH" : official ? "OFFICIAL_PRIMARY_SOURCE" : "SINGLE_SOURCE_UNCONFIRMED",
      evidence_strength: eventMatched ? "HIGHER_BUT_UNCALIBRATED" : official ? "PRIMARY_SOURCE_FACT_ONLY" : "LOW_EVENT_MATCH",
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


function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a,b) => a-b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid-1] + sorted[mid]) / 2;
}

export function buildHistoricalEventStudy({
  headlines = [], dailyBars = [], asOfMs = Date.now(),
  lookbackDays = 365, horizons = [1,3,5,10,20,60,120,252], minimumSampleSize = 20
} = {}) {
  if (!Number.isSafeInteger(asOfMs) || asOfMs <= 0 ||
      !Number.isFinite(lookbackDays) || lookbackDays < 1 ||
      !Number.isSafeInteger(minimumSampleSize) || minimumSampleSize < 2 ||
      !Array.isArray(headlines) || !Array.isArray(dailyBars)) {
    throw new Error("HISTORICAL_EVENT_STUDY_INPUT_INVALID");
  }

  const startMs = asOfMs - lookbackDays * 86400000;
  const rows = headlines.filter(row => {
    const published = Number(row.published_at_ms);
    const captured = Number(row.captured_at_ms);
    return typeof row.title === "string" && row.title.trim() &&
      Number.isFinite(published) && published >= startMs && published <= asOfMs &&
      Number.isFinite(captured) && captured <= asOfMs &&
      typeof row.url === "string" && /^https?:\/\//i.test(row.url);
  }).sort((a,b) => Number(a.published_at_ms)-Number(b.published_at_ms));

  const clusters = [];
  for (const row of rows) {
    const category = classifyMacroEvent(String(row.title || "") + " " + String(row.snippet || ""));
    if (category === "OTHER") continue;
    const publisher = publisherKey(row.source, row.url);
    if (!publisher) continue;
    const publishedAt = Number(row.published_at_ms);
    let match = null;
    for (let i=clusters.length-1;i>=0;i--) {
      const cluster = clusters[i];
      if (cluster.category !== category) continue;
      if (publishedAt - cluster.firstAtMs > 6*3600000) break;
      if (sameUnderlyingEvent([cluster.rows[0],row])) { match=cluster; break; }
    }
    if (match) {
      if (!match.publishers.has(publisher)) {
        match.publishers.add(publisher);
        match.rows.push(row);
      }
    } else {
      clusters.push({
        category, firstAtMs:publishedAt, rows:[row], publishers:new Set([publisher])
      });
    }
  }

  const eligible = clusters.filter(cluster =>
    cluster.publishers.size >= 2 ||
    cluster.rows.some(row => PRIMARY.has(String(row.feed_id || "")))
  );
  const barsBySymbol = new Map();
  for (const row of dailyBars) {
    const time = Number(row.bar_time_ms);
    const close = Number(row.close);
    if (!row.symbol || !Number.isFinite(time) || time > asOfMs ||
        !Number.isFinite(close) || close <= 0) continue;
    if (!barsBySymbol.has(row.symbol)) barsBySymbol.set(row.symbol, []);
    barsBySymbol.get(row.symbol).push({time,close});
  }
  for (const values of barsBySymbol.values()) values.sort((a,b)=>a.time-b.time);

  const groups = new Map();
  const recentEvents = [];
  let observations = 0;
  for (const cluster of eligible) {
    const eventAtMs = Math.min(...cluster.rows.map(row => Number(row.published_at_ms)));
    let symbolCount = 0;
    for (const [symbol,bars] of barsBySymbol) {
      let baseIndex = -1;
      // Yahoo daily timestamps mark the start of the daily interval (midnight
      // in the instrument's timezone), not the time its close became known.
      // Treat the close as available only after a full 24-hour bar interval;
      // this deliberately lags markets that close earlier and prevents same-day
      // close data from leaking into an intraday event study.
      for (let i=0;i<bars.length;i++) {
        const closeAvailableAtMs=bars[i].time+86400000;
        if (closeAvailableAtMs > eventAtMs) break;
        baseIndex=i;
      }
      if (baseIndex < 0) continue;
      const base = bars[baseIndex];
      for (const horizon of horizons) {
        if (!Number.isSafeInteger(horizon) || horizon < 1) continue;
        const future = bars[baseIndex+horizon];
        if (!future) continue;
        const returnBps = (future.close/base.close-1)*10000;
        const key = [cluster.category,symbol,horizon].join("|");
        if (!groups.has(key)) groups.set(key,{
          category:cluster.category,symbol,horizon_sessions:horizon,
          returns:[],corroborated_event_count:0,primary_only_event_count:0
        });
        const group=groups.get(key);
        group.returns.push(returnBps);
        if (cluster.publishers.size>=2) group.corroborated_event_count++;
        else group.primary_only_event_count++;
        observations++;
        symbolCount++;
      }
    }
    recentEvents.push({
      category:cluster.category,
      event_at_ms:eventAtMs,
      headline:String(cluster.rows[0]?.title||"").slice(0,220),
      publisher_count:cluster.publishers.size,
      evidence_status:cluster.publishers.size>=2?"MULTI_PUBLISHER_MATCHED":"PRIMARY_SOURCE_ONLY",
      market_symbols_with_returns:symbolCount
    });
  }

  const summaries=[...groups.values()].map(group=>{
    const values=group.returns;
    const sorted=[...values].sort((a,b)=>a-b);
    const mean=values.length?values.reduce((sum,value)=>sum+value,0)/values.length:null;
    const positive=values.filter(value=>value>0).length;
    return {
      category:group.category,
      symbol:group.symbol,
      horizon_sessions:group.horizon_sessions,
      sample_count:values.length,
      mean_return_bps:mean===null?null:Number(mean.toFixed(2)),
      median_return_bps:median(values)===null?null:Number(median(values).toFixed(2)),
      positive_rate_pct:values.length?Number((positive/values.length*100).toFixed(1)):null,
      p25_return_bps:sorted.length?Number(sorted[Math.floor((sorted.length-1)*0.25)].toFixed(2)):null,
      p75_return_bps:sorted.length?Number(sorted[Math.floor((sorted.length-1)*0.75)].toFixed(2)):null,
      corroborated_event_count:group.corroborated_event_count,
      primary_only_event_count:group.primary_only_event_count,
      sample_status:values.length>=minimumSampleSize?"DESCRIPTIVE_ONLY":"INSUFFICIENT_SAMPLE"
    };
  }).sort((a,b)=>b.sample_count-a.sample_count).slice(0,60);

  const strongGroups=summaries.filter(group=>group.sample_count>=minimumSampleSize).length;
  return {
    schema_version:1,
    service:"mofid-cross-asset-watch",
    generated_at_ms:asOfMs,
    status:strongGroups>0?"DESCRIPTIVE_READY":"INSUFFICIENT_SAMPLE",
    lookback_days:lookbackDays,
    headline_count:rows.length,
    eligible_event_count:eligible.length,
    independently_corroborated_event_count:eligible.filter(x=>x.publishers.size>=2).length,
    market_observation_count:observations,
    minimum_sample_size:minimumSampleSize,
    groups:summaries,
    recent_events:recentEvents.sort((a,b)=>b.event_at_ms-a.event_at_ms).slice(0,8),
    forecast_authorized:false,
    trade_authority:false,
    caveats:[
      "Historical associations are descriptive, not causal forecasts.",
      "An event is measured only against market bars available after its publication timestamp.",
      "Groups below the minimum sample size are not suitable for trading decisions.",
      "Current historical news coverage is shorter than the full price-history window."
    ]
  };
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



export function classifyQuoteFreshness({
  marketState = "UNKNOWN", quoteTimeMs, nowMs = Date.now()
} = {}) {
  const quoteAt=Number(quoteTimeMs), now=Number(nowMs);
  if (!Number.isFinite(now) || now <= 0 || !Number.isFinite(quoteAt) ||
      quoteAt <= 0 || quoteAt > now + 5*60_000) return "STALE";
  const age=Math.max(0,now-quoteAt);
  const state=String(marketState||"UNKNOWN").toUpperCase();
  if (["REGULAR","PRE","POST"].includes(state)) {
    return age <= 90*60_000 ? "FRESH" : "STALE";
  }
  if (state === "UNKNOWN" && age <= 30*60_000) return "FRESH";
  return age <= 4*86400000 ? "CLOSED_LAST_QUOTE" : "STALE";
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
  sourceHealth = [],
  historicalEventStudy = null,
  localMarketReferences = null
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
  const freshPrimaryRows = recentSourceRows.filter(row =>
    String(row.tier || "").toUpperCase() === "PRIMARY");
  const freshPrimarySourceCount = freshPrimaryRows.length;
  const freshAggregatedSourceCount = recentSourceRows.filter(row =>
    String(row.tier || "").toUpperCase() === "AGGREGATED").length;
  const primaryPublisherKey = row => {
    const id=String(row?.source_id||"").toLowerCase();
    const name=String(row?.source_name||"").toLowerCase();
    const identity=id+" "+name;
    if (id.startsWith("ecb_") || /european central bank/.test(name)) return "ecb";
    if (id.startsWith("eia_") || /energy information administration/.test(name)) return "eia";
    if (id.startsWith("bis_") || /bank for international settlements/.test(name)) return "bis";
    if (id.startsWith("fed_") || id.startsWith("federal_reserve") || /federal reserve/.test(name)) return "fed";
    if (id.startsWith("bls_") || id.startsWith("bureau_of_labor") || /bureau of labor statistics/.test(name)) return "bls";
    if (id.startsWith("boj_") || id.startsWith("bank_of_japan") || /bank of japan/.test(name)) return "boj";
    if (id.startsWith("cbi_") || id.startsWith("central_bank_of_iran") || /central bank of iran|بانک مرکزی ایران/.test(name)) return "cbi";
    return id || identity.trim();
  };
  const freshPrimaryPublisherCount = new Set(
    freshPrimaryRows.map(primaryPublisherKey).filter(Boolean)
  ).size;
  // Aggregators discover leads; they are not required when independent official sources are healthy.
  const primarySourcesFresh = freshPrimaryPublisherCount >= 2;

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
  // AI is a supplemental interpretation layer, not a prerequisite for sharing
  // verified primary-source news, market quotes, calendars or observed regime data.
  // Keep quality_checks.ai visible; downstream consumers can show headlines and
  // calendars while explicitly reporting that event interpretation is unavailable.
  const readyChecks = monitorFresh && quotesFresh && newsFresh && calendarFresh && primarySourcesFresh;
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

  const todayUtc = new Date(asOfMs).toISOString().slice(0,10);
  const calendar = upcomingCalendar.filter(row => {
    const scheduledAt=validEpoch(row?.scheduled_at_ms);
    if (scheduledAt !== null) return scheduledAt > asOfMs;
    const date=String(row?.scheduled_date||"");
    return /^\d{4}-\d{2}-\d{2}$/.test(date) && date >= todayUtc;
  }).slice(0,20).map(row => ({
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

  const studySource = historicalEventStudy && typeof historicalEventStudy === "object"
    ? historicalEventStudy : null;
  const studyAt = validEpoch(studySource?.generated_at_ms);
  const safeHistoricalStudy = studySource && studySource.schema_version === 1 &&
    studyAt !== null && studyAt <= asOfMs + 5*60_000 ? {
      schema_version:1,
      status:String(studySource.status||"INSUFFICIENT_SAMPLE").slice(0,40),
      generated_at_ms:studyAt,
      age_ms:Math.max(0,asOfMs-studyAt),
      lookback_days:Math.max(0,Number(studySource.lookback_days)||0),
      headline_count:Math.max(0,Number(studySource.headline_count)||0),
      eligible_event_count:Math.max(0,Number(studySource.eligible_event_count)||0),
      independently_corroborated_event_count:Math.max(0,Number(studySource.independently_corroborated_event_count)||0),
      market_observation_count:Math.max(0,Number(studySource.market_observation_count)||0),
      minimum_sample_size:Math.max(2,Number(studySource.minimum_sample_size)||20),
      groups:(Array.isArray(studySource.groups)?studySource.groups:[]).slice(0,40).map(group=>({
        category:String(group.category||"OTHER").slice(0,40),
        symbol:String(group.symbol||"").slice(0,40),
        horizon_sessions:Math.max(1,Number(group.horizon_sessions)||1),
        sample_count:Math.max(0,Number(group.sample_count)||0),
        mean_return_bps:group.mean_return_bps!=null&&Number.isFinite(Number(group.mean_return_bps))?Number(group.mean_return_bps):null,
        median_return_bps:group.median_return_bps!=null&&Number.isFinite(Number(group.median_return_bps))?Number(group.median_return_bps):null,
        positive_rate_pct:group.positive_rate_pct!=null&&Number.isFinite(Number(group.positive_rate_pct))?Number(group.positive_rate_pct):null,
        p25_return_bps:group.p25_return_bps!=null&&Number.isFinite(Number(group.p25_return_bps))?Number(group.p25_return_bps):null,
        p75_return_bps:group.p75_return_bps!=null&&Number.isFinite(Number(group.p75_return_bps))?Number(group.p75_return_bps):null,
        corroborated_event_count:Math.max(0,Number(group.corroborated_event_count)||0),
        primary_only_event_count:Math.max(0,Number(group.primary_only_event_count)||0),
        sample_status:String(group.sample_status||"INSUFFICIENT_SAMPLE").slice(0,40)
      })),
      recent_events:(Array.isArray(studySource.recent_events)?studySource.recent_events:[]).slice(0,8).map(event=>({
        category:String(event.category||"OTHER").slice(0,40),
        event_at_ms:validEpoch(event.event_at_ms),
        headline:String(event.headline||"").slice(0,220),
        publisher_count:Math.max(0,Number(event.publisher_count)||0),
        evidence_status:String(event.evidence_status||"UNCONFIRMED").slice(0,40),
        market_symbols_with_returns:Math.max(0,Number(event.market_symbols_with_returns)||0)
      })),
      forecast_authorized:false,
      trade_authority:false
    } : null;


  const localSource = localMarketReferences && typeof localMarketReferences === "object"
    ? localMarketReferences : {};
  const safePositive = value => {
    const number = Number(value);
    return Number.isFinite(number) && number > 0 ? number : null;
  };
  const safeLocalRows = (rows, mapper, limit = 8) =>
    (Array.isArray(rows) ? rows : []).slice(0, limit)
      .filter(row => row && typeof row === "object" && !Array.isArray(row))
      .map(mapper).filter(Boolean);
  const localStatus = ["READY","PARTIAL","STALE","UNAVAILABLE"].includes(localSource.status)
    ? localSource.status : "UNAVAILABLE";
  const safeLocalMarketReferences = {
    provider: "Arzbin",
    status: localStatus,
    captured_at_ms: validEpoch(localSource.captured_at_ms),
    age_ms: validEpoch(localSource.captured_at_ms) === null
      ? null : Math.max(0, Number(localSource.age_ms) || 0),
    indicative_only: true,
    affects_trade_direction: false,
    fiat: safeLocalRows(localSource.fiat, row => {
      const code=String(row.code||"").slice(0,12);
      const buy=safePositive(row.buy_toman), sell=safePositive(row.sell_toman);
      const canonicalUrl=httpUrl(row.canonical_url);
      return code && (buy || sell) && canonicalUrl ? {
        code,name:String(row.name||"").slice(0,100),
        buy_toman:buy,sell_toman:sell,
        change:String(row.change||"").slice(0,20),
        canonical_url:canonicalUrl
      } : null;
    }),
    gold: safeLocalRows(localSource.gold, row => {
      const code=String(row.code||"").slice(0,20);
      const buy=safePositive(row.buy_toman), sell=safePositive(row.sell_toman);
      const canonicalUrl=httpUrl(row.canonical_url);
      return code && (buy || sell) && canonicalUrl ? {
        code,name:String(row.name||"").slice(0,100),
        category:String(row.category||"").slice(0,20),
        buy_toman:buy,sell_toman:sell,
        change:String(row.change||"").slice(0,20),
        canonical_url:canonicalUrl
      } : null;
    }),
    crypto: safeLocalRows(localSource.crypto, row => {
      const code=String(row.code||"").slice(0,12);
      const toman=safePositive(row.toman_price), usd=safePositive(row.usd_price);
      const canonicalUrl=httpUrl(row.canonical_url);
      return code && (toman || usd) && canonicalUrl ? {
        code,name:String(row.name||"").slice(0,80),
        toman_price:toman,usd_price:usd,
        change_24h_pct:Number.isFinite(Number(row.change_24h_pct))?Number(row.change_24h_pct):null,
        change_7d_pct:Number.isFinite(Number(row.change_7d_pct))?Number(row.change_7d_pct):null,
        is_stale:row.is_stale===true,
        updated_at:String(row.updated_at||"").slice(0,40),
        canonical_url:canonicalUrl
      } : null;
    })
  };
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
      fresh_primary_source_count: freshPrimarySourceCount,
      fresh_primary_publisher_count: freshPrimaryPublisherCount,
      fresh_aggregated_source_count: freshAggregatedSourceCount,
      successful_source_count: recentSourceRows.length,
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
    historical_event_study: safeHistoricalStudy,
    recent_headlines: headlines,
    local_market_references: safeLocalMarketReferences,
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
