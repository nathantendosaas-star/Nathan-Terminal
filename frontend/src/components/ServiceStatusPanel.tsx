import { useCallback, useEffect, useState } from "react";

type ServiceState = "checking" | "online" | "configured" | "unavailable" | "not-configured" | "error";
type Service = { name: string; detail: string; state: ServiceState };
const API = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

async function readStatus(path: string) {
  const token = sessionStorage.getItem("nt_access_token") || "";
  const response = await fetch(`${API}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

type GeminiModel = "gemini-3.8-flash" | "gemini-3.6-flash";
type Props = { geminiModel: GeminiModel; geminiModelSaving: boolean; geminiModelError: string; onGeminiModelChange: (model: GeminiModel) => void };

export default function ServiceStatusPanel({ geminiModel, geminiModelSaving, geminiModelError, onGeminiModelChange }: Props) {
  const [services, setServices] = useState<Service[]>([
    { name: "Backend API", detail: "Checking health endpoint", state: "checking" },
    { name: "Supabase PostgreSQL", detail: "Checking authenticated database-backed session endpoint", state: "checking" },
    { name: "Gemini", detail: "Checking server-side configuration", state: "checking" },
    { name: "Gemini Forecasting", detail: "Checking sequential forecast feature and kill switch", state: "checking" },
  ]);
  const [checkedAt, setCheckedAt] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    setBusy(true);
    const results = await Promise.allSettled([
      readStatus("/health"),
      readStatus("/api/v1/sessions/current"),
      readStatus("/api/v1/analysis/status"),
      readStatus("/api/v1/forecasts/llm/monitoring"),
    ]);
    const [backend, database, gemini, forecast] = results;
    const next: Service[] = [
      { name: "Backend API", state: backend.status === "fulfilled" ? "online" : "unavailable", detail: backend.status === "fulfilled" ? `Healthy · ${backend.value.version ?? "API responding"}` : backend.reason instanceof Error ? backend.reason.message : "Health check failed" },
      { name: "Supabase PostgreSQL", state: database.status === "fulfilled" ? "online" : "unavailable", detail: database.status === "fulfilled" ? "Database-backed session endpoint responded" : database.reason instanceof Error ? database.reason.message : "Database check failed" },
      { name: "Gemini", state: gemini.status === "fulfilled" ? (gemini.value.configured ? "configured" : "not-configured") : "error", detail: gemini.status === "fulfilled" ? (gemini.value.configured ? `API key configured · ${gemini.value.model}` : "GEMINI_API_KEY is not configured") : "Gemini status endpoint unavailable" },
      { name: "Gemini Forecasting", state: forecast.status === "fulfilled" ? (forecast.value.enabled ? "configured" : "not-configured") : "error", detail: forecast.status === "fulfilled" ? (forecast.value.enabled ? `Enabled · ${forecast.value.daily_tokens ?? 0} tokens used today · kill switch ${forecast.value.kill_switch_active ? "ACTIVE" : "off"}` : `Disabled by server · kill switch ${forecast.value.kill_switch_active ? "ACTIVE" : "off"}`) : "Gemini forecast status endpoint unavailable" },
    ];
    setServices(next);
    setCheckedAt(new Date().toLocaleTimeString());
    setBusy(false);
  }, []);
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 30000); return () => window.clearInterval(timer); }, [refresh]);
  return <div className="service-status-panel">
    <section className="panel service-status-card">
      <div className="panel-head"><div><div className="panel-kicker">SYSTEM HEALTH</div><h2>Service connections</h2></div><button className="outline-btn service-refresh" disabled={busy} onClick={() => void refresh()}>{busy ? "Checking…" : "Refresh status ↻"}</button></div>
      <p className="service-status-intro">Live checks refresh every 30 seconds. Database status is inferred from a database-backed API request. Gemini reports key configuration, not a live model-generation test.</p>
      <div className="service-grid">{services.map(service => <div className="service-row" key={service.name}><span className={`service-dot ${service.state}`}/><div><b>{service.name}</b><small>{service.detail}</small></div><strong className={`service-state ${service.state}`}>{service.state === "online" ? "ONLINE" : service.state === "configured" ? "CONFIGURED" : service.state === "not-configured" ? "NOT SET" : service.state === "checking" ? "CHECKING" : service.state === "unavailable" ? "UNAVAILABLE" : "ERROR"}</strong></div>)}</div>
      <div className="service-checked">Last checked: {checkedAt || "Checking…"}</div>
    </section>
    <section className="panel service-status-card"><div className="panel-kicker">AI MODEL PREFERENCES</div><h2>Gemini model</h2><p className="service-status-intro">Choose the model used by both AI Analyst and General Agent market chat. Your selection is saved on the backend and applies to the next request.</p><label className="ai-question-label" htmlFor="settings-gemini-model">ACTIVE GEMINI MODEL</label><select id="settings-gemini-model" className="gemini-model-select" value={geminiModel} disabled={geminiModelSaving} onChange={event => onGeminiModelChange(event.target.value as GeminiModel)}><option value="gemini-3.8-flash">Gemini 3.8 Flash · Default</option><option value="gemini-3.6-flash">Gemini 3.6 Flash · Alternative</option></select>{geminiModelSaving && <small role="status">Saving model selection…</small>}{geminiModelError && <div className="analysis-empty error" role="alert">{geminiModelError}</div>}<p className="analysis-disclaimer">Sequential Forecast LLM has its own separately configured model and is not changed by this preference.</p></section>
    <section className="panel service-status-card"><div className="panel-kicker">APPLICATION CONFIGURATION</div><h2>Deployment settings</h2><div className="service-config-list"><div><b>Frontend</b><span>Vercel · VITE_API_BASE_URL</span></div><div><b>Backend</b><span>Render · HTTPS API</span></div><div><b>Database</b><span>Supabase PostgreSQL · private app schema</span></div><div><b>Trading execution</b><span>Manual only · no broker order placement</span></div></div></section>
  </div>;
}
