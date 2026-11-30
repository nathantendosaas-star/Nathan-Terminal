import { useEffect, useState } from "react";
import { fetchCandles, fetchForecast, type Candle, type ForecastResponse, type TechnicalAnalysis } from "./lib/marketData";
import { Activity, BarChart3, BrainCircuit, BriefcaseBusiness, CandlestickChart, ChevronDown, CircleHelp, Command, Compass, Globe2, LayoutDashboard, Menu, Newspaper, Settings2, ShieldCheck, Star, TrendingDown, TrendingUp, X } from "lucide-react";
import MarketChart from "./components/MarketChart";
import { connectBinanceKlineStream } from "./lib/binanceStream";
import KronosForecastChart from "./components/KronosForecastChart";
import LlmForecastPanel from "./components/LlmForecastPanel";
import { fetchGeminiStatus, requestGeminiAnalysis, selectGeminiModel, type GeminiAnalysisResponse } from "./lib/aiAnalyst";
import TradeDesk from "./components/TradeDesk";
import MonitoringPanel from "./components/MonitoringPanel";
import NewsPanel from "./components/NewsPanel";
import ThesisReviewPanel from "./components/ThesisReviewPanel";
import { fetchCurrentSession, startMarketSession, stopMarketSession, type MarketSession } from "./lib/sessions";
import ServiceStatusPanel from "./components/ServiceStatusPanel";
import { getTrades, type Trade } from "./lib/trading";

const nav = [
  { section: "WORKSPACE", items: [{name:"Overview",icon:LayoutDashboard},{name:"Markets",icon:Globe2},{name:"Forecasts",icon:CandlestickChart},{name:"AI Analyst",icon:BrainCircuit}] },
  { section: "RESEARCH", items: [{name:"News",icon:Newspaper},{name:"Watchlist",icon:Star}] },
  { section: "EXECUTION", items: [{name:"Trade Desk",icon:BriefcaseBusiness},{name:"Monitoring",icon:Activity},{name:"Thesis Review",icon:BrainCircuit}] },
];
const markets = [
 {key:"BTCUSDT",label:"BTC / USDT",provider:"binance" as const},
 {key:"ETHUSDT",label:"ETH / USDT",provider:"binance" as const},
 {key:"SOLUSDT",label:"SOL / USDT",provider:"binance" as const},
 {key:"AAPL",label:"AAPL · Apple",provider:"twelvedata" as const},
 {key:"NVDA",label:"NVDA · NVIDIA",provider:"twelvedata" as const},
 {key:"GOOGL",label:"GOOGL · Alphabet",provider:"twelvedata" as const},
];
const watch = [{symbol:"BTC",name:"Bitcoin",price:"65,890.40",change:"+2.84%",up:true},{symbol:"ETH",name:"Ethereum",price:"3,421.18",change:"+1.26%",up:true},{symbol:"SOL",name:"Solana",price:"148.62",change:"−0.73%",up:false},{symbol:"NVDA",name:"NVIDIA",price:"142.87",change:"+0.91%",up:true},{symbol:"GOOGL",name:"Alphabet",price:"178.22",change:"+0.64%",up:true}];
export default function App(){
 const [active,setActive]=useState("Overview");
 const [sidebarOpen,setSidebarOpen]=useState(true);
 const [promptStatus,setPromptStatus]=useState<"idle"|"sending"|"sent"|"failed">("idle");
 const [marketKey,setMarketKey]=useState("BTCUSDT");
 const [interval,setIntervalValue]=useState("1h");
 const [candles,setCandles]=useState<Candle[]>([]);
 const [marketError,setMarketError]=useState("");
 const [streamStatus,setStreamStatus]=useState<"idle"|"connecting"|"connected"|"disconnected"|"error">("idle");
 const [loading,setLoading]=useState(true);
 const [technical,setTechnical]=useState<TechnicalAnalysis|null>(null);
 const [forecast,setForecast]=useState<ForecastResponse|null>(null);
 const [forecastLoading,setForecastLoading]=useState(false);
 const [forecastError,setForecastError]=useState("");
 const [geminiConfigured,setGeminiConfigured]=useState<boolean|null>(null);
 const [geminiModel,setGeminiModel]=useState("gemini-3.8-flash");
 const [geminiModelSaving,setGeminiModelSaving]=useState(false);
 const [geminiQuestion,setGeminiQuestion]=useState("Give me a balanced market read: trend, momentum, volatility, key levels, bull/base/bear scenarios and what would invalidate each scenario.");
 const [geminiResult,setGeminiResult]=useState<GeminiAnalysisResponse|null>(null);
 const [geminiLoading,setGeminiLoading]=useState(false);
 const [geminiError,setGeminiError]=useState("");
 const [session,setSession]=useState<MarketSession|null>(null);
 const [sessionReady,setSessionReady]=useState(false);
 const [sessionBusy,setSessionBusy]=useState(false);
 const [sessionError,setSessionError]=useState("");
 const [trades,setTrades]=useState<Trade[]>([]);
 const [tradeJournalError,setTradeJournalError]=useState("");
 const selectedMarket=markets.find(m=>m.key===marketKey)??markets[0];
 useEffect(()=>{if(active!=="Overview")return;getTrades().then(rows=>{setTrades(rows);setTradeJournalError("");}).catch(error=>setTradeJournalError(error instanceof Error?error.message:"Trade journal unavailable."));},[active]);
 const openPositions=trades.filter(trade=>trade.status==="OPEN").length;
 const closedTrades=trades.filter(trade=>trade.status==="CLOSED");
 const realizedPnl=closedTrades.reduce((total,trade)=>total+(trade.realized_pnl??0),0);
 useEffect(()=>{
  let cancelled=false;
  const syncSession=()=>fetchCurrentSession()
   .then(result=>{if(!cancelled){setSession(result.session);setSessionError("");setSessionReady(true);}})
   .catch(error=>{if(!cancelled){setSessionError(error instanceof Error?error.message:"Unable to load session status.");setSessionReady(true);}});
  syncSession();
  const statusTimer=window.setInterval(syncSession,15000);
  return ()=>{cancelled=true;window.clearInterval(statusTimer);};
 },[]);
 useEffect(()=>{
  let cancelled=false;
  let stopStream:(()=>void)|null=null;
  let refreshId:number|undefined;
  if(!sessionReady){setLoading(true);return ()=>{cancelled=true;};}
  const sessionActive=session?.status==="ACTIVE";
  const loadCandles=()=>{
   setLoading(true);
   fetchCandles(selectedMarket.key,interval,100,selectedMarket.provider)
    .then(result=>{if(!cancelled){setCandles(result.candles);setTechnical(result.technical_analysis);setMarketError("");}})
    .catch(error=>{if(!cancelled){setCandles([]);setTechnical(null);setMarketError(error instanceof Error?error.message:"Market data unavailable.");}})
    .finally(()=>{if(!cancelled)setLoading(false);});
  };
  setCandles([]);setTechnical(null);setMarketError("");setStreamStatus("idle");
  if(!sessionActive){setLoading(false);return ()=>{cancelled=true;};}
  loadCandles();
  if(sessionActive&&selectedMarket.provider==="binance"){
   stopStream=connectBinanceKlineStream(selectedMarket.key,interval,(incoming)=>{
    if(cancelled)return;
    setCandles(previous=>{
     const next=[...previous];
     const index=next.findIndex(c=>c.time===incoming.time);
     if(index>=0)next[index]=incoming;else next.push(incoming);
     return next.slice(-500);
    });
   },setStreamStatus);
  }else if(sessionActive){
   refreshId=window.setInterval(loadCandles,60000);
  }
  return ()=>{cancelled=true;if(refreshId!==undefined)window.clearInterval(refreshId);stopStream?.();};
 },[sessionReady,session?.id,session?.status,marketKey,interval,selectedMarket.key,selectedMarket.provider]);
 const handleStartSession=async()=>{setSessionBusy(true);setSessionError("");try{const result=await startMarketSession(interval);setSession(result.session);setIntervalValue(result.session?.interval??interval);}catch(error){setSessionError(error instanceof Error?error.message:"Unable to start session.");}finally{setSessionBusy(false);}};
 const handleStopSession=async()=>{if(!session)return;setSessionBusy(true);setSessionError("");try{const result=await stopMarketSession(session.id);setSession(result.session);}catch(error){setSessionError(error instanceof Error?error.message:"Unable to stop session.");}finally{setSessionBusy(false);}};
 const generateForecast=()=>{setForecastLoading(true);setForecastError("");setForecast(null);fetchForecast(selectedMarket.key,interval,selectedMarket.provider,24).then(setForecast).catch(error=>setForecastError(error instanceof Error?error.message:"Kronos forecast unavailable.")).finally(()=>setForecastLoading(false));};
 useEffect(()=>{fetchGeminiStatus().then(status=>{setGeminiConfigured(status.configured);setGeminiModel(status.model);}).catch(()=>setGeminiConfigured(false));},[]);
 const changeGeminiModel=(model:"gemini-3.8-flash"|"gemini-3.6-flash")=>{setGeminiModelSaving(true);setGeminiError("");selectGeminiModel(model).then(setGeminiModel).catch(error=>setGeminiError(error instanceof Error?error.message:"Unable to change Gemini model.")).finally(()=>setGeminiModelSaving(false));};
 const runGeminiAnalysis=()=>{setGeminiLoading(true);setPromptStatus("sending");setGeminiError("");setGeminiResult(null);requestGeminiAnalysis(selectedMarket.key,interval,selectedMarket.provider,geminiQuestion).then(result=>{setGeminiResult(result);setPromptStatus("sent");}).catch(error=>{setPromptStatus("failed");setGeminiError(error instanceof Error?error.message:"Gemini analysis unavailable.");}).finally(()=>setGeminiLoading(false));};
 const isLive=session?.status==="ACTIVE"&&candles.length>0;
 const latestPrice=isLive?candles[candles.length-1].close:null;
 return <div className={`app-shell ${sidebarOpen?"sidebar-open":"sidebar-closed"}`}><aside className="sidebar"><div className="brand"><div className="brand-mark"><Command size={18}/></div><div><b>NATHAN<span> TERMINAL</span></b><small>PERSONAL INTELLIGENCE</small></div></div><button className="workspace"><div className="workspace-icon">N</div><div><b>Personal Workspace</b><small>Free tier · On demand</small></div><ChevronDown size={15}/></button><div className="nav-groups">{nav.map(group=><div className="nav-group" key={group.section}><p>{group.section}</p>{group.items.map(item=><button key={item.name} onClick={()=>{setActive(item.name);if(window.matchMedia("(max-width: 900px)").matches)setSidebarOpen(false);}} className={active===item.name?"nav-item active":"nav-item"}><item.icon size={17}/>{item.name}{item.name==="Monitoring"&&<i/>}</button>)}</div>)}</div><div className="sidebar-bottom"><button className={active==="Settings"?"nav-item active":"nav-item"} onClick={()=>{setActive("Settings");if(window.matchMedia("(max-width: 900px)").matches)setSidebarOpen(false);}}><Settings2 size={17}/>Settings</button><div className="user-card"><div className="avatar">NS</div><div><b>Nathan Scales</b><small>Personal account</small></div><CircleHelp size={16}/></div></div></aside>{sidebarOpen&&<button className="sidebar-backdrop" aria-label="Close navigation" onClick={()=>setSidebarOpen(false)}/>}
 <main className="main"><header className="topbar"><button className="sidebar-toggle" aria-label={sidebarOpen?"Close navigation":"Open navigation"} onClick={()=>setSidebarOpen(v=>!v)}>{sidebarOpen?<X size={19}/>:<Menu size={19}/>}</button><div className="crumb"><span>TERMINAL</span><b>/</b>{active.toUpperCase()}</div><div className="top-actions"><div className="market-status"><span/> API POLLING <em>{isLive?"LIVE":"PAUSED"}</em></div><div className="session-status"><span className={session?.status==="ACTIVE"?"active":""}/>{!sessionReady?"SESSION SYNC":session?.status==="ACTIVE"?"SESSION ACTIVE · UNTIL "+new Date(session.expires_at).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"}):session?.status==="EXPIRED"?"SESSION EXPIRED":"SESSION STOPPED"}</div>{session?.status==="ACTIVE"?<button className="session-action stop" disabled={sessionBusy} onClick={handleStopSession}>{sessionBusy?"Stopping…":"Stop session"}</button>:<button className="session-action" disabled={!sessionReady||sessionBusy} onClick={handleStartSession}>{sessionBusy?"Starting…":"Start 8h session"}</button>}<div className="date-label">{new Date().toLocaleDateString("en-GB",{weekday:"short",day:"2-digit",month:"short",year:"numeric"}).toUpperCase()}</div></div></header>
 <div className={`content page-${active.toLowerCase().replace(/\s+/g,"-")}`}><div className="page-heading"><div><div className="eyebrow">PERSONAL MARKET INTELLIGENCE</div><h1>{active==="Overview"?"Market overview":active}</h1><p>{active==="Overview"?"Your markets at a glance. Research, forecast, then decide.":pageDescription(active)}</p></div>{active==="Overview"&&<button className="range-btn" onClick={()=>setActive("Markets")}>Explore markets <ChevronDown size={14}/></button>}</div>
 {active==="Trade Desk"?<TradeDesk symbol={selectedMarket.key}/>:active==="Monitoring"?<MonitoringPanel symbol={selectedMarket.key} price={latestPrice} timestamp={candles.length?candles[candles.length-1].close_time:null} source={selectedMarket.provider==="binance"?"binance_spot":"twelve_data"}/>:active==="News"?<NewsPanel/>:active==="Thesis Review"?<ThesisReviewPanel/>:active==="Settings"?<ServiceStatusPanel/>:<>
 <div className="notice"><ShieldCheck size={16}/><span><b>Research mode</b> — {session?.status==="ACTIVE"?"Session is active. Public market candles refresh every 60 seconds; subscriptions stop when you stop the session or it reaches eight hours.":"TradingView charts remain available independently. Start an 8-hour session to activate backend market-data polling for technical analysis and research; API polling stays off when stopped."} Watchlist and portfolio figures remain illustrative.</span></div>{sessionError&&<div className="session-error" role="alert">{sessionError}</div>}
 <section className="metric-grid"><Metric label="PORTFOLIO VALUE" value="$0.00" change="Starting balance not configured" neutral/><Metric label="REALIZED P&L" value={formatCurrency(realizedPnl)} change={closedTrades.length+" completed Trade Desk entries"} up={realizedPnl>=0} neutral={realizedPnl===0}/><Metric label="OPEN POSITIONS" value={String(openPositions).padStart(2,"0")} change={trades.length+" journal entries"} neutral/><Metric label="CLOSED TRADES" value={String(closedTrades.length).padStart(2,"0")} change="Calculated from recorded exits" neutral/></section>{tradeJournalError&&<div className="session-error" role="alert">{tradeJournalError}</div>}
 <section className="dashboard-grid"><div className="panel chart-panel"><div className="panel-head"><div><div className="panel-kicker">MARKET OVERVIEW · OHLCV</div><h2>{selectedMarket.label} <span className="live-pill">TRADINGVIEW</span></h2></div><div className="chart-controls"><select aria-label="Market" value={marketKey} onChange={e=>setMarketKey(e.target.value)}>{markets.map(m=><option key={m.key} value={m.key}>{m.label}</option>)}</select><select aria-label="Timeframe" value={interval} disabled={session?.status==="ACTIVE"} onChange={e=>setIntervalValue(e.target.value)}>{["1m","5m","15m","30m","1h","4h","1d","1w","1M"].map(v=><option key={v} value={v}>{v}</option>)}</select></div></div><div className="price-line"><strong>TradingView</strong><small>Live chart · {interval} timeframe · {selectedMarket.provider==="binance"?"Crypto":"Equities"} market</small></div><div className="chart-wrap candlestick-wrap"><MarketChart symbol={selectedMarket.key} interval={interval}/></div><div className="chart-foot"><span><i className="legend-dot"/> TradingView live market feed</span><span>Charting by TradingView · market data availability may vary</span></div></div>
 <div className="panel watch-panel"><div className="panel-head"><div><div className="panel-kicker">YOUR UNIVERSE</div><h2>Watchlist</h2></div><button className="text-btn" onClick={()=>setActive("Watchlist")}>View all <span>↗</span></button></div><div className="watch-table">{watch.map(x=><div className="watch-row" key={x.symbol}><div className="asset-icon">{x.symbol.slice(0,1)}</div><div className="asset-name"><b>{x.symbol}</b><small>{x.name}</small></div><div className="asset-price"><b>{x.price}</b><small className={x.up?"positive":"negative"}>{x.change}</small></div><div className={x.up?"trend up":"trend down"}>{x.up?<TrendingUp size={17}/>:<TrendingDown size={17}/>}</div></div>)}</div></div></section>
 <section className="panel technical-panel"><div className="panel-head"><div><div className="panel-kicker">QUANTITATIVE TOOLKIT</div><h2>Technical analysis <span className="live-pill">{technical?"CALCULATED":"WAITING"}</span></h2></div><BarChart3 size={18} className="muted-icon"/></div>{technical?<><div className="technical-grid"><AnalysisValue label="RSI (14)" value={technical.rsi_14===null?"—":technical.rsi_14.toFixed(2)} hint={technical.rsi_14===null?"Need more candles":technical.rsi_14>=70?"Above 70":technical.rsi_14<=30?"Below 30":"Between 30 and 70"}/><AnalysisValue label="MACD HISTOGRAM" value={technical.macd.histogram===null?"—":technical.macd.histogram.toFixed(2)} hint="MACD 12 / 26 / 9"/><AnalysisValue label="EMA 20" value={formatPrice(technical.moving_averages.ema_20)} hint="Exponential average"/><AnalysisValue label="EMA 50" value={formatPrice(technical.moving_averages.ema_50)} hint="Exponential average"/><AnalysisValue label="SMA 20" value={formatPrice(technical.moving_averages.sma_20)} hint="Simple average"/><AnalysisValue label="SMA 50" value={formatPrice(technical.moving_averages.sma_50)} hint="Simple average"/><AnalysisValue label="SUPPORT" value={formatPrice(technical.support?.price??null)} hint={technical.support?technical.support.distance_from_close_pct.toFixed(2)+"% from close":"No confirmed swing low"}/><AnalysisValue label="RESISTANCE" value={formatPrice(technical.resistance?.price??null)} hint={technical.resistance?technical.resistance.distance_from_close_pct.toFixed(2)+"% from close":"No confirmed swing high"}/></div><div className="structure-line"><span>MARKET STRUCTURE</span><b>{technical.market_structure.replace(/_/g," ").toUpperCase()}</b><small>ATR (14): {formatPrice(technical.atr_14)}</small></div><p className="analysis-disclaimer">Historical indicators only. Swing levels require two candles on each side for confirmation; no trade signal is generated.</p></>:<div className="analysis-empty">{marketError||"Waiting for live OHLCV candles. At least 51 candles are recommended for all displayed averages."}</div>}</section><section className="bottom-grid"><div className="panel forecast-workspace"><div className="panel-head"><div><div className="panel-kicker">MODEL INTELLIGENCE</div><h2>Forecast workspace</h2></div><BrainCircuit size={18} className="muted-icon"/></div>{forecastError&&<div className="analysis-empty error">{forecastError}</div>}{forecast&&<><div className="chart-foot"><span>HISTORICAL <i className="legend-dot"/></span><span style={{color:"#6c9ee8"}}>KRONOS FORECAST · {forecast.forecast_count} CANDLES</span></div><div className="chart-wrap"><KronosForecastChart historical={forecast.historical_candles} predicted={forecast.forecast_candles}/></div><div className="structure-line"><span>{forecast.model} · {forecast.device?.toUpperCase()??"DEVICE N/A"}</span><b>{forecast.inference_ms} ms</b><small>{forecast.process_peak_memory_mb===null?"Memory unavailable":forecast.process_peak_memory_mb+" MB peak RSS"}</small></div><p className="analysis-disclaimer">{forecast.disclaimer}</p></>}<button className="outline-btn" disabled={forecastLoading||!isLive} onClick={generateForecast}>{forecastLoading?"Loading Kronos-mini…":forecast?"Regenerate forecast":"Generate Kronos forecast"} <span>→</span></button><LlmForecastPanel symbol={selectedMarket.key} provider={selectedMarket.provider} timeframe={interval} historicalCandles={candles} isLive={isLive}/></div><div className="panel news-preview"><div className="panel-head"><div><div className="panel-kicker">RESEARCH FEED</div><h2>Latest intelligence</h2></div><Newspaper size={18} className="muted-icon"/></div><div className="empty-state"><div className="empty-icon"><Compass size={22}/></div><div><b>News feed not connected</b><p>Market headlines and event context will populate after RSS sources are added.</p></div></div><button className="outline-btn" onClick={()=>setActive("News")}>Open news <span>→</span></button></div></section>
 <section className="panel ai-analyst-panel" id="ai-analyst"><div className="panel-head"><div><div className="panel-kicker">GEMINI · AI RESEARCH</div><h2>AI Analyst <span className={geminiConfigured?"live-pill":"live-pill ai-unconfigured"}>{geminiConfigured===null?"CHECKING":geminiConfigured?"CONNECTED":"NOT CONFIGURED"}</span></h2></div><BrainCircuit size={19} className="muted-icon"/></div><p className="ai-intro">Ask Gemini to interpret the selected market using fresh OHLCV candles and calculated technical indicators. The API key stays on the backend.</p><div className="ai-context"><span>{selectedMarket.label}</span><span>{interval} timeframe</span><span>{selectedMarket.provider==="binance"?"Binance":"Twelve Data"} source</span><span>ACTIVE MODEL · {geminiModel}</span></div><label className="ai-question-label" htmlFor="gemini-model">GEMINI MODEL</label><select id="gemini-model" className="gemini-model-select" value={geminiModel} disabled={geminiConfigured!==true||geminiModelSaving} onChange={event=>changeGeminiModel(event.target.value as "gemini-3.8-flash"|"gemini-3.6-flash")}><option value="gemini-3.8-flash">Gemini 3.8 Flash · Default</option><option value="gemini-3.6-flash">Gemini 3.6 Flash · Alternative</option></select><label className="ai-question-label" htmlFor="gemini-question">YOUR RESEARCH QUESTION</label><textarea id="gemini-question" className="ai-question" value={geminiQuestion} maxLength={1200} onChange={event=>setGeminiQuestion(event.target.value)} placeholder="What stands out in the current market structure?"/><button className="primary-btn ai-submit" disabled={geminiLoading||!geminiQuestion.trim()||geminiConfigured!==true||!isLive} onClick={runGeminiAnalysis}>{geminiLoading?"Sending prompt to Gemini…":"Send prompt to Gemini"} <span>→</span></button><div className={`prompt-status ${promptStatus}`} role="status">{promptStatus==="sending"?"Prompt sent — waiting for Gemini response…":promptStatus==="sent"?"Response received successfully.":promptStatus==="failed"?"Prompt failed. Check the error below.":"Prompt not sent yet."}</div>{geminiConfigured===false&&<div className="analysis-empty">Set GEMINI_API_KEY in the backend environment and restart the API to enable analysis. See backend/.env.gemini.example.</div>}{geminiError&&<div className="analysis-empty error">{geminiError}</div>}{geminiResult&&<div className="ai-result"><div className="ai-result-meta"><b>{geminiResult.symbol} · {geminiResult.interval}</b><span>{geminiResult.candles_analyzed} candles · {geminiResult.model}</span></div><div className="ai-result-copy">{geminiResult.analysis}</div><p className="analysis-disclaimer">{geminiResult.disclaimer}</p></div>}</section>
 </>}
 <footer> NATHAN TERMINAL <span>·</span> DECISION SUPPORT ONLY <span>·</span> NO AUTOMATED EXECUTION <span className="footer-right">BUILD 0.1.0</span></footer></div></main></div>
}
function pageDescription(page:string){const descriptions:Record<string,string>={Markets:"Live market prices, OHLCV charts and technical indicators.",Forecasts:"Kronos-mini forecasts, kept separate from historical candles.", "AI Analyst":"Send a research prompt to Gemini and review its response.",Watchlist:"Your tracked markets and instruments.",Settings:"Service connectivity, model availability and application status."};return descriptions[page]??"Your workspace for market research and decision support."; }
function formatCurrency(value:number){return value.toLocaleString("en-US",{style:"currency",currency:"USD",minimumFractionDigits:2,maximumFractionDigits:2});}
function formatPrice(value:number|null|undefined){return value===null||value===undefined?"—":value.toLocaleString("en-US",{maximumFractionDigits:2});}
function AnalysisValue({label,value,hint}:{label:string,value:string,hint:string}){return <div className="analysis-value"><span>{label}</span><b>{value}</b><small>{hint}</small></div>}
function Metric({label,value,change,up,neutral}:{label:string,value:string,change:string,up?:boolean,neutral?:boolean}){return <div className="metric panel"><div className="metric-label">{label}</div><div className="metric-value">{value}</div><div className={neutral?"metric-change muted":up?"metric-change positive":"metric-change negative"}>{up&&<TrendingUp size={13}/>} {change}</div></div>}
