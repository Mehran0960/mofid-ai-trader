import assert from "node:assert/strict";
import { classifyMacroEvent, isRelevantMacroArticle, parseFeedXml, parseBlsIcsEvents, parseFomcCalendarHtml, parseFedBoardCalendarHtml, parseBeaScheduleHtml, parseGdeltArticles, validateAIEventAssessments, computeReleaseSurprise, toGlobalMacroNewsDbRecord, decodeAIAnalysisOutput, normalizeAIAnalysis, buildTradingContextSnapshot, buildHistoricalEventStudy, classifyQuoteFreshness } from "../cloudflare/mofid-cross-asset-watch/event-engine.mjs";
const now = Date.parse("2026-12-08T18:00:00Z");

{
  assert.equal(isRelevantMacroArticle({feed_id:"global_macro",source_tier:"AGGREGATED",title:"Central bank signals interest-rate policy shift",snippet:"Markets reprice government bond yields."}),true);
  assert.equal(isRelevantMacroArticle({feed_id:"global_macro",source_tier:"AGGREGATED",title:"College football team wins regional final",snippet:"Late touchdown decides the game."}),false);
  assert.equal(isRelevantMacroArticle({feed_id:"fed_monetary",source_tier:"PRIMARY",title:"Federal Reserve announces policy decision"}),true);
  assert.equal(isRelevantMacroArticle({feed_id:"global_macro",source_tier:"AGGREGATED",title:"Silver Alert issued for missing 70-year-old",snippet:"Police search continues."}),false);
  assert.equal(isRelevantMacroArticle({feed_id:"commodities",source_tier:"AGGREGATED",title:"Harold Brent Sykes Obituary",snippet:"Funeral notice."}),false);
  assert.equal(classifyMacroEvent("Bank stress and a sovereign debt crisis"),"FINANCIAL_STABILITY");
  assert.equal(classifyMacroEvent("New import tariffs and export controls"),"TRADE_POLICY");
}

{ const rss = '<rss><channel><item><title>Fed announces policy decision</title><link>https://www.federalreserve.gov/newsevents/test.htm</link><pubDate>Tue, 08 Dec 2026 17:00:00 GMT</pubDate><description><![CDATA[Policy statement]]></description></item></channel></rss>'; const rows = parseFeedXml(rss,{id:"fed_monetary",publisher:"Federal Reserve",tier:"PRIMARY",category:"MONETARY_POLICY"},now); assert.equal(rows.length,1); assert.equal(rows[0].snippet,"Policy statement"); assert.equal(rows[0].source,"Federal Reserve"); assert.equal(classifyMacroEvent("OPEC oil supply decision"),"ENERGY"); }
{ const atom = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Oil supply disruption</title><link href="https://eia.gov/test" rel="alternate"/><updated>2026-12-08T17:30:00Z</updated><summary>Energy supply update</summary></entry></feed>'; const rows = parseFeedXml(atom,{id:"eia_today",publisher:"EIA",tier:"PRIMARY"},now); assert.equal(rows.length,1); assert.equal(rows[0].url,"https://eia.gov/test"); }
{
  const rss = '<rss><channel><item><title>Asian stock markets slump after technology selloff</title><link>https://news.example/asia-stocks</link><pubDate>Tue, 08 Dec 2026 17:00:00 GMT</pubDate><description>Regional equity indexes fall.</description></item><item><title>OPEC oil supply decision lifts crude prices</title><link>https://news.example/opec-oil</link><pubDate>Tue, 08 Dec 2026 17:10:00 GMT</pubDate><description>Energy markets react.</description></item></channel></rss>';
  const rows = parseFeedXml(rss,{id:"geopolitics",publisher:"News search",tier:"AGGREGATED",category:"GEOPOLITICS"},now);
  assert.equal(rows.length,2);
  assert.equal(rows.find(x=>x.url.endsWith("asia-stocks")).category,"EQUITIES");
  assert.equal(rows.find(x=>x.url.endsWith("opec-oil")).category,"ENERGY");
}
{ const ics = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:cpi-dec-2026\nDTSTART;TZID=America/New_York:20261210T083000\nSUMMARY:Consumer Price Index for November 2026\nEND:VEVENT\nBEGIN:VEVENT\nUID:holiday-dec-2026\nDTSTART;VALUE=DATE:20261225\nSUMMARY:Christmas Day\nEND:VEVENT\nEND:VCALENDAR"; const rows = parseBlsIcsEvents(ics,now); const utcRows=parseBlsIcsEvents("BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20261214T140000Z\nSUMMARY:Fed event UTC\nEND:VEVENT\nEND:VCALENDAR",now); assert.equal(utcRows[0].time_zone,"UTC"); assert.equal(utcRows[0].scheduled_at_ms,Date.parse("2026-12-14T14:00:00Z")); assert.equal(rows.length,2); const cpi=rows.find(x=>x.event_name.startsWith("Consumer Price")); assert.equal(cpi.scheduled_at_ms,Date.parse("2026-12-10T13:30:00Z")); assert.equal(cpi.time_precision,"MINUTE"); const holiday=rows.find(x=>x.event_name==="Christmas Day"); assert.equal(holiday.scheduled_at_ms,null); }
{ const html = "<h3>2026 FOMC Meetings</h3><p>January 27-28 Statement</p><p>December 8-9* Statement</p><h3>2025 FOMC Meetings</h3><p>December 9-10* Statement</p>"; const rows=parseFomcCalendarHtml(html,now); assert.equal(rows.length,1); assert.equal(rows[0].scheduled_date,"2026-12-09"); assert.equal(rows[0].scheduled_at_ms,null); }
{ const html = '<table><tr><td>December 10 8:30 AM</td><td>News</td><td><a href="/news/2026/pce">Personal Income and Outlays</a></td></tr></table>'; const rows=parseBeaScheduleHtml(html,now); assert.equal(rows.length,1); assert.equal(rows[0].scheduled_at_ms,Date.parse("2026-12-10T13:30:00Z")); assert.equal(rows[0].source_url,"https://www.bea.gov/news/2026/pce"); }
{ const rows=[{id:1,feed_id:"geopolitics",source:"The Wall Street Journal",url:"https://wsj.com/a",title:"Military deployment"},{id:2,feed_id:"geopolitics",source:"The Wall Street Journal",url:"https://wsj.com/b",title:"Follow-up"}]; const one=validateAIEventAssessments({events:[{headline_ids:[1,2],category:"GEOPOLITICS",impacts:{oil:"BULLISH"}}]},rows); assert.equal(one[0].evidence_status,"SINGLE_SOURCE_UNCONFIRMED"); assert.equal(one[0].impacts.oil,"UNCERTAIN"); assert.equal(one[0].probability,null); }
{ const rows=[{id:1,feed_id:"geopolitics",source:"WSJ",url:"https://wsj.com/a",title:"Strait of Hormuz military deployment"},{id:2,feed_id:"global_macro",source:"Reuters",url:"https://reuters.com/b",title:"Military deployment near Strait of Hormuz confirmed"}]; const two=validateAIEventAssessments({events:[{headline_ids:[1,2],category:"GEOPOLITICS",impacts:{oil:"BULLISH"}}]},rows); assert.equal(two[0].evidence_status,"MULTI_PUBLISHER_CORROBORATED"); assert.equal(two[0].impacts.oil,"BULLISH"); }
{ const unrelated=[{id:1,feed_id:"boj_news",source:"Bank of Japan",url:"https://boj.or.jp/a",title:"Basic Figures on Fails (November)"},{id:2,feed_id:"ecb_press",source:"European Central Bank",url:"https://ecb.europa.eu/b",title:"Frank Elderson interview with Milano Finanza"}]; const mismatch=validateAIEventAssessments({events:[{headline_ids:[1,2],category:"MONETARY_POLICY",impacts:{usd:"BULLISH"}}]},unrelated); assert.equal(mismatch[0].evidence_status,"MULTI_PUBLISHER_EVENT_MISMATCH"); assert.equal(mismatch[0].impacts.usd,"UNCERTAIN"); }
{ const official=validateAIEventAssessments({events:[{headline_ids:[1],category:"MONETARY_POLICY",impacts:{usd:"BEARISH"}}]},[{id:1,feed_id:"fed_monetary",source:"Federal Reserve",url:"https://federalreserve.gov/a",title:"FOMC statement"}]); assert.equal(official[0].evidence_status,"OFFICIAL_PRIMARY_SOURCE"); assert.equal(official[0].impacts.usd,"UNCERTAIN"); }
{ const s=computeReleaseSurprise(3.2,3.0,0.05); assert.equal(s.direction,"ABOVE_EXPECTATION"); assert.equal(s.difference,0.2); assert.equal(computeReleaseSurprise(2.0,null).status,"NOT_CALCULABLE"); }

{
  const html = "<h2>Calendar December 2026</h2><h3>FOMC Meetings</h3><h4>Time:</h4><p>2:00 p.m. FOMC Minutes Meeting of December 8-9 30</p><p>2:30 p.m. FOMC Press Conference 9</p><p>2:00 p.m. FOMC Meeting Two-day meeting, December 8 - 9 Press Conference 9</p><h3>Board Meetings</h3>";
  const rows = parseFedBoardCalendarHtml(html, now);
  assert.equal(rows.length, 2);
  const decision = rows.find(x => x.event_name.includes("decision"));
  const press = rows.find(x => x.event_name.includes("press conference"));
  assert.equal(decision.scheduled_date, "2026-12-09");
  assert.equal(decision.scheduled_at_ms, Date.parse("2026-12-09T19:00:00Z"));
  assert.equal(press.scheduled_at_ms, Date.parse("2026-12-09T19:30:00Z"));
  assert.equal(decision.time_zone, "America/New_York");
}


{
  const payload = {articles:[
    {url:"https://reuters.com/world/2026/12/08/test",title:"Iran-related geopolitical event",domain:"reuters.com",seendate:"20261208T175500Z"},
    {url:"https://example.com/old",title:"Old oil news",domain:"example.com",seendate:"20261207T160000Z"},
    {url:"javascript:alert(1)",title:"Unsafe link",domain:"bad.example",seendate:"20261208T175500Z"},
    {url:"https://example.com/no-date",title:"Missing date",domain:"example.com"}
  ]};
  const rows = parseGdeltArticles(payload, now, 24);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].feed_id, "gdelt_global");
  assert.equal(rows[0].source, "reuters.com");
  assert.equal(rows[0].category, "GEOPOLITICS");
  assert.equal(rows[0].published_at_ms, Date.parse("2026-12-08T17:55:00Z"));
}
{
  const rows = [
    {id:1,source:"The Wall Street Journal",url:"https://news.google.com/rss/articles/one",title:"A"},
    {id:2,source:"WSJ",url:"https://news.google.com/rss/articles/two",title:"B"}
  ];
  const checked = validateAIEventAssessments({events:[{headline_ids:[1,2],category:"GEOPOLITICS",impacts:{oil:"BULLISH"}}]},rows);
  assert.equal(checked[0].evidence_status,"SINGLE_SOURCE_UNCONFIRMED");
  assert.equal(checked[0].impacts.oil,"UNCERTAIN");
  const crossLinkRows = [
    {id:1,source:"WSJ",url:"https://news.google.com/rss/articles/one",title:"A"},
    {id:2,source:"Wall Street Journal",url:"https://www.wsj.com/articles/two",title:"B"}
  ];
  const crossLink = validateAIEventAssessments({events:[{headline_ids:[1,2],category:"GEOPOLITICS",impacts:{oil:"BULLISH"}}]},crossLinkRows);
  assert.equal(crossLink[0].independent_publisher_count,1);
  assert.equal(crossLink[0].impacts.oil,"UNCERTAIN");
}


{
  const rss = parseFeedXml(
    '<rss><channel><item><title>Fed policy update</title><link>https://www.federalreserve.gov/newsevents/test.htm</link><pubDate>Tue, 08 Dec 2026 17:00:00 GMT</pubDate><description>Policy statement</description></item></channel></rss>',
    {id:"fed_monetary",publisher:"Federal Reserve",tier:"PRIMARY"},
    now
  )[0];
  const rssRecord = toGlobalMacroNewsDbRecord(rss);
  assert.equal(rssRecord.article_id, rss.url);
  assert.equal(rssRecord.feed_id, "fed_monetary");
  assert.equal(rssRecord.title, "Fed policy update");
  assert.equal(rssRecord.published_at_ms, Date.parse("2026-12-08T17:00:00Z"));
  assert.equal(rssRecord.captured_at_ms, now);
  assert.ok(Object.values(rssRecord).every(value => value !== undefined));

  const gdelt = parseGdeltArticles({articles:[{
    url:"https://reuters.com/world/2026/12/08/test",
    title:"Iran-related geopolitical event",
    domain:"reuters.com",
    seendate:"20261208T175500Z"
  }]}, now, 24)[0];
  const gdeltRecord = toGlobalMacroNewsDbRecord(gdelt);
  assert.equal(gdeltRecord.article_id, gdelt.url);
  assert.equal(gdeltRecord.feed_id, "gdelt_global");
  assert.equal(gdeltRecord.published_at_ms, Date.parse("2026-12-08T17:55:00Z"));
  assert.ok(Object.values(gdeltRecord).every(value => value !== undefined));

  const optionalFields = toGlobalMacroNewsDbRecord({
    ...rss, source:null, published_at_ms:null, snippet:undefined
  });
  assert.equal(optionalFields.source, null);
  assert.equal(optionalFields.published_at_ms, null);
  assert.equal(optionalFields.snippet, null);
  assert.ok(Object.values(optionalFields).every(value => value !== undefined));
  assert.equal(toGlobalMacroNewsDbRecord({link:"https://example.com",id:"feed",title:"bad",captured:now}), null);
  assert.equal(toGlobalMacroNewsDbRecord({...rss,url:"not-a-url"}), null);
}


{
  const valid = {
    summary_fa:"شواهد فعلی برای یک جمع‌بندی محدود و محتاطانه کافی است.",
    events:[{
      headline_ids:[1,2],
      headline:"Federal Reserve announces \"policy decision\" (with a JSON-escaped quotation)",
      category:"MONETARY_POLICY",
      horizon:"DAYS",
      impacts:{
        gold:"UNCERTAIN",oil:"UNCERTAIN",usd:"UNCERTAIN",
        risk_assets:"UNCERTAIN",iran_fx:"UNCERTAIN",
        tehran_equities:"UNCERTAIN",crypto:"UNCERTAIN"
      },
      reason_fa:"این دو منبع به یک اعلامیه رسمی واحد اشاره می‌کنند؛ واکنش بازار هنوز تأیید نشده است."
    }],
    risks_fa:["واکنش قیمت بازار هنوز تأیید نشده است."],
    missing_evidence_fa:["قیمت لحظه‌ای و اجماع پیش از رویداد"]
  };
  const encoded = JSON.stringify(valid);
  const decoded = decodeAIAnalysisOutput({response:{response:"prefix "+encoded+" suffix"}});
  assert.equal(decoded.analysis.events.length,1);
  assert.equal(normalizeAIAnalysis(decoded.analysis).events.length,1);
  for (const horizon of ["INTRADAY","DAYS","WEEKS","MONTHS","LONG_TERM"]) {
    const normalized=normalizeAIAnalysis({...valid,events:[{...valid.events[0],horizon}]});
    assert.equal(normalized?.events[0]?.horizon,horizon);
  }

  const manyHeadlineIds = normalizeAIAnalysis({
    ...valid,
    events:[{...valid.events[0],headline_ids:[3,4,9,10,12,4,-1,"bad"]}]
  });
  assert.ok(manyHeadlineIds);
  assert.deepEqual(manyHeadlineIds.events[0].headline_ids,[3,4,9]);

  const malformed = decodeAIAnalysisOutput({response:encoded.slice(0,-5)});
  assert.equal(malformed.analysis,null);

  const echoedSchema = normalizeAIAnalysis({
    ...valid,
    events:[{...valid.events[0],headline_ids:[1,2,3,4],category:"MONETARY_POLICY|GROWTH"}]
  });
  assert.equal(echoedSchema,null);

  const placeholder = normalizeAIAnalysis({
    ...valid,
    events:[{...valid.events[0],headline:"...",reason_fa:"..."}]
  });
  assert.equal(placeholder,null);

  // Cloudflare Workers AI's deployed model may emit impact keys at the
  // event root and singular strings for risks/missing-evidence.
  const workerAiShape = {
    summary_fa:"Limited evidence for market-moving events; further evidence is required.",
    events:[{
      headline_ids:[1,2],
      category:"MONETARY_POLICY",
      horizon:"UNSPECIFIED",
      gold:"NEUTRAL",
      oil:"NEUTRAL",
      usd:"BEARISH",
      risk_assets:"BEARISH",
      iran_fx:"NEUTRAL",
      tehran_equities:"NEUTRAL",
      crypto:"NEUTRAL",
      reason_fa:"دو منبع به احتمال تغییر سیاست پولی اشاره دارند؛ واکنش بازار هنوز تأیید نشده است."
    }],
    risks_fa:"Potential rate hike and inflation impact on commodities and currencies.",
    missing_evidence_fa:"Clear evidence for equities, crypto, and geopolitics."
  };
  const workerAiNormalized=normalizeAIAnalysis(workerAiShape);
  assert.ok(workerAiNormalized);
  assert.equal(workerAiNormalized.events.length,1);
  assert.equal(workerAiNormalized.events[0].headline,"");
  assert.equal(workerAiNormalized.events[0].impacts.usd,"BEARISH");
  assert.deepEqual(workerAiNormalized.risks_fa,["Potential rate hike and inflation impact on commodities and currencies."]);
  assert.deepEqual(workerAiNormalized.missing_evidence_fa,["Clear evidence for equities, crypto, and geopolitics."]);

  const invalidWorkerAiShape=normalizeAIAnalysis({
    ...workerAiShape,
    events:[{...workerAiShape.events[0],crypto:"UNKNOWN"}]
  });
  assert.equal(invalidWorkerAiShape,null);

  // Reproduced live Workers AI output: flattened impacts and title-cased Persian_reason_fa.
  const liveWorkersAiShape = {
    summary_fa:"رویدادهای ژئوپلیتیک نیازمند تأیید بیشتر هستند.",
    events:[{
      headline_ids:[1,2],
      headline:"Russia-Ukraine holiday ceasefire proposal",
      category:"GEOPOLITICS",
      horizon:"MONTHS",
      gold:"UNCERTAIN",
      oil:"BEARISH",
      usd:"UNCERTAIN",
      risk_assets:"UNCERTAIN",
      iran_fx:"UNCERTAIN",
      tehran_equities:"UNCERTAIN",
      crypto:"UNCERTAIN",
      Persian_reason_fa:"دو منبع مستقل به پیشنهاد آتش‌بس اشاره دارند؛ اثر بازار هنوز باید تأیید شود."
    }],
    risks_fa:"ریسک تغییر سریع وضعیت سیاسی.",
    missing_evidence_fa:"دادهٔ قیمت و واکنش واقعی بازار."
  };
  const liveNormalized = normalizeAIAnalysis(liveWorkersAiShape);
  assert.ok(liveNormalized);
  assert.equal(liveNormalized.events.length,1);
  assert.equal(liveNormalized.events[0].reason_fa,liveWorkersAiShape.events[0].Persian_reason_fa);
  assert.equal(liveNormalized.events[0].impacts.oil,"BEARISH");

  const noEvents = normalizeAIAnalysis({
    summary_fa:"در داده‌های فعلی رویداد قابل اتکایی تأیید نشد.",
    events:[],risks_fa:[],missing_evidence_fa:["شاهد مستقل کافی وجود ندارد."]
  });
  assert.deepEqual(noEvents.events,[]);
}

console.log("event-engine tests: 14 groups passed");
{
  const now = Date.parse("2026-12-10T03:15:00.000Z");
  const context = buildTradingContextSnapshot({
    asOfMs: now,
    latestRun: {started_at_ms:now-60_000,status:"OK"},
    quoteSnapshot: {captured_at_ms:now-60_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews: {
      captured_at_ms:now-60_000,article_count:775,recent_count:24,
      rows:[{feed_id:"fed_monetary",title:"Fed statement",source:"Federal Reserve",
        url:"https://www.federalreserve.gov/example",published_at_ms:now-120_000,captured_at_ms:now-60_000}]
    },
    latestAiAnalysis: {
      analyzed_at_ms:now-30_000,status:"OK",
      analysis_json:JSON.stringify({
        as_of:new Date(now-30_000).toISOString(),
        evidence_scope:"HEADLINES_SNIPPETS_AND_MARKET_QUOTES",
        summary_fa:"تحلیل محدود و مشروط.",
        events:[{category:"MONETARY_POLICY",horizon:"DAYS",headline:"Fed statement",
          evidence_status:"OFFICIAL_PRIMARY_SOURCE",impacts:{gold:"UNCERTAIN",crypto:"BULLISH"},
          conditional_impacts:{gold:"BEARISH",crypto:"BULLISH"},
          impact_status:"HYPOTHESIS_ONLY_NOT_MARKET_CONFIRMED",probability:null}],
        risks_fa:["نیاز به تأیید بازار"],
        missing_evidence_fa:["داده مستقل بیشتر لازم است"],
        calibration_status:"NOT_CALIBRATED",
        action:"NO_AUTOMATED_TRADE"
      })
    },
    calendarSync:{last_success_ms:now-5*60_000,last_event_count:18,error_code:null},
    sourceHealth:[
      {source_id:"fed",tier:"PRIMARY",last_success_ms:now-60_000},
      {source_id:"bls",tier:"PRIMARY",last_success_ms:now-60_000},
      {source_id:"news",tier:"AGGREGATED",last_success_ms:now-60_000}
    ],
    upcomingCalendar:[{event_id:"bls:1",source_id:"bls_calendar",event_name:"CPI",
      event_category:"INFLATION",country_code:"US",scheduled_date:"2026-12-10",
      scheduled_at_ms:now+60*60_000,time_zone:"America/New_York",time_precision:"MINUTE",
      status:"SCHEDULED",captured_at_ms:now-5*60_000}],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",score:0,assets:{}}
  });
  assert.equal(context.status,"RESEARCH_CONTEXT_READY");
  assert.equal(context.market_regime.direction,"MIXED");
  assert.equal(context.event_analysis.events.length,1);
  assert.equal(context.event_analysis.events[0].impacts.gold,"UNCERTAIN");
  assert.equal(context.event_analysis.calibration_status,"NOT_CALIBRATED");
  assert.equal(context.calendar.upcoming_events.length,1);
  assert.equal(context.decision_authority.buy_sell_instruction,null);
  assert.equal(context.decision_authority.order_authorized,false);
  assert.equal(context.decision_authority.live_orders_enabled,false);
}

{
  const now=Date.parse("2026-12-10T20:00:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-60_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-60_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-60_000,article_count:20,recent_count:10,rows:[]},
    calendarSync:{last_success_ms:now-60_000,last_event_count:4,error_code:null},
    sourceHealth:[
      {source_id:"fed",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"cbi",tier:"PRIMARY",last_success_ms:now-30_000}
    ],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",score:0,assets:{}},
    localMarketReferences:{
      provider:"untrusted-label",status:"READY",captured_at_ms:now-30_000,age_ms:30_000,
      fiat:[{code:"USD",name:"US Dollar",buy_toman:291000,sell_toman:293000,change:"up",canonical_url:"https://www.arzbin.com/currency/usd-to-toman"}],
      gold:[{code:"GOLD_GRAM",name:"Gold",buy_toman:0,sell_toman:26000000,canonical_url:"https://www.arzbin.com/gold"}],
      crypto:[{code:"USDT",name:"Tether",toman_price:298000,usd_price:1,change_24h_pct:0.2,change_7d_pct:0.1,is_stale:false,updated_at:"2026-12-10T20:00:00Z",canonical_url:"https://www.arzbin.com/crypto"}]
    }
  });
  assert.equal(context.local_market_references.provider,"Arzbin");
  assert.equal(context.local_market_references.fiat[0].sell_toman,293000);
  assert.equal(context.local_market_references.gold[0].buy_toman,null);
  assert.equal(context.local_market_references.indicative_only,true);
  assert.equal(context.local_market_references.affects_trade_direction,false);
  assert.equal(context.decision_authority.order_authorized,false);
}


{
  const now=Date.parse("2026-12-10T20:10:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-60_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-60_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-60_000,article_count:20,recent_count:10,rows:[]},
    calendarSync:{last_success_ms:now-60_000,last_event_count:4,error_code:null},
    sourceHealth:[{source_id:"fed",tier:"PRIMARY",last_success_ms:now-30_000}],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",score:0,assets:{}}
  });
  assert.equal(context.local_market_references.status,"UNAVAILABLE");
  assert.equal(context.local_market_references.captured_at_ms,null);
  assert.equal(context.local_market_references.age_ms,null);
  assert.equal(context.local_market_references.indicative_only,true);
  assert.equal(context.decision_authority.order_authorized,false);
}

{
  const now=Date.parse("2026-12-10T03:15:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-60*60_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-60*60_000,quote_count:4,fresh_quote_count:1,closed_quote_count:3},
    latestNews:{captured_at_ms:now-60*60_000,article_count:4,recent_count:0,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-2*60*60_000,status:"INVALID_OUTPUT",analysis_json:null},
    calendarSync:{last_success_ms:now-24*60*60_000,last_event_count:0,error_code:"SOURCE_TIMEOUT"},
    upcomingCalendar:[],
    priceAnalysis:{status:"UNCONFIRMED",globalRegime:"UNCONFIRMED",assets:{}}
  });
  assert.equal(context.status,"DEGRADED");
  assert.equal(context.event_analysis,null);
  assert.equal(context.freshness.quality_checks.monitor,false);
  assert.equal(context.freshness.quality_checks.quotes,false);
  assert.equal(context.freshness.quality_checks.news,false);
  assert.equal(context.freshness.quality_checks.ai,false);
  assert.equal(context.decision_authority.action_gate,"BLOCKED_STALE_OR_INCOMPLETE_CENTRAL_CONTEXT");
  assert.equal(context.decision_authority.order_authorized,false);
}
console.log("shared trading context tests: 2 groups passed");

{
  const now=Date.parse("2026-12-10T03:15:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now+10*60_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:String(now-60_000),quote_count:15,fresh_quote_count:15,closed_quote_count:0},
    latestNews:{captured_at_ms:now-60_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:String(now-30_000),status:"OK",
      analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[],risks_fa:[],missing_evidence_fa:[]})},
    calendarSync:{last_success_ms:now-60_000,last_event_count:1,error_code:null},
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}}
  });
  assert.equal(context.status,"DEGRADED");
  assert.equal(context.freshness.monitor_run_age_ms,null);
  assert.equal(context.freshness.quote_snapshot_age_ms,60_000);
  assert.equal(context.freshness.ai_analysis_as_of_age_ms,20_000);
  assert.equal(context.decision_authority.order_authorized,false);
}
console.log("future-dated timestamps remain fail-closed");


{
  const now=Date.parse("2026-12-10T09:00:00.000Z");
  assert.equal(classifyQuoteFreshness({marketState:"UNKNOWN",quoteTimeMs:now-11*60_000,nowMs:now}),"FRESH");
  assert.equal(classifyQuoteFreshness({marketState:"UNKNOWN",quoteTimeMs:now-45*60_000,nowMs:now}),"CLOSED_LAST_QUOTE");
  assert.equal(classifyQuoteFreshness({marketState:"REGULAR",quoteTimeMs:now-20*60_000,nowMs:now}),"FRESH");
  assert.equal(classifyQuoteFreshness({marketState:"REGULAR",quoteTimeMs:now-120*60_000,nowMs:now}),"STALE");
  assert.equal(classifyQuoteFreshness({marketState:"UNKNOWN",quoteTimeMs:now+10*60_000,nowMs:now}),"STALE");
}
console.log("unknown but recent market quotes are freshness-classified by timestamp");

{
  const asOf=Date.parse("2026-12-10T09:00:00.000Z");
  const eventAt=Date.parse("2026-12-05T10:00:00.000Z");
  const day=86400000;
  const headlines=[
    {id:"a",feed_id:"global_macro",title:"Strait of Hormuz shipping disruption raises oil supply risk",source:"Reuters",url:"https://reuters.com/a",published_at_ms:eventAt,captured_at_ms:eventAt+30000},
    {id:"b",feed_id:"geopolitics",title:"Oil shipping risk rises after Strait of Hormuz disruption",source:"Associated Press",url:"https://apnews.com/b",published_at_ms:eventAt+60*60_000,captured_at_ms:eventAt+60*60_000+30000},
    {id:"future",feed_id:"global_macro",title:"Another Strait of Hormuz shipping disruption",source:"BBC",url:"https://bbc.com/future",published_at_ms:asOf+60_000,captured_at_ms:asOf+60_000}
  ];
  const dailyBars=[
    {symbol:"CL=F",bar_time_ms:eventAt-2*day,close:80},
    {symbol:"CL=F",bar_time_ms:eventAt-1*day,close:81},
    {symbol:"CL=F",bar_time_ms:eventAt+day,close:84},
    {symbol:"CL=F",bar_time_ms:eventAt+2*day,close:82},
    {symbol:"CL=F",bar_time_ms:eventAt+3*day,close:85},
    {symbol:"CL=F",bar_time_ms:eventAt+4*day,close:86},
    {symbol:"CL=F",bar_time_ms:eventAt+5*day,close:88}
  ];
  const study=buildHistoricalEventStudy({headlines,dailyBars,asOfMs:asOf,lookbackDays:180,horizons:[1,3],minimumSampleSize:20});
  assert.equal(study.eligible_event_count,1);
  assert.equal(study.independently_corroborated_event_count,1);
  assert.equal(study.groups.length,2);
  assert.equal(study.groups[0].sample_count,1);
  assert.equal(study.groups[0].sample_status,"INSUFFICIENT_SAMPLE");
  assert.equal(study.forecast_authorized,false);
  assert.equal(study.trade_authority,false);
}
console.log("historical event study is chronological, corroboration-aware, and sample-gated");


{
  const asOf=Date.parse("2026-12-10T09:00:00.000Z");
  const eventAt=Date.parse("2026-12-02T10:00:00.000Z");
  const headlines=[{
    id:"official",feed_id:"fed_monetary",title:"Federal Reserve policy rate decision",
    source:"Federal Reserve",url:"https://federalreserve.gov/a",
    published_at_ms:eventAt,captured_at_ms:eventAt+30000
  }];
  const dailyBars=[
    {symbol:"GC=F",bar_time_ms:Date.parse("2026-12-01T05:00:00Z"),close:100},
    {symbol:"GC=F",bar_time_ms:Date.parse("2026-12-02T05:00:00Z"),close:105},
    {symbol:"GC=F",bar_time_ms:Date.parse("2026-12-03T05:00:00Z"),close:108},
    {symbol:"GC=F",bar_time_ms:Date.parse("2026-12-04T05:00:00Z"),close:110}
  ];
  const study=buildHistoricalEventStudy({headlines,dailyBars,asOfMs:asOf,horizons:[1],minimumSampleSize:2});
  const group=study.groups.find(x=>x.symbol==="GC=F");
  // The Dec 2 bar began before the event but its close was not available at 10:00 UTC.
  // The baseline must therefore be Dec 1 close (100), not the still-forming Dec 2 close (105).
  assert.equal(group.mean_return_bps,500);
}
console.log("daily event study waits for the full bar interval before using its close");

{
  const day=86400000;
  const eventAt=Date.parse("2025-12-01T10:00:00.000Z");
  const asOf=eventAt+300*day;
  const headlines=[{
    id:"long-horizon",feed_id:"eia_press",title:"Energy supply pipeline disruption changes the long-run oil outlook",
    source:"U.S. Energy Information Administration",url:"https://eia.gov/long-horizon",
    published_at_ms:eventAt,captured_at_ms:eventAt+30000
  }];
  const dailyBars=Array.from({length:300},(_,i)=>({
    symbol:"CL=F",bar_time_ms:eventAt-2*day+i*day,close:80+i*0.1
  }));
  const study=buildHistoricalEventStudy({headlines,dailyBars,asOfMs:asOf,lookbackDays:365});
  assert.deepEqual(study.groups.map(group=>group.horizon_sessions).sort((a,b)=>a-b),
    [1,3,5,10,20,60,120,252]);
  assert.ok(study.groups.every(group=>group.sample_status==="INSUFFICIENT_SAMPLE"));
  assert.equal(study.forecast_authorized,false);
  assert.equal(study.trade_authority,false);
}
console.log("default event study spans intraday-to-annual forward horizons without granting forecast authority");




{
  const now=Date.parse("2026-12-10T03:36:00.000Z");
  const common={
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    latestNews:{captured_at_ms:now-30_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"OK",
      analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[],risks_fa:[],missing_evidence_fa:[]})},
    calendarSync:{last_success_ms:now-30_000,last_event_count:3,error_code:null},
    sourceHealth:[
      {source_id:"fed",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"bls",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"news",tier:"AGGREGATED",last_success_ms:now-30_000}
    ],
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}}
  };
  const closedOnly=buildTradingContextSnapshot({
    ...common,
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:0,closed_quote_count:15}
  });
  assert.equal(closedOnly.status,"DEGRADED");
  assert.equal(closedOnly.freshness.quality_checks.quotes,false);
  assert.equal(closedOnly.freshness.minimum_fresh_quote_count,3);
  assert.equal(closedOnly.decision_authority.order_authorized,false);

  const onlyTwoFresh=buildTradingContextSnapshot({
    ...common,
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:2,closed_quote_count:13}
  });
  assert.equal(onlyTwoFresh.status,"DEGRADED");
  assert.equal(onlyTwoFresh.freshness.quality_checks.quotes,false);

  const threeFresh=buildTradingContextSnapshot({
    ...common,
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:3,closed_quote_count:12}
  });
  assert.equal(threeFresh.freshness.quality_checks.quotes,true);
}
console.log("shared context requires fresh live quotes");

{
  const now=Date.parse("2026-12-10T03:36:00.000Z");
  const common={
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-30_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"OK",
      analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[],risks_fa:[],missing_evidence_fa:[]})},
    calendarSync:{last_success_ms:now-30_000,last_event_count:3,error_code:null},
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}},
    sourceHealth:[{source_id:"fed",tier:"PRIMARY",last_success_ms:now-30_000}]
  };
  const context=buildTradingContextSnapshot(common);
  assert.equal(context.status,"DEGRADED");
  assert.equal(context.freshness.quality_checks.primary_sources,false);
  assert.equal(context.decision_authority.order_authorized,false);
}
console.log("shared macro context requires fresh multi-tier source coverage");


{
  const now=Date.parse("2026-12-10T03:36:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-30_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"OK",
      analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[],risks_fa:[],missing_evidence_fa:[]})},
    calendarSync:{last_success_ms:now-30_000,last_event_count:3,error_code:null},
    sourceHealth:[
      {source_id:"federal_reserve",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"bls",tier:"PRIMARY",last_success_ms:now-30_000}
    ],
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}}
  });
  assert.equal(context.status,"RESEARCH_CONTEXT_READY");
  assert.equal(context.freshness.quality_checks.primary_sources,true);
  assert.equal(context.freshness.fresh_primary_publisher_count,2);
  assert.equal(context.freshness.successful_source_count,2);
}
console.log("fresh independent primary sources suffice without aggregated news providers");


{
  const now=Date.parse("2026-12-10T03:36:00.000Z");
  const duplicatePrimary=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-30_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"OK",
      analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[]})},
    calendarSync:{last_success_ms:now-30_000,last_event_count:3,error_code:null},
    sourceHealth:[
      {source_id:"fed_monetary",source_name:"Federal Reserve",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"fed_board_calendar",source_name:"Federal Reserve Board",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"stale_aggregator",source_name:"Stale publisher",tier:"AGGREGATED",last_success_ms:now-60*60_000}
    ],
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}}
  });
  assert.equal(duplicatePrimary.freshness.fresh_primary_source_count,2);
  assert.equal(duplicatePrimary.freshness.fresh_primary_publisher_count,1);
  assert.equal(duplicatePrimary.freshness.successful_source_count,2);
  assert.equal(duplicatePrimary.status,"DEGRADED");
}
console.log("two feeds from the same official publisher do not satisfy independent-source health");


{
  const now=Date.parse("2026-12-10T13:00:00.000Z");
  const past=Date.parse("2026-12-09T19:00:00.000Z");
  const future=Date.parse("2026-12-10T13:30:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:12,closed_quote_count:3},
    latestNews:{captured_at_ms:now-30_000,article_count:20,recent_count:10,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"OK",analysis_json:JSON.stringify({as_of:new Date(now-20_000).toISOString(),events:[]})},
    calendarSync:{last_success_ms:now-30_000,error_code:null},
    sourceHealth:[{source_id:"fed",tier:"PRIMARY",last_success_ms:now-30_000},{source_id:"bls",tier:"PRIMARY",last_success_ms:now-30_000}],
    upcomingCalendar:[
      {event_id:"past",scheduled_date:"2026-12-09",scheduled_at_ms:past,event_name:"FOMC"},
      {event_id:"future",scheduled_date:"2026-12-10",scheduled_at_ms:future,event_name:"CPI"},
      {event_id:"future-date-only",scheduled_date:"2026-12-11",scheduled_at_ms:null,event_name:"FOMC"}
    ],
    historicalEventStudy:{schema_version:1,generated_at_ms:now-60_000,status:"INSUFFICIENT_SAMPLE",groups:[],eligible_event_count:1},
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"MIXED",assets:{}}
  });
  assert.deepEqual(context.calendar.upcoming_events.map(x=>x.event_id),["future","future-date-only"]);
  assert.equal(context.historical_event_study.eligible_event_count,1);
  assert.equal(context.historical_event_study.trade_authority,false);
}
console.log("past calendar events are removed and historical study remains research-only");

 



{
  const ics = [
    "BEGIN:VCALENDAR",
    "BEGIN:VEVENT",
    "DTSTART;TZID=US-Eastern:20261215T083000",
    "SUMMARY:Consumer Price Index release",
    "END:VEVENT",
    "END:VCALENDAR"
  ].join("\n");
  const rows = parseBlsIcsEvents(ics, Date.parse("2026-12-01T00:00:00Z"));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].time_zone, "America/New_York");
  assert.equal(rows[0].scheduled_at_ms, Date.parse("2026-12-15T13:30:00Z"));
}



{
  const now=Date.parse("2026-12-10T20:20:00.000Z");
  const context=buildTradingContextSnapshot({
    asOfMs:now,
    latestRun:{started_at_ms:now-30_000,status:"OK"},
    quoteSnapshot:{captured_at_ms:now-30_000,quote_count:15,fresh_quote_count:14,closed_quote_count:1},
    latestNews:{captured_at_ms:now-30_000,article_count:80,recent_count:40,rows:[]},
    latestAiAnalysis:{analyzed_at_ms:now-30_000,status:"INVALID_OUTPUT",analysis_json:null},
    calendarSync:{last_success_ms:now-5*60_000,last_event_count:17,error_code:"PARTIAL:BLS_ALIAS"},
    sourceHealth:[
      {source_id:"fed_monetary",source_name:"Federal Reserve",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"bls_economic_data",source_name:"Bureau of Labor Statistics",tier:"PRIMARY",last_success_ms:now-30_000},
      {source_id:"cbi_news",source_name:"Central Bank of Iran",tier:"PRIMARY",last_success_ms:now-30_000}
    ],
    upcomingCalendar:[],
    priceAnalysis:{status:"RESEARCH_CONTEXT_ONLY",globalRegime:"RISK_OFF",assets:{}}
  });
  assert.equal(context.status,"RESEARCH_CONTEXT_READY");
  assert.equal(context.market_regime.direction,"RISK_OFF");
  assert.equal(context.freshness.quality_checks.ai,false);
  assert.equal(context.event_analysis,null);
  assert.equal(context.decision_authority.order_authorized,false);
  assert.equal(context.decision_authority.live_orders_enabled,false);
}
console.log("valid core shared context is available while AI analysis remains visibly unavailable");

