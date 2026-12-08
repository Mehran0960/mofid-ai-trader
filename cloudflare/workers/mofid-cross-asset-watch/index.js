const SYMBOLS = [
["GC=F","Gold futures","precious_metals"],["SI=F","Silver futures","precious_metals"],
["CL=F","WTI crude","energy"],["BZ=F","Brent crude","energy"],["HG=F","Copper futures","metals"],
["DX-Y.NYB","US Dollar Index","fx"],["^GSPC","S&P 500","equities"],["^NDX","Nasdaq 100","equities"],
["^VIX","VIX","volatility"],["^TNX","US 10Y yield","rates"],["EURUSD=X","EUR/USD","fx"],
["USDJPY=X","USD/JPY","fx"],["USDCNY=X","USD/CNY","fx"],["^N225","Nikkei 225","equities"],["BTC-USD","Bitcoin","crypto"]
];
const FEEDS=[
["fed_monetary","https://www.federalreserve.gov/feeds/press_monetary.xml"],
["bls_economic_data","https://www.bls.gov/feed/bls_latest.rss"],
["global_macro","https://news.google.com/rss/search?q=%22Federal+Reserve%22+OR+FOMC+OR+%22interest+rate%22+OR+CPI+OR+PCE+OR+%22Treasury+yield%22+OR+payrolls&hl=en-US&gl=US&ceid=US:en"],
["commodities","https://news.google.com/rss/search?q=gold+OR+bullion+OR+XAU+OR+silver+OR+%22crude+oil%22+OR+OPEC+OR+Brent+OR+WTI+OR+%22natural+gas%22&hl=en-US&gl=US&ceid=US:en"],
["geopolitics","https://news.google.com/rss/search?q=Iran+OR+Israel+OR+%22Strait+of+Hormuz%22+OR+%22Red+Sea%22+OR+sanctions+OR+Ukraine+OR+Taiwan+OR+%22military+escalation%22&hl=en-US&gl=US&ceid=US:en"],
["iran_economy","https://news.google.com/rss/search?q=%D8%A8%D9%88%D8%B1%D8%B3+%D8%A7%DB%8C%D8%B1%D8%A7%D9%86+OR+%D9%82%DB%8C%D9%85%D8%AA+%D8%AF%D9%84%D8%A7%D8%B1+OR+%D9%86%D8%B1%D8%AE+%D8%A7%D8%B1%D8%B2+OR+%D8%B5%D9%86%D8%AF%D9%88%D9%82+%D8%B7%D9%84%D8%A7+OR+%D8%A8%D8%A7%D9%86%DA%A9+%D9%85%D8%B1%DA%A9%D8%B2%DB%8C+OR+%D8%AA%D8%AD%D8%B1%DB%8C%D9%85+OR+%D8%AA%D9%86%D8%B4+%D9%86%D8%B8%D8%A7%D9%85%DB%8C&hl=fa&gl=IR&ceid=IR:fa"]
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
async function fetchNews(ts){
 const out=[];
 for(const [id,url] of FEEDS){try{const body=await (await get(url)).text();const items=body.split("<item>").slice(1,26);for(const block of items){const x=block.split("</item>")[0],title=getTag(x,"title"),link=getTag(x,"link"),p=Date.parse(getTag(x,"pubDate")),source=getTag(x,"source"),snippet=dec(getTag(x,"description").replace(/<[^>]*>/g," ").replace(/\s+/g," ")).slice(0,1200);if(!title||!/^https?:\/\//i.test(link))continue;if(Number.isFinite(p)&&(p>ts+300000||ts-p>14*86400000))continue;out.push({id,link,title:title.slice(0,500),snippet,source:source.slice(0,100)||null,published:Number.isFinite(p)?p:null,captured:ts});}}catch{}}
 return out;
}
const AI_MODEL="@cf/meta/llama-3.1-8b-instruct-fp8-fast";
async function runNewsAI(env,ts){
 const latest=await env.DB.prepare("SELECT analyzed_at_ms FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first();
 if(latest?.analyzed_at_ms && ts-Number(latest.analyzed_at_ms)<30*60000)return "COOLDOWN";
 const rows=await env.DB.prepare("SELECT title,snippet,source,url,published_at_ms FROM global_macro_news WHERE COALESCE(published_at_ms,captured_at_ms)>=? ORDER BY COALESCE(published_at_ms,captured_at_ms) DESC LIMIT 12").bind(ts-36*3600000).all();
 const headlines=rows.results||[];
 if(!headlines.length)return "NO_HEADLINES";
 if(!env.AI || typeof env.AI.run!=="function"){
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,error_code) VALUES(?,?,?,?,'AI_BINDING_MISSING')").bind(ts,AI_MODEL,"UNAVAILABLE",headlines.length).run();
  return "AI_BINDING_MISSING";
 }
 const context=await getAnalysis(env).catch(()=>({status:"UNCONFIRMED",globalRegime:"UNCONFIRMED",assets:{}}));
 const selectedSymbols=["GC=F","SI=F","CL=F","BZ=F","DX-Y.NYB","^GSPC","^NDX","^VIX","^TNX","BTC-USD"];
 const marketQuotes=await env.DB.prepare("SELECT symbol,price,previous_close,change_pct,currency,market_state,status,quote_time_ms FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots)").all();
 const quoteMap=new Map((marketQuotes.results||[]).map(x=>[x.symbol,x]));
 const assets={};
 for(const symbol of selectedSymbols){
  const item=context.assets?.[symbol];
  const q=quoteMap.get(symbol);
  assets[symbol]={
   name:item?.name||q?.display_name||symbol,
   group:item?.group||"OTHER",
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
  global_regime:context.globalRegime||"UNCONFIRMED",
  price_context:assets,
  headlines:headlines.slice(0,8).map((x,i)=>({
   id:i+1,
   title:String(x.title||"").slice(0,220),
   publisher:String(x.source||"unknown").slice(0,70),
   published_at:x.published_at_ms?new Date(Number(x.published_at_ms)).toISOString():null,
   snippet:String(x.snippet||"").replace(/<[^>]*>/g," ").slice(0,180)
  }))
 };
 const system=[
  "You are a cautious cross-asset event analyst. Use only the supplied headlines, snippets and market data.",
  "Never invent facts, values, release outcomes, probabilities, dates or source details. A headline is not proof.",
  "Separate confirmed facts from conditional interpretation. A market quote marked CLOSED_LAST_QUOTE or old by more than 90 minutes is not live evidence.",
  "For any headline that lacks enough detail, set all unsupported impacts to UNCERTAIN and confidence below 0.4.",
  "Require independent corroboration before calling a geopolitical report confirmed. Distinguish an opinion/prediction from an official central-bank decision.",
  "Return one compact JSON object only. Use Persian for summary_fa, reason_fa, risks_fa and missing_evidence_fa.",
  "Required schema: {\"market_regime\":\"RISK_ON|RISK_OFF|MIXED|UNCONFIRMED\",\"summary_fa\":\"short Persian summary\",\"events\":[{\"headline_id\":1,\"category\":\"MONETARY_POLICY|INFLATION|GROWTH|GEOPOLITICS|ENERGY|COMMODITIES|FX|RATES|EQUITIES|CRYPTO|OTHER\",\"horizon\":\"INTRADAY|DAYS|WEEKS|UNSPECIFIED\",\"impacts\":{\"gold\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"oil\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"usd\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"risk_assets\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"iran_fx\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"tehran_equities\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\",\"crypto\":\"BULLISH|BEARISH|NEUTRAL|UNCERTAIN\"},\"confidence\":0.0,\"reason_fa\":\"brief evidence-based interpretation\"}],\"risks_fa\":[\"...\"],\"missing_evidence_fa\":[\"...\"],\"action\":\"NO_AUTOMATED_TRADE\"}.",
  "Use at most 4 events and at most 3 risks/missing-evidence items. Refer only to supplied headline_id values. Do not output URLs or repeat full headlines."
 ].join(" ");
 try{
  const result=await env.AI.run(AI_MODEL,{messages:[{role:"system",content:system},{role:"user",content:"Analyze cautiously. This is monitoring context only, not an order instruction:\n"+JSON.stringify(input)}],max_tokens:700,temperature:0.1,response_format:{type:"json_object"}});
  let parsed=result?.response && typeof result.response==="object" ? result.response : null;
  const raw=typeof result?.response==="string" ? result.response : (typeof result?.choices?.[0]?.message?.content==="string" ? result.choices[0].message.content : (parsed?JSON.stringify(parsed):String(result?.output_text??result?.result?.response??"")));
  if(!parsed){
   const first=raw.indexOf("{"),last=raw.lastIndexOf("}");
   if(first>=0&&last>first){try{parsed=JSON.parse(raw.slice(first,last+1));}catch{}}
  }
  if(!parsed||typeof parsed!=="object"||!Array.isArray(parsed.events)){
   const fallbackEvents=headlines.slice(0,4).map(row=>{
    const headlineText=String(row.title||"")+" "+String(row.snippet||"");
    const category=/\\b(Fed|Federal Reserve|FOMC|ECB|central bank|interest rate|rate hike|rate cut)\\b/i.test(headlineText)?"MONETARY_POLICY":
      /\\b(CPI|PCE|inflation|consumer prices|producer prices|payrolls|employment)\\b/i.test(headlineText)?"INFLATION":
      /\\b(Iran|Israel|military|missile|war|sanction|Hormuz|Red Sea|Ukraine|Taiwan|escalation)\\b/i.test(headlineText)?"GEOPOLITICS":
      /\\b(OPEC|Brent|WTI|crude|oil|gas)\\b/i.test(headlineText)?"ENERGY":
      /\\b(gold|bullion|silver|copper|commodity|commodities)\\b/i.test(headlineText)?"COMMODITIES":
      /\\b(currency|dollar|euro|yen|yuan|FX|forex)\\b/i.test(headlineText)?"FX":
      /\\b(stock|equities|Nasdaq|S&P|shares|market index)\\b/i.test(headlineText)?"EQUITIES":"OTHER";
    return {headline:row.title,source:row.source||"unknown",source_url:row.url,published_at_ms:row.published_at_ms??null,category,horizon:"UNSPECIFIED",
      impacts:{gold:"UNCERTAIN",oil:"UNCERTAIN",usd:"UNCERTAIN",risk_assets:"UNCERTAIN",iran_fx:"UNCERTAIN",tehran_equities:"UNCERTAIN",crypto:"UNCERTAIN"},
      confidence:0,interpretation_fa:"خروجی تحلیلی معتبر تولید نشد؛ این مورد فقط از روی تیتر دسته‌بندی شده و اثر بازار آن تأیید نشده است."};
   });
   const fallback={as_of:new Date(ts).toISOString(),evidence_scope:"HEADLINES_ONLY_RULES_FALLBACK",market_regime:"UNCONFIRMED",
    summary_fa:"مدل تحلیل خروجی ساختاریافته و معتبر نداد. تیترهای اخیر فقط برای پایش و دسته‌بندی ثبت شدند؛ هیچ اثر قیمتی یا اقدام معاملاتی از آنها استنتاج نشده است.",
    events:fallbackEvents,risks_fa:["تیتر خبر به‌تنهایی وقوع رویداد یا شدت آن را اثبات نمی‌کند.","جهت اثر بر دارایی‌ها تا تأیید با داده مستقل نامشخص است."],
    missing_evidence_fa:["متن کامل و تأیید مستقل خبر","واکنش قیمت و حجم در بازار مرتبط و ابزار معاملاتی ایران"],action:"NO_AUTOMATED_TRADE"};
   await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,analysis_json,error_code) VALUES(?,?,?,?,?,?)")
    .bind(ts,AI_MODEL,"FALLBACK_RULES",headlines.length,JSON.stringify(fallback),"MODEL_OUTPUT_INVALID_RULES_FALLBACK").run();
   return "FALLBACK_RULES";
  }
  const categories=["MONETARY_POLICY","INFLATION","GROWTH","GEOPOLITICS","ENERGY","COMMODITIES","FX","RATES","EQUITIES","CRYPTO","OTHER"];
  const directions=["BULLISH","BEARISH","NEUTRAL","UNCERTAIN"];
  const horizons=["INTRADAY","DAYS","WEEKS","UNSPECIFIED"];
  const events=parsed.events.slice(0,4).map(event=>{
   const id=Number(event?.headline_id);
   const eventUrl=String(event?.source_url||"");
   const eventTitle=String(event?.headline||event?.title||"").trim();
   const source=(Number.isInteger(id)&&id>=1&&id<=Math.min(headlines.length,8))?headlines[id-1]:
    (headlines.find(row=>eventUrl&&String(row.url||"")===eventUrl)||
     headlines.find(row=>eventTitle&&(String(row.title||"").trim()===eventTitle||
       String(row.title||"").includes(eventTitle)||eventTitle.includes(String(row.title||"")))));
   if(!source)return null;
   const rawImpacts=event?.impacts||{};
   const impacts={};
   for(const key of ["gold","oil","usd","risk_assets","iran_fx","tehran_equities","crypto"]){
    impacts[key]=directions.includes(rawImpacts[key])?rawImpacts[key]:"UNCERTAIN";
   }
   const confidence=Number(event?.confidence);
   return {
    headline:source.title,
    source:source.source||"unknown",
    source_url:source.url,
    published_at_ms:source.published_at_ms??null,
    category:categories.includes(event?.category)?event.category:"OTHER",
    horizon:horizons.includes(event?.horizon)?event.horizon:"UNSPECIFIED",
    impacts,
    confidence:Number.isFinite(confidence)?Math.max(0,Math.min(1,confidence)):0,
    interpretation_fa:typeof event?.reason_fa==="string"?event.reason_fa.trim().slice(0,350):"شواهد کافی برای تفسیر دقیق وجود ندارد."
   };
  }).filter(Boolean);
  const regime=["RISK_ON","RISK_OFF","MIXED","UNCONFIRMED"].includes(parsed.market_regime)?parsed.market_regime:"UNCONFIRMED";
  const list=(value)=>Array.isArray(value)?value.filter(x=>typeof x==="string").slice(0,3).map(x=>x.trim().slice(0,240)):[];
  const safe={
   as_of:new Date(ts).toISOString(),
   evidence_scope:"HEADLINES_SNIPPETS_AND_MARKET_QUOTES",
   market_regime:regime,
   summary_fa:typeof parsed.summary_fa==="string"?parsed.summary_fa.trim().slice(0,700):"داده کافی برای جمع‌بندی معتبر وجود ندارد.",
   events,
   risks_fa:list(parsed.risks_fa),
   missing_evidence_fa:list(parsed.missing_evidence_fa),
   action:"NO_AUTOMATED_TRADE"
  };
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,analysis_json) VALUES(?,?,?,?,?)").bind(ts,AI_MODEL,"OK",headlines.length,JSON.stringify(safe).slice(0,30000)).run();
  return "OK";
 }catch(error){
  const code=String(error?.message||"AI_INFERENCE_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,100);
  await env.DB.prepare("INSERT INTO global_ai_analysis(analyzed_at_ms,model_id,status,headline_count,error_code) VALUES(?,?,?,?,?)").bind(ts,AI_MODEL,"ERROR",headlines.length,code).run();
  return "ERROR_"+code;
 }
}async function collect(env,ts){
 const run=String(ts);
 await env.DB.prepare("INSERT OR REPLACE INTO global_monitor_runs(run_id,started_at_ms,status,requested_symbols) VALUES(?,?,'RUNNING',?)").bind(run,ts,SYMBOLS.length).run();
 const quotes=[];
 for(let i=0;i<SYMBOLS.length;i+=5)quotes.push(...await Promise.all(SYMBOLS.slice(i,i+5).map(x=>quote(x,ts))));
 await env.DB.batch(quotes.map(x=>env.DB.prepare("INSERT OR REPLACE INTO global_market_snapshots(captured_at_ms,symbol,display_name,group_name,price,previous_close,change_pct,currency,market_state,quote_time_ms,interval,source,status,error_code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)").bind(x.captured,x.symbol,x.name,x.group,x.price,x.previous,x.changePct,x.currency,x.marketState,x.quoteTime,"15m",x.source,x.status,x.error)));
 const old=await env.DB.prepare("SELECT symbol,MAX(captured_at_ms) updated FROM global_daily_bars GROUP BY symbol").all(),m=new Map((old.results||[]).map(x=>[x.symbol,Number(x.updated)]));
 const due=SYMBOLS.filter(x=>!m.has(x[0])||ts-m.get(x[0])>20*3600000).slice(0,2);let bars=0,historyOK=0;
 for(let i=0;i<due.length;i+=4){const chunk=await Promise.all(due.slice(i,i+4).map(async item=>{try{return await daily(item,ts);}catch{return [];}}));for(const rows of chunk){if(!rows.length)continue;historyOK++;bars+=rows.length;const stmts=rows.map(x=>env.DB.prepare("INSERT INTO global_daily_bars(symbol,bar_time_ms,trade_date,open,high,low,close,volume,captured_at_ms,source) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol,bar_time_ms) DO UPDATE SET open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume,captured_at_ms=excluded.captured_at_ms,source=excluded.source").bind(x.symbol,x.time,x.date,x.o,x.h,x.l,x.c,x.v,x.captured,SOURCE));for(let j=0;j<stmts.length;j+=80)await env.DB.batch(stmts.slice(j,j+80));}}
 const lastNews=await env.DB.prepare("SELECT MAX(captured_at_ms) t FROM global_macro_news").first();let headlines=[];
 if(!lastNews?.t||ts-Number(lastNews.t)>15*60000){headlines=await fetchNews(ts);const stmts=headlines.map(x=>env.DB.prepare("INSERT OR IGNORE INTO global_macro_news(article_id,feed_id,title,source,url,published_at_ms,captured_at_ms,snippet) VALUES(?,?,?,?,?,?,?,?)").bind(x.link,x.id,x.title,x.source,x.link,x.published,x.captured,x.snippet));for(let i=0;i<stmts.length;i+=80)await env.DB.batch(stmts.slice(i,i+80));}
 const ok=quotes.filter(x=>["FRESH","CLOSED_LAST_QUOTE"].includes(x.status)).length,failed=quotes.length-ok,status=ok>=Math.ceil(SYMBOLS.length*.7)?"OK":"DEGRADED";
 await env.DB.prepare("UPDATE global_monitor_runs SET completed_at_ms=?,status=?,successful_symbols=?,failed_symbols=?,daily_bars_updated=?,news_items=?,note_code=? WHERE run_id=?").bind(Date.now(),status,ok,failed,bars,headlines.length,"daily_history_ok_"+historyOK+"_of_"+due.length,run).run();
 let aiStatus="NOT_RUN";try{aiStatus=await runNewsAI(env,ts);}catch{aiStatus="FAILED";}
 if(new Date(ts).getUTCHours()===3&&new Date(ts).getUTCMinutes()<15){const cut=ts-180*86400000;await env.DB.batch([env.DB.prepare("DELETE FROM global_market_snapshots WHERE captured_at_ms<?").bind(cut),env.DB.prepare("DELETE FROM global_monitor_runs WHERE started_at_ms<?").bind(cut),env.DB.prepare("DELETE FROM global_macro_news WHERE captured_at_ms<?").bind(ts-90*86400000)]);}
 return {status,ok,failed,historyOK,historyDue:due.length,bars,headlines:headlines.length,aiStatus};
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
export default {
 async scheduled(controller,env,ctx){const ts=Date.now(),run=String(ts);ctx.waitUntil(collect(env,ts).catch(async error=>{const code=String(error?.message||"COLLECT_FAILED").replace(/[^A-Z0-9_.-]/gi,"").slice(0,100)||"COLLECT_FAILED";try{await env.DB.prepare("UPDATE global_monitor_runs SET completed_at_ms=?,status='FAILED',note_code=? WHERE run_id=?").bind(Date.now(),code,run).run();}catch{}}));},
 async fetch(req,env){const u=new URL(req.url);if(req.method!=="GET")return json({error:"METHOD_NOT_ALLOWED"},405);
 if(u.pathname==="/health"){const [run,cnt,h,n,ai]=await Promise.all([env.DB.prepare("SELECT * FROM global_monitor_runs ORDER BY started_at_ms DESC LIMIT 1").first(),env.DB.prepare("SELECT COUNT(*) n FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots)").first(),env.DB.prepare("SELECT COUNT(DISTINCT symbol) n,MAX(captured_at_ms) t FROM global_daily_bars").first(),env.DB.prepare("SELECT COUNT(*) n,MAX(captured_at_ms) t FROM global_macro_news").first(),env.DB.prepare("SELECT analyzed_at_ms,status,model_id,headline_count,error_code FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first()]);return json({service:"mofid-cross-asset-watch",schedule:"*/15 * * * *",lastRun:run||null,latestQuotes:cnt?.n||0,dailyHistorySymbols:h?.n||0,dailyHistoryUpdatedAt:h?.t||null,newsCount:n?.n||0,newsUpdatedAt:n?.t||null,lastAIAnalysis:ai||null,liveOrdersEnabled:false});}
 if(u.pathname==="/latest"){const r=await env.DB.prepare("SELECT * FROM global_market_snapshots WHERE captured_at_ms=(SELECT MAX(captured_at_ms) FROM global_market_snapshots) ORDER BY symbol").all();return json({rows:r.results||[]});}
 if(u.pathname==="/news"){const n=Math.max(1,Math.min(100,Number(u.searchParams.get("limit"))||50)),r=await env.DB.prepare("SELECT * FROM global_macro_news ORDER BY COALESCE(published_at_ms,captured_at_ms) DESC LIMIT ?").bind(n).all();return json({rows:r.results||[]});}
 if(u.pathname==="/ai-analysis"){const r=await env.DB.prepare("SELECT * FROM global_ai_analysis ORDER BY analyzed_at_ms DESC LIMIT 1").first();return json(r||{status:"NOT_ANALYZED_YET"});}
 if(u.pathname==="/analysis")return json(await getAnalysis(env));
 return json({error:"NOT_FOUND"},404);}
};