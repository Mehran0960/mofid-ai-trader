import {
  parseFeedXml,
  parseFomcCalendarHtml,
  parseFedBoardCalendarHtml,
  parseBeaScheduleHtml,
  parseGdeltArticles,
  validateAIEventAssessments,
  toGlobalMacroNewsDbRecord,
  isRelevantMacroArticle,
  decodeAIAnalysisOutput,
  normalizeAIAnalysis,
  buildTradingContextSnapshot
} from "./event-engine.mjs";

const SYMBOLS = [
["GC=F","Gold futures","precious_metals"],["SI=F","Silver futures","precious_metals"],
["CL=F","WTI crude","energy"],["BZ=F","Brent crude","energy"],["HG=F","Copper futures","metals"],
["DX-Y.NYB","US Dollar Index","fx"],["^GSPC","S&P 500","equities"],["^NDX","Nasdaq 100","equities"],
["^VIX","VIX","volatility"],["^TNX","US 10Y yield","rates"],["EURUSD=X","EUR/USD","fx"],
["USDJPY=X","USD/JPY","fx"],["USDCNY=X","USD/CNY","fx"],["^N225","Nikkei 225","equities"],["BTC-USD","Bitcoin","crypto"]
];
const FEEDS=[
 ["fed_monetary","https://www.federalreserve.gov/feeds/press_monetary.xml","Federal Reserve","PRIMARY","MONETARY_POLICY"],
 ["bls_economic_data","https://www.bls.gov/feed/bls_latest.rss","U.S. Bureau of Labor Statistics","PRIMARY","GROWTH"],
 ["eia_press","https://www.eia.gov/rss/press_rss.xml","U.S. Energy Information Administration","PRIMARY","ENERGY"],
 ["eia_today","https://www.eia.gov/rss/todayinenergy.xml","U.S. Energy Information Administration","PRIMARY","ENERGY"],
 ["ecb_press","https://www.ecb.europa.eu/rss/press.html","European Central Bank","PRIMARY","MONETARY_POLICY"],
 ["ecb_stats","https://www.ecb.europa.eu/rss/statpress.html","European Central Bank","PRIMARY","INFLATION"],
 ["bis_press","https://www.bis.org/doclist/all_pressrels.rss","Bank for International Settlements","PRIMARY","FINANCIAL_STABILITY"],
 ["bis_data_releases","https://data.bis.org/feed.xml","BIS Statistics","PRIMARY","FINANCIAL_STABILITY"],
 ["boj_news","https://www.boj.or.jp/en/rss/whatsnew.xml","Bank of Japan","PRIMARY","MONETARY_POLICY"],
 ["global_macro","https://news.google.com/rss/search?q=%22Federal+Reserve%22+OR+FOMC+OR+ECB+OR+BOJ+OR+%22interest+rate%22+OR+CPI+OR+PCE+OR+inflation+OR+payrolls+OR+%22Treasury+yield%22&hl=en-US&gl=US&ceid=US:en","Google News — Global macro","AGGREGATED","OTHER"],
 ["financial_stability","https://news.google.com/rss/search?q=%22bank+stress%22+OR+%22credit+spreads%22+OR+%22credit+crunch%22+OR+liquidity+OR+%22financial+stability%22+OR+%22sovereign+debt%22+OR+default&hl=en-US&gl=US&ceid=US:en","Google News — Financial stability","AGGREGATED","FINANCIAL_STABILITY"],
 ["commodities","https://news.google.com/rss/search?q=gold+OR+bullion+OR+XAU+OR+silver+OR+copper+OR+%22crude+oil%22+OR+OPEC+OR+Brent+OR+WTI+OR+%22natural+gas%22&hl=en-US&gl=US&ceid=US:en","Google News — Commodities and energy","AGGREGATED","COMMODITIES"],
 ["geopolitics","https://news.google.com/rss/search?q=Iran+OR+Israel+OR+%22Strait+of+Hormuz%22+OR+%22Red+Sea%22+OR+sanctions+OR+Ukraine+OR+Taiwan+OR+%22shipping+disruption%22&hl=en-US&gl=US&ceid=US:en","Google News — Geopolitics","AGGREGATED","GEOPOLITICS"],
 ["iran_economy","https://news.google.com/rss/search?q=%D8%A8%D9%88%D8%B1%D8%B3+%D8%A7%DB%8C%D8%B1%D8%A7%D9%86+OR+%D9%82%DB%8C%D9%85%D8%AA+%D8%AF%D9%84%D8%A7%D8%B1+OR+%D9%86%D8%B1%D8%AE+%D8%A7%D8%B1%D8%B2+OR+%D8%B5%D9%86%D8%AF%D9%88%D9%82+%D8%B7%D9%84%D8%A7+OR+%D8%A8%D8%A7%D9%86%DA%A9+%D9%85%D8%B1%D8%AC%D8%B2%DB%8C+OR+%D8%AA%D8%AD%D8%B1%DB%8C%D9%85+OR+%D9%86%D8%B1%D8%AE+%D8%B3%D9%88%D8%AF+OR+%D9%86%D9%82%D8%AF%DB%8C%D9%86%DA%AF%DB%8C&hl=fa&gl=IR&ceid=IR:fa","Google News — Iran economy","AGGREGATED","OTHER"],
 ["crypto_markets","https://news.google.com/rss/search?q=Bitcoin+OR+Ethereum+OR+crypto+markets+OR+spot+ETF+OR+stablecoin+regulation&hl=en-US&gl=US&ceid=US:en","Google News — Digital assets","AGGREGATED","CRYPTO"]
];
const SOURCE="Yahoo Finance chart (unofficial public endpoint)";
const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{"content-type":"application/json; charset=utf-8","cache-control":"no-store","access-control-allow-origin":"*"}});
const num=x=>{const n=Number(x);return Number.isFinite(n)?n:null;};
const dec=s=>String(s||"").replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g,"$1").replace(/&amp;/g,"&").replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&quot;/g,'"').replace(/&#39;/g,"'").trim();
const getTag=(s,t)=>{const m=s.match(new RegExp("<"+t+"(?:\\s[^>]*)?>([\\s\\S]*?)</"+t+">","i"));return m?dec(m[1]):"";};
async function get(url,timeout=10000){const r=await fetch(url,{headers:{"accept":"application/json,application/rss+xml,application/xml,text/xml,*/*","user-agent":"MofidCrossAssetWatch/1.0"},signal:AbortSignal.timeout(timeout)});if(!r.ok)throw Error("HTTP_"+r.status);return r;}
async function quote(item,ts){
 const [symbol,name,group]=item;
 try{
  const d=await (await get("https://query1.finance.yahoo.com/v8/finance/chart/"+encodeURIComponent(symbol)+"?range=5d&interval=15m")).json();
  const r=d?.chart?.result?.[0];if(!r)throw Error("EMPTY_CHART");
  const times=r.timestamp||[],closes=r.indicators?.quote?.[0]?.close||[];
  let i=-1;for(let j=times.length-1;j>=0;j--){if(num(closes[j])>0){i=j;break;}}
  const p=i>=0?num(closes[i]):num(r.meta?.regularMarketPrice),t=i>=0?Number(times[i])*1000:Number(r.meta?.regularMarketTime||0)*1000;
  if(!(p>0)||!t||t>ts+300000)throw Error("INVALID_PRICE_OR_TIME");
  const prev=num(r.meta?.chartPreviousClose)??num(r.meta?.previousClose),age=ts-t,state=String(r.meta?.marketState||"UNKNOWN");
  let status="FRESH";if(["REGULAR","PRE","POST"].includes(state)){if(age>90*60000||age< -300000)status="STALE";}else status=age>4*86400000?"STALE":"CLOSED_LAST_QUOTE";
  return {captured:ts,symbol,name,group,price:p,previous:prev,changePct:prev>0?(p/prev-1)*100:null,currency:r.meta?.currency||null,marketState:state,quoteTime:t,status,error:null,source:SOURCE};
 }catch(e){return {captured:ts,symbol,name,group,price:null,previous:null,changePct:null,currency:null,marketState:"UNKNOWN",quoteTime:null,status:"ERROR",error:String(e?.message||"FETCH_FAILED").slice(0,60),source:SOURCE};}
}
async function daily(item,ts){
 const [symbol]=item,d=await (await get("https://query1.finance.yahoo.com/v8/finance/chart/"+encodeURIComponent(symbol)+"?range=2y&interval=1d",15000)).json(),r=d?.chart?.result?.[0];
 if(!r)throw Error("NO_DAILY_HISTORY");const times=r.timestamp||[],q=r.indicators?.quote?.[0]||[],out=[];
 for(let i=0;i<times.length;i++){const c=num(q.close?.[i]);if(!(c>0))continue;const t=Number(times[i])*1000;if(!t||t>ts+86400000)continue;out.push({symbol,time:t,date:new Date(t).toISOString().slice(0,10),o:num(q.open?.[i]),h:num(q.high?.[i]),l:num(q.low?.[i]),c,v:num(q.volume?.[i]),captured:ts});}
 if(out.length<60)throw Error("HISTORY_LT_60");return out;
}
async function fetchGdeltNews(ts){
 const query='("Federal Reserve" OR FOMC OR ECB OR BOJ OR CPI OR PCE OR inflation OR "central bank" OR "credit spread" OR "bank stress" OR sanctions OR Iran OR Israel OR "Strait of Hormuz" OR OPEC OR oil OR gold OR Bitcoin OR "shipping disruption" OR Ukraine OR Taiwan)';
 const params=new URLSearchParams({query,mode:"ArtList",format:"json",maxrecords:"75",timespan:"24h",sort:"DateDesc"});
 const sourceUrl="https://api.gdeltproject.org/api/v2/doc/doc?"+params.toString();
 try{
  const response=await get(sourceUrl,12000);
  const contentType=String(response.headers.get("content-type")||"").toLowerCase();
  if(!contentType.includes("json"))return {items:[],ok:false,rawCount:0,acceptedCount:0,errorCode:"NON_JSON_RESPONSE"};
  const payload=await response.json();
  const rawCount=Array.isArray(payload?.articles)?payload.articles.length:0;
  const items=parseGdeltArticles(payload,ts,24).filter(isRelevantMacroArticle);
  return {items,ok:true,rawCount,acceptedCount:items.length,errorCode:null};
 }catch(error){
  return {items:[],ok:false,rawCount:0,acceptedCount:0,errorCode:errorCode(error,"GDELT_FETCH_FAILED")};
 }
}
async function fetchNews(ts){
 const feedResults=await Promise.all(FEEDS.map(async ([id,url,publisher,tier,category])=>{
  try{
   const body=await (await get(url,12000)).text();
   const parsed=parseFeedXml(body,{id,publisher,tier,category},ts,14);
   const accepted=parsed.filter(isRelevantMacroArticle);
   return {
    items:accepted,
    status:{source_id:id,source_url:url,source_name:publisher,tier,category,
      last_attempt_ms:ts,last_success_ms:ts,last_item_count:parsed.length,
      last_accepted_count:accepted.length,error_code:null}
   };
  }catch(error){
   return {
    items:[],
    status:{source_id:id,source_url:url,source_name:publisher,tier,category,
      last_attempt_ms:ts,last_success_ms:null,last_item_count:0,
      last_accepted_count:0,error_code:errorCode(error,"FEED_FETCH_FAILED")}
   };
  }
 }));
 const gdelt=await fetchGdeltNews(ts);
 const gdeltStatus={source_id:"gdelt_global",
   source_url:"https://api.gdeltproject.org/api/v2/doc/doc",
   source_name:"GDELT Project",tier:"AGGREGATED",category:"OTHER",
   last_attempt_ms:ts,last_success_ms:gdelt.ok?ts:null,
   last_item_count:gdelt.rawCount||0,last_accepted_count:gdelt.acceptedCount||0,
   error_code:gdelt.errorCode||null};
 const dedup=new Map();
 for(const row of [...feedResults.flatMap(x=>x.items),...gdelt.items]){
  if(!dedup.has(row.url))dedup.set(row.url,row);
 }
 const items=Array.from(dedup.values()).sort((a,b)=>
  Number(b.published_at_ms||b.captured_at_ms||0)-Number(a.published_at_ms||a.captured_at_ms||0)
 ).slice(0,200);
 return {items,sourceStatus:[...feedResults.map(x=>x.status),gdeltStatus]};
}
const AI_MODEL="@cf/meta/llama-3.1-8b-instruct-fp8-fast";
async function runNewsAI(env,ts){
 const latest=await env.DB.prepare("SELECT analyzed_at_ms FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first();
 if(latest?.analyzed_at_ms && ts-Number(latest.analyzed_at_ms)<30*60000)return "COOLDOWN";
 const [primaryRows,aggregatedRows]=await Promise.all([
  env.DB.prepare("SELECT feed_id,source_tier,category,title,snippet,source,url,published_at_ms,captured_at_ms FROM global_macro_news WHERE source_tier='PRIMARY' AND COALESCE(published_at_ms,captured_at_ms)>=? ORDER BY COALESCE(published_at_ms,captured_at_ms) DESC LIMIT 12").bind(ts-36*3600000).all(),
  env.DB.prepare("SELECT feed_id,source_tier,category,title,snippet,source,url,published_at_ms,captured_at_ms FROM global_macro_news WHERE source_tier<>'PRIMARY' AND COALESCE(published_at_ms,captured_at_ms)>=? ORDER BY COALESCE(published_at_ms,captured_at_ms) DESC LIMIT 24").bind(ts-36*3600000).all()
 ]);
 const merged=new Map();
 for(const row of [...(primaryRows.results||[]),...(aggregatedRows.results||[])])if(!merged.has(row.url))merged.set(row.url,row);
 const headlines=Array.from(merged.values()).sort((a,b)=>{
  const at=Number(a.published_at_ms||a.captured_at_ms||0)+(a.source_tier==="PRIMARY"?90*60000:0);
  const bt=Number(b.published_at_ms||b.captured_at_ms||0)+(b.source_tier==="PRIMARY"?90*60000:0);
  return bt-at;
 }).slice(0,20).map((row,index)=>({...row,id:index+1}));
 if(!headlines.length)return "NO_HEADLINES";
 if(!env.AI || typeof env.AI.run!=="function"){
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,error_code) VALUES(?,?,?,?,'AI_BINDING_MISSING')").bind(ts,AI_MODEL,"UNAVAILABLE",headlines.length).run();
  return "AI_BINDING_MISSING";
 }
 const context=await getAnalysis(env).catch(()=>({status:"UNCONFIRMED",globalRegime:"UNCONFIRMED",assets:{}}));
 const symbols=["GC=F","SI=F","CL=F","BZ=F","HG=F","DX-Y.NYB","^GSPC","^NDX","^VIX","^TNX","EURUSD=X","USDJPY=X","USDCNY=X","^N225","BTC-USD"];
 const marketQuotes=await env.DB.prepare("SELECT symbol,price,previous_close,change_pct,currency,market_state,status,quote_time_ms FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots)").all();
 const quoteMap=new Map((marketQuotes.results||[]).map(x=>[x.symbol,x]));
 const assets={};
 for(const symbol of symbols){
  const item=context.assets?.[symbol],q=quoteMap.get(symbol);
  assets[symbol]={
   name:item?.name||q?.display_name||symbol,
   group:item?.group||q?.group_name||"OTHER",
   quote_status:q?.status||"UNCONFIRMED",
   quote_age_minutes:q?.quote_time_ms?Math.round((ts-Number(q.quote_time_ms))/60000):null,
   change_pct:q?.change_pct??null,
   return5d:item?.return5d??null,
   return20d:item?.return20d??null,
   trend:item?.trend||"UNCONFIRMED"
  };
 }
 const input={
  as_of:new Date(ts).toISOString(),
  price_context_status:context.status||"UNCONFIRMED",
  price_context:assets,
  headlines:headlines.map(row=>({
   id:row.id,
   feed_id:row.feed_id,
   publisher:String(row.source||"unknown").slice(0,80),
   title:String(row.title||"").slice(0,220),
   published_at:row.published_at_ms?new Date(Number(row.published_at_ms)).toISOString():null,
   snippet:String(row.snippet||"").replace(/<[^>]*>/g," ").slice(0,220),
   source_url:row.url
  }))
 };
 const system=[
  "You are a cautious cross-asset event analyst. Use only the supplied headlines, snippets and market quotes.",
  "Return exactly one compact, syntactically valid JSON object on one line. No markdown, code fences, prose outside the object, or trailing blank lines.",
  "Never copy placeholder text, ellipses, vertical bars, enum lists or this instruction text into the output. Choose exactly one allowed value for every category, horizon and impact.",
  "Create at most four distinct events. Each event must cite one to three headline IDs that genuinely describe the same underlying event. Do not combine unrelated headlines into one event. If no clear event exists, return an empty events array.",
  "Use only real supplied headline IDs. Do not invent dates, prices, statistics, consensus, probabilities, facts or source details. Do not claim to have read full articles.",
  "A single publisher, syndicated copies, duplicate links, opinion articles and unverified social posts are not independent corroboration. Distinguish an official primary-source announcement from independent multi-publisher corroboration.",
  "The category must be exactly one of MONETARY_POLICY, INFLATION, GROWTH, FINANCIAL_STABILITY, FISCAL_POLICY, TRADE_POLICY, GEOPOLITICS, ENERGY, COMMODITIES, FX, RATES, EQUITIES, CRYPTO, OTHER.",
  "The horizon must be exactly one of INTRADAY, DAYS, WEEKS, UNSPECIFIED. Each impact must be exactly one of BULLISH, BEARISH, NEUTRAL, UNCERTAIN.",
  "Every event must include headline_ids, a real source-grounded headline, category, horizon, all seven impact keys (gold, oil, usd, risk_assets, iran_fx, tehran_equities, crypto), and a Persian reason_fa.",
  "Use conditional impact hypotheses only. Never infer a market-wide regime from headlines; price-derived regime is separately measured. Never provide buy, sell, hold, order or allocation instructions.",
  "Return keys summary_fa, events, risks_fa and missing_evidence_fa. If evidence is insufficient, use an empty events array and explain what is missing."
 ].join(" ");
 try{
  const result=await env.AI.run(AI_MODEL,{
   messages:[
    {role:"system",content:system},
    {role:"user",content:"Analyze cautiously. These are source-limited inputs; no trade instruction is permitted:\n"+JSON.stringify(input)}
   ],
   max_tokens:1000,temperature:0,response_format:{type:"json_object"}
  });
  const decoded=decodeAIAnalysisOutput(result);
  const parsed=normalizeAIAnalysis(decoded.analysis);
  const raw=decoded.raw;
  if(!parsed){
   await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,raw_excerpt,error_code) VALUES(?,?,?,?,?,'INVALID_MODEL_OUTPUT')").bind(ts,AI_MODEL,"INVALID_OUTPUT",headlines.length,raw.slice(0,5000)).run();
   return "INVALID_MODEL_OUTPUT";
  }
  const events=validateAIEventAssessments(parsed,headlines);
  const safeList=value=>Array.isArray(value)?value.filter(x=>typeof x==="string").slice(0,4).map(x=>x.trim().slice(0,300)):[];
  const safe={
   as_of:new Date(ts).toISOString(),
   evidence_scope:"HEADLINES_SNIPPETS_AND_MARKET_QUOTES",
   news_regime:"UNCONFIRMED",
   summary_fa:parsed.summary_fa,
   events,
   risks_fa:safeList(parsed.risks_fa),
   missing_evidence_fa:safeList(parsed.missing_evidence_fa),
   calibration_status:"NOT_CALIBRATED",
   action:"NO_AUTOMATED_TRADE"
  };
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,analysis_json) VALUES(?,?,?,?,?)").bind(ts,AI_MODEL,"OK",headlines.length,JSON.stringify(safe).slice(0,30000)).run();
  return "OK";
 }catch(error){
  const code=String(error?.message||"AI_INFERENCE_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,100);
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,error_code) VALUES(?,?,?,?,?)").bind(ts,AI_MODEL,"ERROR",headlines.length,code).run();
  return "ERROR_"+code;
 }
}

async function refreshMacroCalendar(env,ts){
 const state=await env.DB.prepare("SELECT last_attempt_ms,last_success_ms FROM global_calendar_sync_state WHERE id=1").first();
 const sixHours=6*3600000;
 if(state?.last_success_ms && ts-Number(state.last_success_ms)<sixHours)return {status:"COOLDOWN"};
 const lock=await env.DB.prepare(
  "UPDATE global_calendar_sync_state SET last_attempt_ms=? WHERE id=1 AND last_attempt_ms<=? AND (last_success_ms IS NULL OR last_success_ms<=?)"
 ).bind(ts,ts-5*60000,ts-sixHours).run();
 if(Number(lock?.meta?.changes||0)!==1)return {status:"LOCKED"};
 const eastern=Object.fromEntries(new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",year:"numeric",month:"long"}).formatToParts(new Date(ts)).filter(x=>x.type!=="literal").map(x=>[x.type,x.value]));
 const fedBoardUrl="https://www.federalreserve.gov/newsevents/"+eastern.year+"-"+eastern.month.toLowerCase()+".htm";
 const specs=[
  {id:"fomc",url:"https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",parse:body=>parseFomcCalendarHtml(body,ts)},
  {id:"fed_board",url:fedBoardUrl,parse:body=>parseFedBoardCalendarHtml(body,ts)},
  {id:"bea",url:"https://www.bea.gov/news/schedule",parse:body=>parseBeaScheduleHtml(body,ts)}
 ];
 const fetched=await Promise.all(specs.map(async spec=>{
  try{
   const response=await get(spec.url,15000);
   const body=await response.text();
   return {id:spec.id,ok:true,events:spec.parse(body)};
  }catch(error){
   return {id:spec.id,ok:false,error:String(error?.message||"FETCH_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,80)};
  }
 }));
 const successful=fetched.filter(x=>x.ok);
 if(!successful.length){
  const code=fetched.map(x=>x.id+":"+x.error).join("|").slice(0,180);
  await env.DB.prepare("UPDATE global_calendar_sync_state SET error_code=? WHERE id=1").bind(code).run();
  return {status:"FAILED",error:code};
 }
 const allEvents=successful.flatMap(x=>x.events);
 const preciseFomcDates=new Set(allEvents.filter(x=>x.source_id==="fed_board_calendar"&&x.event_name==="FOMC policy decision and statement").map(x=>x.scheduled_date));
 const events=allEvents.filter(x=>!(x.source_id==="fomc_calendar"&&preciseFomcDates.has(x.scheduled_date)));
 const statements=events.map(event=>env.DB.prepare(
  "INSERT INTO global_macro_calendar(event_id,source_id,source_url,event_name,event_category,country_code,scheduled_date,scheduled_at_ms,time_zone,time_precision,status,captured_at_ms,raw_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET source_url=excluded.source_url,event_name=excluded.event_name,event_category=excluded.event_category,scheduled_date=excluded.scheduled_date,scheduled_at_ms=excluded.scheduled_at_ms,time_zone=excluded.time_zone,time_precision=excluded.time_precision,status=excluded.status,captured_at_ms=excluded.captured_at_ms,raw_text=excluded.raw_text"
 ).bind(event.event_id,event.source_id,event.source_url,event.event_name,event.event_category,event.country_code,event.scheduled_date,event.scheduled_at_ms,event.time_zone,event.time_precision,event.status,ts,event.raw_text));
 for(let i=0;i<statements.length;i+=80)await env.DB.batch(statements.slice(i,i+80));
 const errors=fetched.filter(x=>!x.ok).map(x=>x.id+":"+x.error);
 const status=errors.length?"PARTIAL":"OK";
 const code=errors.length?("PARTIAL:"+errors.join("|")).slice(0,180):null;
 await env.DB.prepare("DELETE FROM global_macro_calendar WHERE scheduled_date < strftime('%Y-%m-%d','now','-30 days') OR scheduled_date > strftime('%Y-%m-%d','now','+250 days')").run();
 await env.DB.prepare("UPDATE global_calendar_sync_state SET last_success_ms=?,last_event_count=?,error_code=? WHERE id=1").bind(errors.length?ts-5*3600000:ts,events.length,code).run();
 return {status,eventCount:events.length,successfulSources:successful.map(x=>x.id),failedSources:errors};
}
async function collect(env,ts){
 const run=String(ts);
 const calendarStatus=await refreshMacroCalendar(env,ts).catch(error=>({status:"ERROR",error:String(error?.message||"CALENDAR_SYNC_FAILED").slice(0,100)}));
 await env.DB.prepare("INSERT OR REPLACE INTO global_monitor_runs(run_id,started_at_ms,status,requested_symbols) VALUES(?,?,'RUNNING',?)").bind(run,ts,SYMBOLS.length).run();
 const quotes=[];
 for(let i=0;i<SYMBOLS.length;i+=5)quotes.push(...await Promise.all(SYMBOLS.slice(i,i+5).map(x=>quote(x,ts))));
 await env.DB.batch(quotes.map(x=>env.DB.prepare("INSERT OR REPLACE INTO global_market_snapshots(captured_at_ms,symbol,display_name,group_name,price,previous_close,change_pct,currency,market_state,quote_time_ms,interval,source,status,error_code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(x.captured,x.symbol,x.name,x.group,x.price,x.previous,x.changePct,x.currency,x.marketState,x.quoteTime,"15m",x.source,x.status,x.error)));
 const old=await env.DB.prepare("SELECT symbol,MAX(captured_at_ms) updated FROM global_daily_bars GROUP BY symbol").all(),m=new Map((old.results||[]).map(x=>[x.symbol,Number(x.updated)]));
 const due=SYMBOLS.filter(x=>!m.has(x[0])||ts-m.get(x[0])>20*3600000).slice(0,2);let bars=0,historyOK=0;
 for(let i=0;i<due.length;i+=4){const chunk=await Promise.all(due.slice(i,i+4).map(async item=>{try{return await daily(item,ts);}catch{return [];}}));for(const rows of chunk){if(!rows.length)continue;historyOK++;bars+=rows.length;const stmts=rows.map(x=>env.DB.prepare("INSERT INTO global_daily_bars(symbol,bar_time_ms,trade_date,open,high,low,close,volume,captured_at_ms,source) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,bar_time_ms) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,captured_at_ms=excluded.captured_at_ms,source=excluded.source").bind(x.symbol,x.time,x.date,x.o,x.h,x.l,x.c,x.v,x.captured,SOURCE));for(let j=0;j<stmts.length;j+=80)await env.DB.batch(stmts.slice(j,j+80));}}
 const sourceSync=await env.DB.prepare("SELECT MAX(last_attempt_ms) last_attempt_ms FROM global_macro_source_status").first();
 let headlines=[],sourceStatuses=[];
 if(!sourceSync?.last_attempt_ms||ts-Number(sourceSync.last_attempt_ms)>15*60000){
  const fetched=await fetchNews(ts);
  headlines=fetched.items;
  sourceStatuses=fetched.sourceStatus;
  const newsRows=headlines.map(toGlobalMacroNewsDbRecord).filter(Boolean);
  const newsStmts=newsRows.map(x=>env.DB.prepare(
   "INSERT OR IGNORE INTO global_macro_news(article_id,feed_id,title,source,url,published_at_ms,captured_at_ms,snippet,source_tier,category) VALUES(?,?,?,?,?,?,?,?,?,?)"
  ).bind(x.article_id,x.feed_id,x.title,x.source,x.url,x.published_at_ms,x.captured_at_ms,x.snippet,x.source_tier,x.category));
  for(let i=0;i<newsStmts.length;i+=80)await env.DB.batch(newsStmts.slice(i,i+80));
  const sourceStmts=sourceStatuses.map(x=>env.DB.prepare(
   "INSERT INTO global_macro_source_status(source_id,source_url,source_name,tier,category,last_attempt_ms,last_success_ms,last_item_count,last_accepted_count,error_code,updated_at_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET source_url=excluded.source_url,source_name=excluded.source_name,tier=excluded.tier,category=excluded.category,last_attempt_ms=excluded.last_attempt_ms,last_success_ms=excluded.last_success_ms,last_item_count=excluded.last_item_count,last_accepted_count=excluded.last_accepted_count,error_code=excluded.error_code,updated_at_ms=excluded.updated_at_ms"
  ).bind(x.source_id,x.source_url,x.source_name,x.tier,x.category,x.last_attempt_ms,x.last_success_ms,x.last_item_count,x.last_accepted_count,x.error_code,ts));
  if(sourceStmts.length)await env.DB.batch(sourceStmts);
 }
 const ok=quotes.filter(x=>["FRESH","CLOSED_LAST_QUOTE"].includes(x.status)).length,failed=quotes.length-ok,status=ok>=Math.ceil(SYMBOLS.length*.7)?"OK":"DEGRADED";
 await env.DB.prepare("UPDATE global_monitor_runs SET completed_at_ms=?,status=?,successful_symbols=?,failed_symbols=?,daily_bars_updated=?,news_items=?,note_code=? WHERE run_id=?").bind(Date.now(),status,ok,failed,bars,headlines.length,"daily_history_ok_"+historyOK+"_of_"+due.length,run).run();
 let aiStatus="NOT_RUN";try{aiStatus=await runNewsAI(env,ts);}catch{aiStatus="FAILED";}
 if(new Date(ts).getUTCHours()===3&&new Date(ts).getUTCMinutes()<15){const cut=ts-180*86400000;await env.DB.batch([env.DB.prepare("DELETE FROM global_market_snapshots WHERE captured_at_ms<?").bind(cut),env.DB.prepare("DELETE FROM global_monitor_runs WHERE started_at_ms<?").bind(cut),env.DB.prepare("DELETE FROM global_macro_news WHERE captured_at_ms<?").bind(ts-90*86400000)]);}
 return {status,ok,failed,historyOK,historyDue:due.length,bars,headlines:headlines.length,aiStatus,calendarStatus};
}
function metrics(rows){
 const a=rows.map(x=>Number(x.close)).filter(x=>Number.isFinite(x)&&x>0),n=a.length;if(n<20)return {status:"INSUFFICIENT_HISTORY",n};
 const last=a[n-1],ret=k=>n>k?(last/a[n-1-k]-1)*100:null,sma=k=>n>=k?a.slice(-k).reduce((x,y)=>x+y,0)/k:null,s20=sma(20),s50=sma(50),s200=sma(200);
 return {status:n>=60?"USABLE_FOR_RESEARCH":"LIMITED_HISTORY",n,return1d:ret(1),return5d:ret(5),return20d:ret(20),return60d:ret(60),sma20:s20,sma50:s50,sma200:s200,trend:s20&&s50&&last>s20&&s20>s50?"UPTREND":s20&&s50&&last<s20&&s20<s50?"DOWNTREND":"MIXED"};
}
async function getAnalysis(env){
 const q=await env.DB.prepare("SELECT symbol,bar_time_ms,close FROM global_daily_bars ORDER BY symbol,bar_time_ms DESC").all(),g={};
 for(const x of q.results||[]){g[x.symbol]??=[];if(g[x.symbol].length<250)g[x.symbol].push(x);}
 const assets={};for(const [sym,name,group] of SYMBOLS)assets[sym]={name,group,...metrics((g[sym]||[]).slice().reverse())};
 const sp=assets["^GSPC"]||{},nd=assets["^NDX"]||{},v=assets["^VIX"]||{},d=assets["DX-Y.NYB"]||{},cu=assets["HG=F"]||{},valid=[sp.return20d,nd.return20d,v.return20d,d.return20d].filter(Number.isFinite);
 if(valid.length<3)return {status:"UNCONFIRMED",reason:"LESS_THAN_THREE_VALID_SERIES",assets,liveOrdersEnabled:false};
 let score=0;if(Number.isFinite(sp.return20d))score+=sp.return20d>1?1:sp.return20d< -1?-1:0;if(Number.isFinite(nd.return20d))score+=nd.return20d>1?1:nd.return20d< -1?-1:0;if(Number.isFinite(v.return20d))score+=v.return20d>15?-1:v.return20d< -10?1:0;if(Number.isFinite(d.return20d))score+=d.return20d>1.5?-1:d.return20d< -1.5?1:0;if(Number.isFinite(cu.return20d))score+=cu.return20d>2?1:cu.return20d< -2?-1:0;
 return {status:"RESEARCH_CONTEXT_ONLY",globalRegime:score>=2?"RISK_ON":score<=-2?"RISK_OFF":"MIXED",score,assets,iranLocalMarket:"NOT_CONNECTED: TSETMC currently failing from Worker egress; Fundai requires server-side API key and a credit budget.",execution:{liveOrdersEnabled:false,paperOnly:true},warning:"Global indicators are research context, not causal forecasts or standalone buy/sell signals."};
}
async function tradingContext(env) {
 const nowMs=Date.now();
 const [run,quotes,newsStats,newsRows,ai,calendarSync,calendarRows,priceAnalysis,sourceRows]=await Promise.all([
  env.DB.prepare("SELECT run_id,started_at_ms,completed_at_ms,status,successful_symbols,failed_symbols,note_code FROM global_monitor_runs ORDER BY started_at_ms DESC LIMIT 1").first(),
  env.DB.prepare("SELECT captured_at_ms,COUNT(*) quote_count,SUM(CASE WHEN status='FRESH' THEN 1 ELSE 0 END) fresh_quote_count,SUM(CASE WHEN status='CLOSED_LAST_QUOTE' THEN 1 ELSE 0 END) closed_quote_count FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots) GROUP BY captured_at_ms").first(),
  env.DB.prepare("SELECT COUNT(*) article_count,SUM(CASE WHEN COALESCE(published_at_ms,captured_at_ms)>=? THEN 1 ELSE 0 END) recent_count FROM global_macro_news").bind(nowMs-36*3600000).first(),
  env.DB.prepare("SELECT feed_id,source_tier,category,title,source,url,published_at_ms,captured_at_ms FROM global_macro_news ORDER BY CASE WHEN source_tier='PRIMARY' THEN 0 ELSE 1 END,COALESCE(published_at_ms,captured_at_ms) DESC LIMIT 40").all(),
  env.DB.prepare("SELECT analyzed_at_ms,status,headline_count,analysis_json,error_code FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first(),
  env.DB.prepare("SELECT last_attempt_ms,last_success_ms,last_event_count,error_code FROM global_calendar_sync_state WHERE id=1").first(),
  env.DB.prepare("SELECT event_id,source_id,event_name,event_category,country_code,scheduled_date,scheduled_at_ms,time_zone,time_precision,status,captured_at_ms FROM global_macro_calendar WHERE scheduled_date>=date('now','-1 day') ORDER BY scheduled_date,CASE WHEN scheduled_at_ms IS NULL THEN 1 ELSE 0 END,scheduled_at_ms LIMIT 20").all(),
  getAnalysis(env),
  env.DB.prepare("SELECT source_id,source_name,tier,category,last_attempt_ms,last_success_ms,last_item_count,last_accepted_count,error_code FROM global_macro_source_status ORDER BY CASE WHEN tier='PRIMARY' THEN 0 ELSE 1 END,source_name").all()
 ]);
 const sourceHealth=sourceRows?.results||[];
 const lastNewsAttempt=sourceHealth.reduce((max,row)=>Math.max(max,Number(row.last_attempt_ms)||0),0)||null;
 const context=buildTradingContextSnapshot({
  asOfMs:nowMs,latestRun:run,quoteSnapshot:quotes,
  latestNews:{...(newsStats||{}),captured_at_ms:lastNewsAttempt,rows:newsRows?.results||[]},
  latestAiAnalysis:ai,calendarSync,upcomingCalendar:calendarRows?.results||[],
  priceAnalysis,sourceHealth
 });
 return json(context);
}
export default {
 async scheduled(controller,env,ctx){const ts=Date.now(),run=String(ts);ctx.waitUntil(collect(env,ts).catch(async error=>{const code=String(error?.message||"COLLECT_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,100)||"COLLECT_FAILED";try{await env.DB.prepare("UPDATE global_monitor_runs SET completed_at_ms=?,status='FAILED',note_code=? WHERE run_id=?").bind(Date.now(),code,run).run();}catch{}}));},
 async fetch(req,env){const u=new URL(req.url);if(req.method!=="GET")return json({error:"METHOD_NOT_ALLOWED"},405);
 if(u.pathname==="/health"){const [run,cnt,h,n,ai,calendar,sync]=await Promise.all([env.DB.prepare("SELECT * FROM global_monitor_runs ORDER BY started_at_ms DESC LIMIT 1").first(),env.DB.prepare("SELECT COUNT(*) n FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots)").first(),env.DB.prepare("SELECT COUNT(DISTINCT symbol) n,MAX(captured_at_ms) t FROM global_daily_bars").first(),env.DB.prepare("SELECT COUNT(*) n,MAX(captured_at_ms) t FROM global_macro_news").first(),env.DB.prepare("SELECT analyzed_at_ms,status,model_id,headline_count,error_code FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first(),env.DB.prepare("SELECT COUNT(*) n FROM global_macro_calendar WHERE scheduled_date>=date('now','-1 day')").first(),env.DB.prepare("SELECT last_attempt_ms,last_success_ms,last_event_count,error_code FROM global_calendar_sync_state WHERE id=1").first()]);return json({service:"mofid-cross-asset-watch",schedule:"*/15 * * * *",lastRun:run||null,latestQuotes:cnt?.n||0,dailyHistorySymbols:h?.n||0,dailyHistoryUpdatedAt:h?.t||null,newsCount:n?.n||0,newsUpdatedAt:n?.t||null,lastAIAnalysis:ai||null,upcomingCalendarEvents:calendar?.n||0,calendarSync:sync||null,liveOrdersEnabled:false});}
 if(u.pathname==="/latest"){const r=await env.DB.prepare("SELECT * FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots) ORDER BY symbol").all();return json({rows:r.results||[]});}
 if(u.pathname==="/calendar"){const limit=Math.max(1,Math.min(100,Number(u.searchParams.get("limit"))||50));const rows=await env.DB.prepare("SELECT event_id,source_id,source_url,event_name,event_category,country_code,scheduled_date,scheduled_at_ms,time_zone,time_precision,status,captured_at_ms FROM global_macro_calendar WHERE scheduled_date>=date('now','-1 day') ORDER BY scheduled_date,CASE WHEN scheduled_at_ms IS NULL THEN 1 ELSE 0 END,scheduled_at_ms LIMIT ?").bind(limit).all();return json({rows:rows.results||[]});}
 if(u.pathname==="/sources"){const r=await env.DB.prepare("SELECT source_id,source_url,source_name,tier,category,last_attempt_ms,last_success_ms,last_item_count,last_accepted_count,error_code,updated_at_ms FROM global_macro_source_status ORDER BY CASE WHEN tier='PRIMARY' THEN 0 ELSE 1 END,source_name").all();return json({rows:r.results||[]});}
  if(u.pathname==="/news"){const n=Math.max(1,Math.min(100,Number(u.searchParams.get("limit"))||50)),r=await env.DB.prepare("SELECT * FROM global_macro_news ORDER BY COALESCE(published_at_ms,captured_at_ms) DESC LIMIT ?").bind(n).all();return json({rows:r.results||[]});}
 if(u.pathname==="/ai-analysis"){const r=await env.DB.prepare("SELECT * FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first();return json(r||{status:"NOT_ANALYZED_YET"});}
 if(u.pathname==="/analysis")return json(await getAnalysis(env));
 if(u.pathname==="/trading-context")return await tradingContext(env);
 return json({error:"NOT_FOUND"},404);}
};