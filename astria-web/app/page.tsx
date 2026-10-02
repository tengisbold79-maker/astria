"use client";
import { useEffect, useMemo, useRef, useState, useCallback } from "react";

type Auth = { token: string; userId: string } | null;
type Kpi = {
  contracts: number; obligations: number; due_soon: number;
  overdue: number; on_time_pct: number; attention: number;
};
type Deadline = {
  contract: string; party: string; task: string; clause: string;
  due: string; days_left: number; owner: string; source: string;
};
type Contract = {
  code: string; title: string; party: string; amount: number | null;
  currency: string | null; end_date: string | null; obligations: number;
  status: string; source: string;
};
type Diff = {
  clause: string; summary: string; old: string; new: string; material: boolean;
};
type Change = {
  amendment: string; base: string; amendment_id: string; base_id: string;
  n: number; material: boolean; diffs: Diff[];
};
type Impact = { title: string; doc_type: string; shared: number; concepts: string[] };
type Risk = {
  party: string; contract: string; clause: string; pct: number;
  amount: number | null; per_day: number | null; source: string;
};
type Obligation = {
  contract: string; task: string; kind: string; clause: string; owner: string;
  due_text: string | null; days_left: number | null; critical: boolean;
  contract_end: string | null; status: string; source: string;
};
type Check = {
  title: string; contract: string; clause: string; kind: string;
  owner: string; note: string; state: string;
};
type Compliance = {
  total: number; compliant: number; incomplete: number; violated: number;
  unknown: number; pct: number; checks: Check[];
};
type RiskItem = {
  party: string; contract: string; clause: string; type: string; label: string;
  severity: string; note: string; pct: number | null; days_left: number | null;
  impact_per_day: number | null; source: string;
};
type RiskSummary = {
  total: number; high: number; mid: number; low: number;
  by_type: { label: string; count: number }[]; items: RiskItem[];
};
type Msg = { role: "user" | "assistant"; content: string };

const API = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
const ADMIN = process.env.NEXT_PUBLIC_ADMIN_EMAIL || "it@company.mn";

const saveAuth = (t: string, u: string) => {
  localStorage.setItem("cg_token", t);
  localStorage.setItem("cg_user", u);
};
const loadAuth = (): Auth => {
  if (typeof window === "undefined") return null;
  const t = localStorage.getItem("cg_token");
  const u = localStorage.getItem("cg_user");
  return t && u ? { token: t, userId: u } : null;
};
const clearAuth = () => {
  localStorage.removeItem("cg_token");
  localStorage.removeItem("cg_user");
};

const money = (v: number | null | undefined, cur?: string | null) =>
  v == null ? "—" : `${Math.round(v).toLocaleString("en-US")}${cur === "USD" ? " $" : "₮"}`;

const STYLES = `
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');

:root {
  --nav: #0F1B34; --nav2: #1B2A4A; --navink: #E6ECF7; --navmut: #8296B8;
  --bg: #F4F6FB; --card: #FFFFFF; --ink: #15203A; --mut: #6B7796; --line: #E3E8F2;
  --brand: #2563EB; --brandhi: #1D4ED8; --brandlo: #EEF3FF;
  --red: #DC2626; --redlo: #FEF2F2;
  --amber: #D97706; --amberlo: #FFFBEB;
  --green: #059669; --greenlo: #ECFDF5;
  --violet: #7C3AED; --violetlo: #F5F3FF;
}
.cg { font-family:'Inter',system-ui,sans-serif; -webkit-font-smoothing:antialiased; }
.cg-mono { font-family:'IBM Plex Mono',monospace; }
.cg-card { background:var(--card); border:1px solid var(--line); border-radius:14px; }
.cg-field { width:100%; background:var(--card); border:1px solid var(--line);
  border-radius:10px; padding:10px 13px; font-size:14px; color:var(--ink); outline:none; }
.cg-field:focus { border-color:var(--brand); box-shadow:0 0 0 3px rgba(37,99,235,.12); }
.cg-field::placeholder { color:#9AA6C0; }
.cg-btn { background:var(--brand); color:#fff; border-radius:10px; font-size:14px; font-weight:500; }
.cg-btn:hover:not(:disabled) { background:var(--brandhi); }
.cg-btn:disabled { opacity:.5; }
.cg-nav { display:flex; align-items:center; gap:11px; padding:10px 13px; border-radius:10px;
  font-size:14px; color:var(--navmut); width:100%; text-align:left; }
.cg-nav:hover { background:var(--nav2); color:var(--navink); }
.cg-nav[data-on="1"] { background:var(--brand); color:#fff; }
.cg-pill { display:inline-flex; align-items:center; border-radius:999px;
  padding:3px 10px; font-size:11.5px; font-weight:500; }
.cg-row:hover { background:var(--bg); }
.cg-sc::-webkit-scrollbar { width:10px; height:10px; }
.cg-sc::-webkit-scrollbar-thumb { background:#CFD8E8; border-radius:6px;
  border:3px solid transparent; background-clip:padding-box; }
@keyframes cgp { 0%,100%{opacity:.3} 50%{opacity:1} }
.cg-dot { animation:cgp 1.3s ease-in-out infinite; }
.cg-dot:nth-child(2){animation-delay:.18s} .cg-dot:nth-child(3){animation-delay:.36s}
table.cg-t { width:100%; border-collapse:collapse; }
table.cg-t th { font-size:11.5px; font-weight:500; color:var(--mut); text-align:left;
  padding:9px 12px; border-bottom:1px solid var(--line); white-space:nowrap; }
table.cg-t td { font-size:13.5px; padding:11px 12px; border-bottom:1px solid var(--line);
  vertical-align:top; }
table.cg-t tr:last-child td { border-bottom:none; }
`;

function I({ n, s = 17 }: { n: string; s?: number }) {
  const p: Record<string, string> = {
    home: "M3 10.5 12 3l9 7.5M5 9.5V21h14V9.5",
    doc: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6",
    task: "M9 11l3 3 8-8M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11",
    shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
    swap: "M16 3h5v5M21 3l-7 7M8 21H3v-5M3 21l7-7",
    warn: "M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
    search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
    bell: "M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0",
    spark: "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z",
    send: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
    out: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
    menu: "M3 12h18M3 6h18M3 18h18",
    gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.9M4.6 9a1.7 1.7 0 0 0-.3-1.9",
    arrow: "M5 12h14M13 6l6 6-6 6",
  };
  return (
    <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={p[n] || ""} />
    </svg>
  );
}

const api = (u: string, t: string, o: RequestInit = {}) =>
  fetch(u, {
    ...o,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${t}`, ...(o.headers || {}) },
  });

function Login({ onAuth }: { onAuth: (t: string, u: string) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [pass, setPass] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const go = async () => {
    if (!email.trim() || !pass) return setErr("И-мэйл, нууц үгээ оруулна уу.");
    setBusy(true); setErr("");
    try {
      const r = await fetch(`${API}/auth/${mode}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password: pass }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "Нэвтэрч чадсангүй.");
      saveAuth(d.token, d.user_id); onAuth(d.token, d.user_id);
    } catch (e: unknown) {
      const m = e instanceof Error ? e.message : "Алдаа";
      setErr(m === "Failed to fetch" ? "Серверт холбогдож чадсангүй." : m);
    } finally { setBusy(false); }
  };

  return (
    <div className="cg" style={{ background: "var(--bg)", minHeight: "100vh" }}>
      <style dangerouslySetInnerHTML={{ __html: STYLES }} />
      <div className="flex min-h-screen items-center justify-center" style={{ padding: 24 }}>
        <div style={{ width: "100%", maxWidth: 400 }}>
          <div className="flex items-center justify-center" style={{ gap: 11, marginBottom: 8 }}>
            <div className="flex items-center justify-center"
              style={{ width: 40, height: 40, borderRadius: 11, background: "var(--brand)", color: "#fff" }}>
              <I n="shield" s={21} />
            </div>
            <div>
              <div style={{ fontSize: 20, fontWeight: 700, letterSpacing: "-.02em" }}>ContractGraph</div>
              <div style={{ fontSize: 11.5, color: "var(--mut)" }}>Smart Contract Intelligence</div>
            </div>
          </div>
          <div className="cg-card" style={{ padding: 26, marginTop: 22 }}>
            <div className="flex" style={{ gap: 4, borderBottom: "1px solid var(--line)", marginBottom: 20 }}>
              {(["login", "register"] as const).map((m) => (
                <button key={m} onClick={() => { setMode(m); setErr(""); }}
                  style={{
                    fontSize: 14, fontWeight: mode === m ? 600 : 400, padding: "9px 13px", marginBottom: -1,
                    color: mode === m ? "var(--ink)" : "var(--mut)",
                    borderBottom: `2px solid ${mode === m ? "var(--brand)" : "transparent"}`,
                  }}>
                  {m === "login" ? "Нэвтрэх" : "Бүртгүүлэх"}
                </button>
              ))}
            </div>
            <div className="space-y-3">
              <input className="cg-field" placeholder="name@company.mn" value={email}
                onChange={(e) => setEmail(e.target.value)} />
              <input className="cg-field" type="password" placeholder="••••••••" value={pass}
                onChange={(e) => setPass(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && go()} />
            </div>
            {err && (
              <div style={{ marginTop: 13, fontSize: 13, color: "var(--red)", background: "var(--redlo)",
                border: "1px solid #FBD5D5", borderRadius: 9, padding: "9px 12px" }}>{err}</div>
            )}
            <button className="cg-btn w-full" style={{ padding: "11px 0", marginTop: 18 }}
              onClick={go} disabled={busy}>
              {busy ? "Түр хүлээнэ үү…" : mode === "login" ? "Нэвтрэх" : "Бүртгүүлэх"}
            </button>
          </div>
          <p style={{ fontSize: 12.5, color: "var(--mut)", marginTop: 15, textAlign: "center" }}>
            Асуудал гарвал {ADMIN} хаягаар холбогдоно уу.
          </p>
        </div>
      </div>
    </div>
  );
}

function KpiCard({ label, value, sub, tone, icon }: {
  label: string; value: string | number; sub?: string; tone?: string; icon: string;
}) {
  const c: Record<string, [string, string]> = {
    red: ["var(--red)", "var(--redlo)"],
    amber: ["var(--amber)", "var(--amberlo)"],
    green: ["var(--green)", "var(--greenlo)"],
    violet: ["var(--violet)", "var(--violetlo)"],
  };
  const [fg, bg] = c[tone || ""] || ["var(--brand)", "var(--brandlo)"];
  return (
    <div className="cg-card" style={{ padding: "15px 17px", minWidth: 0 }}>
      <div className="flex items-center" style={{ gap: 9, marginBottom: 11 }}>
        <div className="flex items-center justify-center"
          style={{ width: 30, height: 30, borderRadius: 9, background: bg, color: fg, flexShrink: 0 }}>
          <I n={icon} s={16} />
        </div>
        <span style={{ fontSize: 12.5, color: "var(--mut)" }}>{label}</span>
      </div>
      <div style={{ fontSize: 27, fontWeight: 600, letterSpacing: "-.02em", lineHeight: 1 }}>{value}</div>
      {sub && <div style={{ fontSize: 11.5, color: "var(--mut)", marginTop: 7 }}>{sub}</div>}
    </div>
  );
}

function DueBadge({ d }: { d: number }) {
  const [txt, fg, bg] =
    d < 0 ? [`${Math.abs(d)} хоног хэтэрсэн`, "var(--red)", "var(--redlo)"]
      : d <= 7 ? [`${d} хоног`, "var(--red)", "var(--redlo)"]
        : d <= 30 ? [`${d} хоног`, "var(--amber)", "var(--amberlo)"]
          : [`${d} хоног`, "var(--green)", "var(--greenlo)"];
  return <span className="cg-pill" style={{ color: fg, background: bg }}>{txt}</span>;
}

function ContractGraphView({ g }: { g: Record<string, unknown> | null }) {
  if (!g) {
    return <div style={{ fontSize: 13, color: "var(--mut)", padding: "20px 4px" }}>
      Гэрээ оруулсны дараа граф энд зурагдана.
    </div>;
  }
  const parties = ((g.parties as string[]) || []).filter(Boolean);
  const obs = ((g.obligations as { clause: string; action: string }[]) || [])
    .filter((o) => o && o.clause);
  const refs = ((g.refs as string[]) || []).filter(Boolean);

  const nodes: { label: string; sub: string; tone: string }[] = [
    ...parties.slice(0, 2).map((p) => ({ label: p, sub: "Тал", tone: "var(--brand)" })),
    ...(g.amount ? [{ label: money(g.amount as number, g.currency as string), sub: "Дүн", tone: "var(--green)" }] : []),
    ...(g.end_date ? [{ label: String(g.end_date), sub: "Дуусах", tone: "var(--amber)" }] : []),
    ...obs.slice(0, 2).map((o) => ({ label: `заалт ${o.clause}`, sub: "Үүрэг", tone: "var(--violet)" })),
    ...refs.slice(0, 2).map((r) => ({ label: r, sub: "Холбоос", tone: "var(--mut)" })),
  ];

  const cx = 175, cy = 130, r = 96;
  return (
    <svg viewBox="0 0 350 260"
      style={{ width: "100%", maxWidth: 360, height: "auto", display: "block", margin: "0 auto" }}>
      {nodes.map((n, i) => {
        const a = (2 * Math.PI * i) / Math.max(nodes.length, 1) - Math.PI / 2;
        const x = cx + r * Math.cos(a), y = cy + r * Math.sin(a);
        const below = y > cy;
        return (
          <g key={i}>
            <line x1={cx} y1={cy} x2={x} y2={y} stroke="var(--line)" strokeWidth="1.4" />
            <circle cx={x} cy={y} r={15} fill="var(--card)" stroke={n.tone} strokeWidth="1.8" />
            <text x={x} y={y + 3.5} textAnchor="middle" fill={n.tone} fontSize="9" fontWeight="600">
              {n.sub.slice(0, 4)}
            </text>
            <text x={Math.min(Math.max(x, 48), 302)} y={below ? y + 31 : y - 22}
              textAnchor="middle" fill="var(--mut)" fontSize="9">
              {n.label.length > 20 ? n.label.slice(0, 19) + "…" : n.label}
            </text>
          </g>
        );
      })}
      <circle cx={cx} cy={cy} r={34} fill="var(--brand)" />
      <text x={cx} y={cy - 3} textAnchor="middle" fill="#fff" fontSize="10.5" fontWeight="600">
        {String(g.contract || "").slice(0, 11)}
      </text>
      <text x={cx} y={cy + 11} textAnchor="middle" fill="#C7D7FF" fontSize="8">
        Гэрээ
      </text>
    </svg>
  );
}


function MiniKpi({ label, value, sub, tone, icon }: {
  label: string; value: string | number; sub?: string; tone?: string; icon: string;
}) {
  const c: Record<string, [string, string]> = {
    red: ["var(--red)", "var(--redlo)"], amber: ["var(--amber)", "var(--amberlo)"],
    green: ["var(--green)", "var(--greenlo)"], violet: ["var(--violet)", "var(--violetlo)"],
  };
  const [fg, bg] = c[tone || ""] || ["var(--brand)", "var(--brandlo)"];
  return (
    <div className="cg-card" style={{ flex: "1 1 160px", minWidth: 150, padding: "13px 15px" }}>
      <div className="flex items-center" style={{ gap: 8, marginBottom: 9 }}>
        <div className="flex items-center justify-center"
          style={{ width: 27, height: 27, borderRadius: 8, background: bg, color: fg, flexShrink: 0 }}>
          <I n={icon} s={14} />
        </div>
        <span style={{ fontSize: 12, color: "var(--mut)" }}>{label}</span>
      </div>
      <div style={{ fontSize: 23, fontWeight: 600, letterSpacing: "-.02em", lineHeight: 1 }}>{value}</div>
      {sub && <div style={{ fontSize: 11, color: "var(--mut)", marginTop: 6 }}>{sub}</div>}
    </div>
  );
}

function Pill({ tone, children }: { tone: string; children: React.ReactNode }) {
  const c: Record<string, [string, string]> = {
    red: ["var(--red)", "var(--redlo)"], amber: ["var(--amber)", "var(--amberlo)"],
    green: ["var(--green)", "var(--greenlo)"], blue: ["var(--brand)", "var(--brandlo)"],
    gray: ["var(--mut)", "var(--bg)"],
  };
  const [fg, bg] = c[tone] || c.gray;
  return <span className="cg-pill" style={{ color: fg, background: bg }}>{children}</span>;
}

function Donut({ pct, parts }: { pct: number; parts: { label: string; n: number; tone: string }[] }) {
  const total = parts.reduce((s, p) => s + p.n, 0) || 1;
  const R = 52, C = 2 * Math.PI * R;
  let off = 0;
  const col: Record<string, string> = {
    green: "var(--green)", amber: "var(--amber)", red: "var(--red)", gray: "#CFD8E8",
  };
  return (
    <div className="flex items-center" style={{ gap: 18, flexWrap: "wrap" }}>
      <svg viewBox="0 0 140 140" style={{ width: 140, height: 140, flexShrink: 0 }}>
        <circle cx="70" cy="70" r={R} fill="none" stroke="var(--bg)" strokeWidth="15" />
        {parts.map((p, i) => {
          const len = (p.n / total) * C;
          const el = (
            <circle key={i} cx="70" cy="70" r={R} fill="none" stroke={col[p.tone] || "#CFD8E8"}
              strokeWidth="15" strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-off}
              transform="rotate(-90 70 70)" />
          );
          off += len;
          return el;
        })}
        <text x="70" y="68" textAnchor="middle" fontSize="21" fontWeight="600" fill="var(--ink)">{pct}%</text>
        <text x="70" y="84" textAnchor="middle" fontSize="9" fill="var(--mut)">Нийцсэн</text>
      </svg>
      <div className="space-y-2" style={{ minWidth: 130 }}>
        {parts.map((p, i) => (
          <div key={i} className="flex items-center justify-between" style={{ gap: 14 }}>
            <span className="flex items-center" style={{ gap: 7, fontSize: 12.5 }}>
              <span style={{ width: 9, height: 9, borderRadius: 3, background: col[p.tone] || "#CFD8E8" }} />
              {p.label}
            </span>
            <span style={{ fontSize: 12.5, fontWeight: 500 }}>{p.n}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function Bars({ data }: { data: { label: string; count: number }[] }) {
  const max = Math.max(...data.map((d) => d.count), 1);
  const tones = ["var(--red)", "var(--amber)", "var(--brand)", "var(--violet)", "#CFD8E8"];
  return (
    <div className="space-y-3">
      {data.map((d, i) => (
        <div key={i}>
          <div className="flex items-center justify-between" style={{ marginBottom: 5 }}>
            <span style={{ fontSize: 12.5 }}>{d.label}</span>
            <span style={{ fontSize: 12.5, fontWeight: 500 }}>{d.count}</span>
          </div>
          <div style={{ height: 7, background: "var(--bg)", borderRadius: 4, overflow: "hidden" }}>
            <div style={{ width: `${(d.count / max) * 100}%`, height: "100%",
              background: tones[i % tones.length], borderRadius: 4 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

function Toolbar({ q, setQ, value, setValue, options, placeholder }: {
  q: string; setQ: (v: string) => void; value: string; setValue: (v: string) => void;
  options: [string, string][]; placeholder: string;
}) {
  return (
    <div className="flex" style={{ gap: 10, marginBottom: 14, flexWrap: "wrap" }}>
      <input className="cg-field" style={{ flex: "1 1 220px", maxWidth: 320 }}
        placeholder={placeholder} value={q} onChange={(e) => setQ(e.target.value)} />
      <select className="cg-field" style={{ flex: "0 1 180px" }}
        value={value} onChange={(e) => setValue(e.target.value)}>
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
    </div>
  );
}

export default function Page() {
  const [auth, setAuth] = useState<Auth>(null);
  const [booting, setBooting] = useState(true);
  const [tab, setTab] = useState("home");
  const [navOpen, setNavOpen] = useState(false);

  const [kpi, setKpi] = useState<Kpi | null>(null);
  const [dls, setDls] = useState<Deadline[]>([]);
  const [cts, setCts] = useState<Contract[]>([]);
  const [graph, setGraph] = useState<Record<string, unknown> | null>(null);
  const [changes, setChanges] = useState<Change[]>([]);
  const [sel, setSel] = useState<Change | null>(null);
  const [impact, setImpact] = useState<Impact[]>([]);
  const [risks, setRisks] = useState<Risk[]>([]);
  const [obs, setObs] = useState<Obligation[]>([]);
  const [comp, setComp] = useState<Compliance | null>(null);
  const [rsum, setRsum] = useState<RiskSummary | null>(null);
  const [q1, setQ1] = useState("");
  const [f1, setF1] = useState("all");

  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [asking, setAsking] = useState(false);
  const [err, setErr] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => { setAuth(loadAuth()); setBooting(false); }, []);

  const logout = useCallback(() => { clearAuth(); setAuth(null); }, []);

  const get = useCallback(async (path: string) => {
    if (!auth) return null;
    try {
      const r = await api(`${API}${path}`, auth.token);
      if (r.status === 401) { logout(); return null; }
      if (!r.ok) return null;
      return await r.json();
    } catch { return null; }
  }, [auth, logout]);

  useEffect(() => {
    if (!auth) return;
    (async () => {
      const [k, d, c, g, ch, rk, ob, cp, rs] = await Promise.all([
        get("/dashboard/summary"), get("/dashboard/deadlines?days=45"),
        get("/contracts"), get("/contracts/graph"), get("/changes"), get("/risks"),
        get("/obligations"), get("/compliance"), get("/risks/summary"),
      ]);
      if (k) setKpi(k);
      if (d) setDls(d);
      if (c) setCts(c);
      if (g && g.length) setGraph(g[0]);
      if (ch) { setChanges(ch); if (ch.length) setSel(ch[0]); }
      if (rk) setRisks(rk);
      if (ob) setObs(ob);
      if (cp) setComp(cp);
      if (rs) setRsum(rs);
    })();
  }, [auth, get]);

  useEffect(() => {
    if (!sel) return;
    (async () => {
      const r = await get(`/changes/impact?doc_id=${encodeURIComponent(sel.base_id)}`);
      setImpact(r || []);
    })();
  }, [sel, get]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, asking]);

  const ask = async (text: string) => {
    if (!text.trim() || !auth || asking) return;
    setInput(""); setErr(""); setAsking(true);
    setMsgs((p) => [...p, { role: "user", content: text.trim() }]);
    try {
      const r = await api(`${API}/chat`, auth.token, {
        method: "POST", body: JSON.stringify({ conversation_id: null, message: text.trim() }),
      });
      if (r.status === 401) { logout(); return; }
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "Хариулт авч чадсангүй.");
      const last = (d.messages || []).filter((m: Msg) => m.role === "assistant").pop();
      setMsgs((p) => [...p, { role: "assistant", content: last?.content || "—" }]);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Алдаа гарлаа");
      setMsgs((p) => p.slice(0, -1));
    } finally { setAsking(false); }
  };

  const NAV = [
    ["home", "Нүүр", "home"], ["contracts", "Гэрээ", "doc"],
    ["obligations", "Үүрэг / Даалгавар", "task"],
    ["compliance", "Нийцэл (Compliance)", "shield"],
    ["risks", "Эрсдэл", "warn"], ["changes", "Өөрчлөлт & Нөлөөлөл", "swap"],
  ];

  const SUGGEST = [
    "Ирэх 30 хоногт ямар үүрэг дуусах вэ?",
    "Ямар гэрээнд автомат сунгалт байна вэ?",
    "Алдангийн санхүүгийн эрсдэл хэд вэ?",
    "Сүүлийн үед гэрээнүүдэд юу өөрчлөгдсөн бэ?",
  ];

  if (booting)
    return <div className="cg" style={{ background: "var(--bg)", minHeight: "100vh" }}>
      <style dangerouslySetInnerHTML={{ __html: STYLES }} />
      <div className="flex min-h-screen items-center justify-center"
        style={{ fontSize: 13, color: "var(--mut)" }}>Ачааллаж байна…</div>
    </div>;

  if (!auth) return <Login onAuth={(t, u) => setAuth({ token: t, userId: u })} />;

  return (
    <div className="cg flex" style={{ height: "100vh", background: "var(--bg)", color: "var(--ink)" }}>
      <style dangerouslySetInnerHTML={{ __html: STYLES }} />

      {navOpen && <div onClick={() => setNavOpen(false)} className="fixed inset-0 z-20 md:hidden"
        style={{ background: "rgba(15,27,52,.5)" }} />}

      <aside className={`${navOpen ? "flex" : "hidden"} md:flex fixed md:static inset-y-0 left-0 z-30 flex-col`}
        style={{ width: 232, background: "var(--nav)" }}>
        <div style={{ padding: "18px 16px 16px" }}>
          <div className="flex items-center" style={{ gap: 10 }}>
            <div className="flex items-center justify-center"
              style={{ width: 34, height: 34, borderRadius: 10, background: "var(--brand)", color: "#fff" }}>
              <I n="shield" s={18} />
            </div>
            <div>
              <div style={{ fontSize: 14.5, fontWeight: 600, color: "var(--navink)" }}>ContractGraph</div>
              <div style={{ fontSize: 10.5, color: "var(--navmut)" }}>Smart Contract Intelligence</div>
            </div>
          </div>
        </div>
        <nav style={{ padding: "0 10px" }} className="space-y-1">
          {NAV.map(([id, label, icon]) => (
            <button key={id} className="cg-nav" data-on={tab === id ? "1" : "0"}
              onClick={() => { setTab(id); setNavOpen(false); setQ1(""); setF1("all"); }}>
              <I n={icon} s={16} /> {label}
            </button>
          ))}
        </nav>
        <div className="flex-1" />
        <div style={{ padding: "0 10px 12px" }}>
          <button className="cg-nav" onClick={logout}><I n="out" s={16} /> Гарах</button>
        </div>
      </aside>

      <main className="flex flex-1 flex-col" style={{ minWidth: 0 }}>
        <header className="flex items-center"
          style={{ height: 58, background: "var(--card)", borderBottom: "1px solid var(--line)", padding: "0 18px", gap: 12 }}>
          <button className="md:hidden" onClick={() => setNavOpen(true)} style={{ color: "var(--mut)" }}>
            <I n="menu" s={19} />
          </button>
          <div style={{ position: "relative", flex: 1, maxWidth: 520 }}>
            <span style={{ position: "absolute", left: 12, top: "50%", transform: "translateY(-50%)", color: "#9AA6C0" }}>
              <I n="search" s={15} />
            </span>
            <input className="cg-field" style={{ paddingLeft: 35, background: "var(--bg)" }}
              placeholder="Гэрээ, байгууллага, үүрэг, хугацаагаар хайх…"
              value={input} onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") ask(input); }} />
          </div>
          <div className="flex-1" />
          <div style={{ color: "var(--mut)" }}><I n="bell" s={18} /></div>
          <div className="flex items-center justify-center"
            style={{ width: 32, height: 32, borderRadius: "50%", background: "var(--brandlo)", color: "var(--brand)", fontSize: 12.5, fontWeight: 600 }}>
            CG
          </div>
        </header>

        {err && (
          <div style={{ margin: "12px 18px 0", fontSize: 13, color: "var(--amber)", background: "var(--amberlo)",
            border: "1px solid #F6E0B5", borderRadius: 9, padding: "9px 12px" }}>
            {err}<button onClick={() => setErr("")} style={{ float: "right" }}>✕</button>
          </div>
        )}

        <div className="flex-1 cg-sc" style={{ overflowY: "auto", padding: "18px" }}>
          {tab === "changes" ? (
            <>
              <div style={{ fontSize: 21, fontWeight: 600, letterSpacing: "-.02em" }}>Өөрчлөлт & Нөлөөлөл</div>
              <p style={{ fontSize: 13.5, color: "var(--mut)", marginTop: 5, marginBottom: 16 }}>
                Гэрээнд орсон өөрчлөлт болон тэдгээрийн нөлөөллийг харуулна.
              </p>

              <div className="flex" style={{ gap: 14, flexWrap: "wrap" }}>
                <div className="cg-card" style={{ padding: "14px 17px", minWidth: 170 }}>
                  <div style={{ fontSize: 12.5, color: "var(--mut)" }}>Нийт өөрчлөлт</div>
                  <div style={{ fontSize: 25, fontWeight: 600, marginTop: 6 }}>{changes.length}</div>
                </div>
                <div className="cg-card" style={{ padding: "14px 17px", minWidth: 170 }}>
                  <div style={{ fontSize: 12.5, color: "var(--mut)" }}>Материаллаг өөрчлөлт</div>
                  <div style={{ fontSize: 25, fontWeight: 600, marginTop: 6, color: "var(--red)" }}>
                    {changes.filter((c) => c.material).length}
                  </div>
                </div>
                <div className="cg-card" style={{ padding: "14px 17px", minWidth: 170 }}>
                  <div style={{ fontSize: 12.5, color: "var(--mut)" }}>Нөлөөлсөн баримт</div>
                  <div style={{ fontSize: 25, fontWeight: 600, marginTop: 6 }}>{impact.length}</div>
                </div>
              </div>

              <div className="flex" style={{ gap: 14, marginTop: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
                <div className="cg-card" style={{ flex: "1 1 280px", minWidth: 260, padding: "14px 4px 8px" }}>
                  <div style={{ fontSize: 13, fontWeight: 600, padding: "0 13px 10px" }}>Сүүлийн өөрчлөлтүүд</div>
                  {changes.length === 0 ? (
                    <div style={{ fontSize: 13, color: "var(--mut)", padding: "6px 13px 14px" }}>
                      Нэмэлт өөрчлөлтийн баримт оруулсны дараа энд харагдана.
                    </div>
                  ) : changes.map((c, i) => (
                    <button key={i} onClick={() => setSel(c)} className="w-full text-left cg-row"
                      style={{
                        padding: "10px 13px", display: "block",
                        borderLeft: `3px solid ${sel === c ? "var(--brand)" : "transparent"}`,
                        background: sel === c ? "var(--brandlo)" : undefined,
                      }}>
                      <div className="flex items-center" style={{ gap: 7 }}>
                        <span className="cg-pill" style={{
                          color: c.material ? "var(--red)" : "var(--mut)",
                          background: c.material ? "var(--redlo)" : "var(--bg)",
                        }}>{c.material ? "Материаллаг" : "Бага"}</span>
                        <span style={{ fontSize: 11.5, color: "var(--mut)" }}>{c.n} заалт</span>
                      </div>
                      <div style={{ fontSize: 13.5, fontWeight: 500, marginTop: 5 }}>{c.amendment}</div>
                      <div style={{ fontSize: 12, color: "var(--mut)", marginTop: 2 }}>← {c.base}</div>
                    </button>
                  ))}
                </div>

                <div className="cg-card" style={{ flex: "2 1 420px", minWidth: 320, padding: "16px 18px" }}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 12 }}>
                    Өөрчлөлтийн дэлгэрэнгүй
                  </div>
                  {!sel ? (
                    <div style={{ fontSize: 13, color: "var(--mut)" }}>Зүүн талаас өөрчлөлт сонгоно уу.</div>
                  ) : (sel.diffs || []).filter((d) => d && d.clause).length === 0 ? (
                    <div style={{ fontSize: 13, color: "var(--mut)" }}>Заалтын харьцуулалт олдсонгүй.</div>
                  ) : (sel.diffs || []).filter((d) => d && d.clause).map((d, i) => (
                    <div key={i} style={{ marginBottom: 16 }}>
                      <div className="flex items-center" style={{ gap: 8, marginBottom: 8 }}>
                        <span className="cg-mono" style={{ fontSize: 12, color: "var(--brand)" }}>
                          заалт {d.clause}
                        </span>
                        {d.material && (
                          <span className="cg-pill" style={{ color: "var(--red)", background: "var(--redlo)" }}>
                            Материаллаг
                          </span>
                        )}
                      </div>
                      <div className="flex" style={{ gap: 10, flexWrap: "wrap" }}>
                        <div style={{ flex: "1 1 200px", background: "var(--bg)", border: "1px solid var(--line)",
                          borderRadius: 10, padding: "10px 12px" }}>
                          <div style={{ fontSize: 11, color: "var(--mut)", marginBottom: 5 }}>Өмнөх</div>
                          <div style={{ fontSize: 12.5, lineHeight: 1.6 }}>{d.old}</div>
                        </div>
                        <div style={{ flex: "1 1 200px", background: "var(--redlo)", border: "1px solid #FBD5D5",
                          borderRadius: 10, padding: "10px 12px" }}>
                          <div style={{ fontSize: 11, color: "var(--red)", marginBottom: 5 }}>Шинэ</div>
                          <div style={{ fontSize: 12.5, lineHeight: 1.6 }}>{d.new}</div>
                        </div>
                      </div>
                      {d.summary && (
                        <div style={{ marginTop: 9, fontSize: 12.5, color: "var(--red)",
                          background: "var(--redlo)", borderRadius: 8, padding: "8px 11px" }}>
                          Өөрчлөлт: {d.summary}
                        </div>
                      )}
                    </div>
                  ))}
                </div>

                <div className="cg-card" style={{ flex: "1 1 240px", minWidth: 230, padding: "16px 4px 10px" }}>
                  <div style={{ fontSize: 13, fontWeight: 600, padding: "0 14px 10px" }}>Нөлөөлөлд өртсөн</div>
                  {impact.length === 0 ? (
                    <div style={{ fontSize: 13, color: "var(--mut)", padding: "0 14px 12px" }}>
                      Холбоотой баримт олдсонгүй.
                    </div>
                  ) : impact.map((r, i) => (
                    <div key={i} className="cg-row" style={{ padding: "9px 14px" }}>
                      <div style={{ fontSize: 13, fontWeight: 500 }}>{r.title}</div>
                      <div style={{ fontSize: 11.5, color: "var(--mut)", marginTop: 3 }}>
                        {r.doc_type} · {r.shared} нийтлэг ойлголт
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : tab === "risks" ? (
            <>
              <div className="flex items-center" style={{ gap: 11 }}>
                <div className="flex items-center justify-center"
                  style={{ width: 36, height: 36, borderRadius: 10, background: "var(--redlo)", color: "var(--red)" }}>
                  <I n="warn" s={19} />
                </div>
                <div>
                  <div style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.02em" }}>Эрсдэл</div>
                  <div style={{ fontSize: 13, color: "var(--mut)", marginTop: 2 }}>
                    Гэрээнээс илэрсэн эрсдэл, зөрчил, санхүүгийн нөлөөллийг хянана.
                  </div>
                </div>
              </div>

              <div className="flex" style={{ gap: 12, flexWrap: "wrap", marginTop: 16 }}>
                <MiniKpi icon="task" label="Нийт эрсдэл" value={rsum?.total ?? "—"} />
                <MiniKpi icon="warn" label="Өндөр эрсдэл" value={rsum?.high ?? "—"} tone="red" />
                <MiniKpi icon="warn" label="Дунд эрсдэл" value={rsum?.mid ?? "—"} tone="amber" />
                <MiniKpi icon="shield" label="Бага эрсдэл" value={rsum?.low ?? "—"} tone="green" />
              </div>

              <div style={{ marginTop: 16 }}>
                <Toolbar q={q1} setQ={setQ1} value={f1} setValue={setF1}
                  placeholder="Эрсдэл хайх…"
                  options={[["all", "Бүх эрсдэл"], ["high", "Өндөр"], ["mid", "Дунд"], ["low", "Бага"]]} />
              </div>

              <div className="cg-card cg-sc" style={{ overflowX: "auto" }}>
                <table className="cg-t">
                  <thead><tr>
                    <th>№</th><th>Эрсдэлийн төрөл</th><th>Гэрээ</th><th>Тайлбар</th>
                    <th>Нөлөөлөл</th><th>Статус</th>
                  </tr></thead>
                  <tbody>
                    {!rsum || rsum.items.length === 0 ? (
                      <tr><td colSpan={6} style={{ color: "var(--mut)" }}>Эрсдэл илрээгүй.</td></tr>
                    ) : rsum.items
                      .filter((r) => f1 === "all" || r.severity === f1)
                      .filter((r) => !q1.trim() ||
                        (r.label + r.contract + r.note + r.party).toLowerCase().includes(q1.toLowerCase()))
                      .map((r, i) => (
                        <tr key={i} className="cg-row">
                          <td style={{ color: "var(--mut)" }}>{i + 1}</td>
                          <td>
                            <div className="flex items-center" style={{ gap: 7 }}>
                              <span style={{ color: r.severity === "high" ? "var(--red)"
                                : r.severity === "mid" ? "var(--amber)" : "var(--green)" }}>
                                <I n="warn" s={14} />
                              </span>
                              <span style={{ fontWeight: 500 }}>{r.label}</span>
                            </div>
                            <div style={{ fontSize: 11.5, color: "var(--mut)", marginTop: 3 }}>{r.party}</div>
                          </td>
                          <td className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>
                            {r.contract}
                            <div style={{ fontSize: 11.5, color: "var(--mut)" }}>заалт {r.clause}</div>
                          </td>
                          <td style={{ maxWidth: 260 }}>{r.note || "—"}</td>
                          <td>
                            {r.impact_per_day != null
                              ? <span style={{ color: "var(--red)", fontWeight: 500 }}>
                                  {money(r.impact_per_day, null)}<span style={{ fontSize: 11, color: "var(--mut)" }}> /хоног</span>
                                </span>
                              : r.pct ? `${r.pct}%`
                                : r.days_left != null ? `${r.days_left} хоног` : "—"}
                          </td>
                          <td>
                            <Pill tone={r.severity === "high" ? "red" : r.severity === "mid" ? "amber" : "green"}>
                              {r.severity === "high" ? "Өндөр" : r.severity === "mid" ? "Дунд" : "Бага"}
                            </Pill>
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              <div className="flex" style={{ gap: 14, marginTop: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
                <div className="cg-card" style={{ flex: "1 1 300px", minWidth: 280, padding: "15px 17px" }}>
                  <div style={{ fontSize: 13.5, fontWeight: 600, marginBottom: 13 }}>Эрсдэлийн төрлөөр</div>
                  {rsum && rsum.by_type.length > 0
                    ? <Bars data={rsum.by_type} />
                    : <div style={{ fontSize: 13, color: "var(--mut)" }}>Өгөгдөл байхгүй.</div>}
                </div>
                <div className="cg-card" style={{ flex: "1 1 300px", minWidth: 280, padding: "15px 17px" }}>
                  <div className="flex items-center" style={{ gap: 8, marginBottom: 11 }}>
                    <span style={{ color: "var(--brand)" }}><I n="spark" s={15} /></span>
                    <span style={{ fontSize: 13.5, fontWeight: 600 }}>AI-ийн зөвлөмж</span>
                  </div>
                  {!rsum || rsum.items.length === 0 ? (
                    <div style={{ fontSize: 13, color: "var(--mut)" }}>
                      Эрсдэл илэрсний дараа зөвлөмж энд харагдана.
                    </div>
                  ) : (
                    <ul className="space-y-2" style={{ fontSize: 12.5, lineHeight: 1.65 }}>
                      {rsum.items.slice(0, 4).map((r, i) => (
                        <li key={i} style={{ display: "flex", gap: 8 }}>
                          <span style={{ color: "var(--brand)" }}>•</span>
                          <span>
                            <b>{r.contract}</b> — {r.label.toLowerCase()}
                            {r.pct ? `, алданги ${r.pct}%` : ""}
                            {r.days_left != null && r.days_left < 0
                              ? `, ${Math.abs(r.days_left)} хоног хэтэрсэн` : ""}
                            . Заалт {r.clause}-г хянана уу.
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                  <button onClick={() => { setTab("home"); ask("Алдангийн санхүүгийн эрсдэл хэд вэ?"); }}
                    className="cg-field" style={{ marginTop: 13, fontSize: 12.5, color: "var(--brand)",
                      background: "var(--brandlo)", border: "1px solid #D8E3FF", cursor: "pointer" }}>
                    Бүх зөвлөмжийг харах →
                  </button>
                </div>
              </div>
            </>
          ) : tab === "compliance" ? (
            <>
              <div className="flex items-center" style={{ gap: 11 }}>
                <div className="flex items-center justify-center"
                  style={{ width: 36, height: 36, borderRadius: 10, background: "var(--brandlo)", color: "var(--brand)" }}>
                  <I n="shield" s={19} />
                </div>
                <div>
                  <div style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.02em" }}>Нийцэл (Compliance)</div>
                  <div style={{ fontSize: 13, color: "var(--mut)", marginTop: 2 }}>
                    Гэрээний нөхцөл, үүргүүд хугацаандаа биелж байгаа эсэхийг шалгана.
                  </div>
                </div>
              </div>

              <div className="flex" style={{ gap: 12, flexWrap: "wrap", marginTop: 16 }}>
                <MiniKpi icon="task" label="Нийт шалгалт" value={comp?.total ?? "—"} />
                <MiniKpi icon="shield" label="Нийцсэн" value={comp?.compliant ?? "—"}
                  sub={comp ? `${comp.pct}%` : ""} tone="green" />
                <MiniKpi icon="warn" label="Зөрчил / дутагдал" value={comp?.violated ?? "—"} tone="red" />
                <MiniKpi icon="task" label="Шалгах шаардлагатай" value={comp?.incomplete ?? "—"} tone="amber" />
              </div>

              <div style={{ marginTop: 16 }}>
                <Toolbar q={q1} setQ={setQ1} value={f1} setValue={setF1}
                  placeholder="Шалгах зүйл хайх…"
                  options={[["all", "Бүх төлөв"], ["compliant", "Нийцсэн"],
                    ["incomplete", "Дутуу"], ["violated", "Зөрчилтэй"]]} />
              </div>

              <div className="cg-card cg-sc" style={{ overflowX: "auto" }}>
                <table className="cg-t">
                  <thead><tr>
                    <th>№</th><th>Шалгах зүйл</th><th>Гэрээ</th><th>Төлөв</th>
                    <th>Хариуцагч</th><th>Тайлбар</th>
                  </tr></thead>
                  <tbody>
                    {!comp || comp.checks.length === 0 ? (
                      <tr><td colSpan={6} style={{ color: "var(--mut)" }}>
                        Гэрээ оруулсны дараа шалгалтууд энд харагдана.
                      </td></tr>
                    ) : comp.checks
                      .filter((c) => f1 === "all" || c.state === f1)
                      .filter((c) => !q1.trim() ||
                        (c.title + c.contract + c.owner).toLowerCase().includes(q1.toLowerCase()))
                      .map((c, i) => (
                        <tr key={i} className="cg-row">
                          <td style={{ color: "var(--mut)" }}>{i + 1}</td>
                          <td style={{ fontWeight: 500, maxWidth: 260 }}>{c.title}</td>
                          <td className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>
                            {c.contract}
                            <div style={{ fontSize: 11.5, color: "var(--mut)" }}>заалт {c.clause}</div>
                          </td>
                          <td>
                            <Pill tone={c.state === "violated" ? "red"
                              : c.state === "incomplete" ? "amber"
                                : c.state === "compliant" ? "green" : "gray"}>
                              {c.state === "violated" ? "Зөрчилтэй"
                                : c.state === "incomplete" ? "Дутуу"
                                  : c.state === "compliant" ? "Нийцсэн" : "Тодорхойгүй"}
                            </Pill>
                          </td>
                          <td>{c.owner}</td>
                          <td style={{ color: "var(--mut)", fontSize: 12.5 }}>{c.note || "—"}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              <div className="flex" style={{ gap: 14, marginTop: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
                <div className="cg-card" style={{ flex: "1 1 300px", minWidth: 280, padding: "15px 17px" }}>
                  <div className="flex items-center" style={{ gap: 8, marginBottom: 11 }}>
                    <span style={{ color: "var(--red)" }}><I n="warn" s={15} /></span>
                    <span style={{ fontSize: 13.5, fontWeight: 600 }}>Хамгийн ноцтой зөрчил</span>
                  </div>
                  {comp && comp.checks.filter((c) => c.state === "violated").length > 0 ? (
                    (() => {
                      const w = comp.checks.filter((c) => c.state === "violated")[0];
                      return (
                        <>
                          <div className="cg-mono" style={{ fontSize: 13, color: "var(--brand)" }}>
                            {w.contract} — заалт {w.clause}
                          </div>
                          <div style={{ fontSize: 13, marginTop: 7, lineHeight: 1.65 }}>{w.title}</div>
                          <button onClick={() => setTab("risks")} className="cg-btn"
                            style={{ marginTop: 13, padding: "8px 15px", fontSize: 12.5 }}>
                            Дэлгэрэнгүй
                          </button>
                        </>
                      );
                    })()
                  ) : (
                    <div style={{ fontSize: 13, color: "var(--mut)" }}>Зөрчил илрээгүй.</div>
                  )}
                </div>
                <div className="cg-card" style={{ flex: "1 1 300px", minWidth: 280, padding: "15px 17px" }}>
                  <div style={{ fontSize: 13.5, fontWeight: 600, marginBottom: 13 }}>Нийцлийн ерөнхий байдал</div>
                  {comp ? (
                    <Donut pct={comp.pct} parts={[
                      { label: "Нийцсэн", n: comp.compliant, tone: "green" },
                      { label: "Дутуу", n: comp.incomplete, tone: "amber" },
                      { label: "Зөрчилтэй", n: comp.violated, tone: "red" },
                      { label: "Тодорхойгүй", n: comp.unknown, tone: "gray" },
                    ]} />
                  ) : <div style={{ fontSize: 13, color: "var(--mut)" }}>Өгөгдөл байхгүй.</div>}
                </div>
              </div>
            </>
          ) : tab === "contracts" ? (
            <>
              <div className="flex items-center justify-between" style={{ flexWrap: "wrap", gap: 12 }}>
                <div className="flex items-center" style={{ gap: 11 }}>
                  <div className="flex items-center justify-center"
                    style={{ width: 36, height: 36, borderRadius: 10, background: "var(--brandlo)", color: "var(--brand)" }}>
                    <I n="doc" s={19} />
                  </div>
                  <div>
                    <div style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.02em" }}>Гэрээ</div>
                    <div style={{ fontSize: 13, color: "var(--mut)", marginTop: 2 }}>
                      Бүх гэрээг нэг дор харах, хайх, удирдах.
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex" style={{ gap: 12, flexWrap: "wrap", marginTop: 16 }}>
                <MiniKpi icon="doc" label="Нийт гэрээ" value={cts.length} />
                <MiniKpi icon="shield" label="Идэвхтэй" tone="green"
                  value={cts.filter((c) => c.status === "active").length} />
                <MiniKpi icon="warn" label="Дуусах гэж буй" tone="amber"
                  value={cts.filter((c) => c.status === "soon").length} />
                <MiniKpi icon="task" label="Дууссан" tone="red"
                  value={cts.filter((c) => c.status === "expired").length} />
              </div>

              <div style={{ marginTop: 16 }}>
                <Toolbar q={q1} setQ={setQ1} value={f1} setValue={setF1}
                  placeholder="Гэрээ хайх…"
                  options={[["all", "Бүх статус"], ["active", "Идэвхтэй"],
                    ["soon", "Дуусах гэж буй"], ["expired", "Дууссан"]]} />
              </div>

              <div className="cg-card cg-sc" style={{ overflowX: "auto" }}>
                <table className="cg-t">
                  <thead><tr>
                    <th>№</th><th>Гэрээний нэр</th><th>Байгууллага</th><th>Дүн</th>
                    <th>Хугацаа</th><th>Үүрэг</th><th>Статус</th>
                  </tr></thead>
                  <tbody>
                    {cts.length === 0 ? (
                      <tr><td colSpan={7} style={{ color: "var(--mut)" }}>
                        Гэрээний файл оруулсны дараа энд харагдана.
                      </td></tr>
                    ) : cts
                      .filter((c) => f1 === "all" || c.status === f1)
                      .filter((c) => !q1.trim() ||
                        (c.code + c.title + c.party).toLowerCase().includes(q1.toLowerCase()))
                      .map((c, i) => (
                        <tr key={i} className="cg-row">
                          <td style={{ color: "var(--mut)" }}>{i + 1}</td>
                          <td>
                            <div className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>{c.code}</div>
                            <div style={{ fontSize: 12.5, marginTop: 2 }}>{c.title}</div>
                          </td>
                          <td>{c.party}</td>
                          <td>{money(c.amount, c.currency)}</td>
                          <td style={{ fontSize: 12.5 }}>{c.end_date || "—"}</td>
                          <td>{c.obligations}</td>
                          <td>
                            <Pill tone={c.status === "expired" ? "red"
                              : c.status === "soon" ? "amber" : "green"}>
                              {c.status === "expired" ? "Дууссан"
                                : c.status === "soon" ? "Дуусах гэж буй" : "Идэвхтэй"}
                            </Pill>
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : tab === "obligations" ? (
            <>
              <div className="flex items-center" style={{ gap: 11 }}>
                <div className="flex items-center justify-center"
                  style={{ width: 36, height: 36, borderRadius: 10, background: "var(--violetlo)", color: "var(--violet)" }}>
                  <I n="task" s={19} />
                </div>
                <div>
                  <div style={{ fontSize: 20, fontWeight: 600, letterSpacing: "-.02em" }}>Үүрэг / Даалгавар</div>
                  <div style={{ fontSize: 13, color: "var(--mut)", marginTop: 2 }}>
                    Гэрээний заалтаас гаргасан үүрэг, даалгавар, хугацааг хянана.
                  </div>
                </div>
              </div>

              <div className="flex" style={{ gap: 12, flexWrap: "wrap", marginTop: 16 }}>
                <MiniKpi icon="task" label="Нийт үүрэг" value={obs.length} tone="violet" />
                <MiniKpi icon="shield" label="Хугацаандаа" tone="green"
                  value={obs.filter((o) => o.status === "on_track").length} />
                <MiniKpi icon="warn" label="Хугацаа ойртсон" tone="amber"
                  value={obs.filter((o) => o.status === "due_soon").length} />
                <MiniKpi icon="warn" label="Хугацаа хэтэрсэн" tone="red"
                  value={obs.filter((o) => o.status === "overdue").length} />
              </div>

              <div style={{ marginTop: 16 }}>
                <Toolbar q={q1} setQ={setQ1} value={f1} setValue={setF1}
                  placeholder="Үүрэг хайх…"
                  options={[["all", "Бүх статус"], ["overdue", "Хугацаа хэтэрсэн"],
                    ["due_soon", "Хугацаа ойртсон"], ["on_track", "Хугацаандаа"]]} />
              </div>

              <div className="cg-card cg-sc" style={{ overflowX: "auto" }}>
                <table className="cg-t">
                  <thead><tr>
                    <th>№</th><th>Үүрэг / Даалгавар</th><th>Гэрээ</th>
                    <th>Хариуцагч</th><th>Хугацаа</th><th>Статус</th>
                  </tr></thead>
                  <tbody>
                    {obs.length === 0 ? (
                      <tr><td colSpan={6} style={{ color: "var(--mut)" }}>
                        Гэрээ оруулсны дараа үүргүүд энд харагдана.
                      </td></tr>
                    ) : obs
                      .filter((o) => f1 === "all" || o.status === f1)
                      .filter((o) => !q1.trim() ||
                        (o.task + o.contract + o.owner).toLowerCase().includes(q1.toLowerCase()))
                      .map((o, i) => (
                        <tr key={i} className="cg-row">
                          <td style={{ color: "var(--mut)" }}>{i + 1}</td>
                          <td style={{ maxWidth: 280 }}>
                            <div className="flex items-center" style={{ gap: 7 }}>
                              {o.critical && <span style={{ color: "var(--red)" }}><I n="warn" s={13} /></span>}
                              <span style={{ fontWeight: 500 }}>{o.task}</span>
                            </div>
                            {o.due_text && (
                              <div style={{ fontSize: 11.5, color: "var(--mut)", marginTop: 3 }}>{o.due_text}</div>
                            )}
                          </td>
                          <td className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>
                            {o.contract}
                            <div style={{ fontSize: 11.5, color: "var(--mut)" }}>заалт {o.clause}</div>
                          </td>
                          <td>{o.owner}</td>
                          <td>
                            <div style={{ fontSize: 12.5 }}>{o.contract_end || "—"}</div>
                            {o.days_left != null && (
                              <div style={{ marginTop: 4 }}><DueBadge d={o.days_left} /></div>
                            )}
                          </td>
                          <td>
                            <Pill tone={o.status === "overdue" ? "red"
                              : o.status === "due_soon" ? "amber"
                                : o.status === "on_track" ? "green" : "gray"}>
                              {o.status === "overdue" ? "Хугацаа хэтэрсэн"
                                : o.status === "due_soon" ? "Хугацаа ойртсон"
                                  : o.status === "on_track" ? "Биелсэн" : "Төлөвлөсөн"}
                            </Pill>
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              {obs.filter((o) => o.status === "overdue" || o.status === "due_soon").length > 0 && (
                <div className="cg-card flex items-center justify-between"
                  style={{ marginTop: 14, padding: "13px 17px", gap: 12, flexWrap: "wrap" }}>
                  <div className="flex items-center" style={{ gap: 10 }}>
                    <span style={{ color: "var(--amber)" }}><I n="warn" s={17} /></span>
                    <div>
                      <div style={{ fontSize: 13.5, fontWeight: 600 }}>
                        Өнөөдөр {obs.filter((o) => o.status === "overdue" || o.status === "due_soon").length} үүрэг анхаарал шаардаж байна
                      </div>
                      <div style={{ fontSize: 12, color: "var(--mut)", marginTop: 2 }}>
                        {obs.filter((o) => o.status === "due_soon").length} хугацаа ойртсон,{" "}
                        {obs.filter((o) => o.status === "overdue").length} хугацаа хэтэрсэн
                      </div>
                    </div>
                  </div>
                  <button onClick={() => setF1("overdue")} className="cg-field"
                    style={{ width: "auto", fontSize: 12.5, color: "var(--brand)",
                      background: "var(--brandlo)", border: "1px solid #D8E3FF", cursor: "pointer" }}>
                    Дэлгэрэнгүй харах →
                  </button>
                </div>
              )}
            </>
          ) : (
            <>
              <div style={{ fontSize: 21, fontWeight: 600, letterSpacing: "-.02em" }}>Сайн байна уу</div>
              <p style={{ fontSize: 13.5, color: "var(--mut)", marginTop: 5, marginBottom: 16 }}>
                Өнөөдрийн гол мэдээллийг харууллаа.
              </p>

              <div className="flex" style={{ gap: 13, flexWrap: "wrap" }}>
                <div style={{ flex: "1 1 170px", minWidth: 160 }}>
                  <KpiCard icon="doc" label="Нийт гэрээ" value={kpi?.contracts ?? "—"} sub="Системд бүртгэлтэй" />
                </div>
                <div style={{ flex: "1 1 170px", minWidth: 160 }}>
                  <KpiCard icon="task" label="Үүрэг / Даалгавар" value={kpi?.obligations ?? "—"}
                    sub="Заалтаас гаргасан" tone="violet" />
                </div>
                <div style={{ flex: "1 1 170px", minWidth: 160 }}>
                  <KpiCard icon="warn" label="Хугацаа ойртсон" value={kpi?.due_soon ?? "—"}
                    sub="30 хоногийн дотор" tone="amber" />
                </div>
                <div style={{ flex: "1 1 170px", minWidth: 160 }}>
                  <KpiCard icon="warn" label="Хугацаа хэтэрсэн" value={kpi?.overdue ?? "—"}
                    sub="Шаардлагатай арга хэмжээ" tone="red" />
                </div>
                <div style={{ flex: "1 1 170px", minWidth: 160 }}>
                  <KpiCard icon="shield" label="Хугацаандаа" value={kpi ? `${kpi.on_time_pct}%` : "—"}
                    sub="Идэвхтэй гэрээний хувь" tone="green" />
                </div>
              </div>

              <div className="flex" style={{ gap: 14, marginTop: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
                <div className="cg-card" style={{ flex: "2 1 460px", minWidth: 320, overflow: "hidden" }}>
                  <div className="flex items-center justify-between" style={{ padding: "14px 16px 10px" }}>
                    <span style={{ fontSize: 13.5, fontWeight: 600 }}>Хугацаа ойртсон үүргүүд</span>
                    <button onClick={() => setTab("obligations")}
                      style={{ fontSize: 12.5, color: "var(--brand)" }}>Бүгдийг харах →</button>
                  </div>
                  <div className="cg-sc" style={{ overflowX: "auto" }}>
                    <table className="cg-t">
                      <thead><tr><th>Гэрээ</th><th>Үүрэг</th><th>Хугацаа</th><th>Хариуцагч</th></tr></thead>
                      <tbody>
                        {dls.length === 0 ? (
                          <tr><td colSpan={4} style={{ color: "var(--mut)" }}>
                            Гэрээ оруулсны дараа үүргүүд энд харагдана.
                          </td></tr>
                        ) : dls.slice(0, 6).map((d, i) => (
                          <tr key={i} className="cg-row">
                            <td>
                              <div className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>{d.contract}</div>
                              <div style={{ fontSize: 11.5, color: "var(--mut)", marginTop: 2 }}>{d.party}</div>
                            </td>
                            <td style={{ fontWeight: 500 }}>{d.task}</td>
                            <td>
                              <div style={{ fontSize: 12.5 }}>{d.due}</div>
                              <div style={{ marginTop: 4 }}><DueBadge d={d.days_left} /></div>
                            </td>
                            <td>{d.owner}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="cg-card" style={{ flex: "1 1 300px", minWidth: 280, padding: "14px 16px", display: "flex", flexDirection: "column" }}>
                  <div className="flex items-center" style={{ gap: 8, marginBottom: 10 }}>
                    <span style={{ color: "var(--brand)" }}><I n="spark" s={16} /></span>
                    <span style={{ fontSize: 13.5, fontWeight: 600 }}>AI туслах</span>
                  </div>
                  <div className="cg-sc" style={{ flex: 1, overflowY: "auto", maxHeight: 300, minHeight: 130 }}>
                    {msgs.length === 0 ? (
                      <>
                        <p style={{ fontSize: 12.5, color: "var(--mut)", lineHeight: 1.65, marginBottom: 10 }}>
                          Гэрээ, үүрэг, журмын талаар асууна уу. Хариулт бүр эх сурвалжийн
                          заалтыг зааж өгнө.
                        </p>
                        <div className="space-y-2">
                          {SUGGEST.map((s) => (
                            <button key={s} onClick={() => ask(s)} className="block w-full text-left"
                              style={{ fontSize: 12.5, background: "var(--bg)", border: "1px solid var(--line)",
                                borderRadius: 9, padding: "8px 11px" }}>
                              {s}
                            </button>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="space-y-3">
                        {msgs.map((m, i) => m.role === "user" ? (
                          <div key={i} style={{ fontSize: 12.5, background: "var(--brandlo)", borderRadius: 9,
                            padding: "8px 11px", lineHeight: 1.6 }}>{m.content}</div>
                        ) : (
                          <div key={i} style={{ fontSize: 12.5, lineHeight: 1.7, whiteSpace: "pre-wrap" }}>
                            {m.content}
                          </div>
                        ))}
                        {asking && (
                          <div className="flex items-center" style={{ gap: 5 }}>
                            {[0, 1, 2].map((i) => (
                              <span key={i} className="cg-dot" style={{
                                width: 6, height: 6, borderRadius: "50%", background: "var(--brand)" }} />
                            ))}
                            <span style={{ fontSize: 12, color: "var(--mut)", marginLeft: 5 }}>
                              Хайж байна…
                            </span>
                          </div>
                        )}
                        <div ref={endRef} />
                      </div>
                    )}
                  </div>
                  <div className="flex items-end" style={{ gap: 7, marginTop: 11 }}>
                    <input className="cg-field" style={{ background: "var(--bg)", fontSize: 13 }}
                      placeholder="Асуултаа бичнэ үү…" value={input}
                      onChange={(e) => setInput(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") ask(input); }} />
                    <button className="cg-btn flex items-center justify-center"
                      style={{ width: 38, height: 38, flexShrink: 0 }}
                      onClick={() => ask(input)} disabled={asking || !input.trim()}>
                      <I n="send" s={16} />
                    </button>
                  </div>
                </div>
              </div>

              <div className="flex" style={{ gap: 14, marginTop: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
                <div className="cg-card" style={{ flex: "1 1 340px", minWidth: 300, padding: "14px 16px" }}>
                  <div style={{ fontSize: 13.5, fontWeight: 600, marginBottom: 6 }}>
                    Гэрээний граф (Knowledge Graph)
                  </div>
                  <ContractGraphView g={graph} />
                </div>

                <div className="cg-card" style={{ flex: "1 1 340px", minWidth: 300, overflow: "hidden" }}>
                  <div className="flex items-center justify-between" style={{ padding: "14px 16px 10px" }}>
                    <span style={{ fontSize: 13.5, fontWeight: 600 }}>Сонгосон гэрээнүүд</span>
                    <button onClick={() => setTab("contracts")}
                      style={{ fontSize: 12.5, color: "var(--brand)" }}>Бүгдийг харах →</button>
                  </div>
                  <div className="cg-sc" style={{ overflowX: "auto" }}>
                    <table className="cg-t">
                      <thead><tr><th>Код</th><th>Нийлүүлэгч</th><th>Дүн</th><th>Статус</th></tr></thead>
                      <tbody>
                        {cts.length === 0 ? (
                          <tr><td colSpan={4} style={{ color: "var(--mut)" }}>Гэрээ олдсонгүй.</td></tr>
                        ) : cts.slice(0, 5).map((c, i) => (
                          <tr key={i} className="cg-row">
                            <td className="cg-mono" style={{ fontSize: 12.5, color: "var(--brand)" }}>{c.code}</td>
                            <td>{c.party}</td>
                            <td>{money(c.amount, c.currency)}</td>
                            <td>
                              <span className="cg-pill" style={
                                c.status === "expired" ? { color: "var(--red)", background: "var(--redlo)" }
                                  : c.status === "soon" ? { color: "var(--amber)", background: "var(--amberlo)" }
                                    : { color: "var(--green)", background: "var(--greenlo)" }}>
                                {c.status === "expired" ? "Дууссан" : c.status === "soon" ? "Ойртсон" : "Идэвхтэй"}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </>
          )}
        </div>
      </main>
    </div>
  );
}