import { useApp, TEST_ACCOUNT_LABELS } from "./store";
import { useRoute } from "./router";
import { shortHash } from "./lib/format";
import { CasesPage } from "./pages/Cases";
import { CaseCardPage } from "./pages/CaseCard";
import { DecisionsPage } from "./pages/Decisions";
import { AuditPage } from "./pages/Audit";
import { AdminPage } from "./pages/Admin";
import { OraclePage } from "./pages/Oracle";
import { Toasts } from "./components/Toasts";
import { ErrorBox, Loading } from "./components/ui";

function roleNames(r: ReturnType<typeof useApp>["roles"]): string {
  const n: string[] = [];
  if (r.admin) n.push("адміністратор");
  if (r.supervisor) n.push("керівник");
  if (r.analyst) n.push("аналітик");
  if (r.oracle) n.push("оракул");
  return n.length ? n.join(", ") : "аудитор (без ролей)";
}

function WalletBar() {
  const w = useApp();
  return (
    <div className="wallet">
      {w.mode === "none" ? (
        <>
          <button onClick={() => void w.connectMetaMask()}>Підключити MetaMask</button>
          <TestWalletPicker />
        </>
      ) : (
        <>
          {w.mode === "test" ? <TestWalletPicker /> : <span className="muted small">MetaMask</span>}
          <span className="addr" title={w.address ?? ""}>{shortHash(w.address, 6, 4)}</span>
          <span className="rolechip" data-testid="roles">{roleNames(w.roles)}</span>
          <button className="link" onClick={w.disconnect}>Відключити</button>
        </>
      )}
    </div>
  );
}

function TestWalletPicker() {
  const w = useApp();
  return (
    <span className="testwallet">
      <select aria-label="Тестовий акаунт" value={w.testIndex} onChange={(e) => void w.connectTest(Number(e.target.value))}>
        {TEST_ACCOUNT_LABELS.map((l, i) => <option key={i} value={i}>{l}{w.testAccounts[i] ? ` (${shortHash(w.testAccounts[i], 6, 4)})` : ""}</option>)}
      </select>
      {w.mode !== "test" && <button onClick={() => void w.connectTest()}>Тестовий гаманець (локальна мережа)</button>}
    </span>
  );
}

export function App() {
  const w = useApp();
  const route = useRoute();
  const [page, arg] = route;

  if (w.cfgError) return <div className="wrap"><ErrorBox text={w.cfgError} /></div>;
  if (!w.cfg || !w.reads) return <div className="wrap"><Loading text="Завантаження конфігурації…" /></div>;

  const r = w.roles;
  const nav: { to: string; label: string; show: boolean }[] = [
    { to: "cases", label: r.analyst && !r.supervisor && !r.admin && !r.oracle ? "Мої справи" : "Усі справи", show: r.analyst || r.supervisor || r.admin || r.oracle },
    { to: "decisions", label: "Рішення моделі", show: true },
    { to: "audit", label: "Журнал аудиту", show: true },
    { to: "oracle", label: "Оракул", show: r.oracle || r.admin },
    { to: "admin", label: "Адміністрування", show: r.admin },
  ];
  const allowed = nav.filter((n) => n.show).map((n) => n.to);
  const cur = page ?? "cases";
  const effective = allowed.includes(cur) ? cur : allowed[0];

  let body;
  if (cur === "cases" && arg && allowed.includes("cases")) body = <CaseCardPage key={arg} caseId={Number(arg)} />;
  else if (effective === "cases") body = <CasesPage />;
  else if (effective === "decisions") body = <DecisionsPage />;
  else if (effective === "audit") body = <AuditPage />;
  else if (effective === "oracle") body = <OraclePage />;
  else body = <AdminPage />;

  return (
    <>
    <div className="topbar">
      <div className="topbar-in">
        <header>
          <div className="brand">
            <div className="logo">AML</div>
            <div>
              <h1>Граф транзакцій і блокчейн</h1>
              <div className="sub">Протидія відмиванню коштів · набір Elliptic</div>
            </div>
          </div>
          <div className="status">
            <span className={`dot ${w.apiOnline ? "on" : w.apiOnline === false ? "off" : ""}`} />API {w.apiOnline ? "доступне" : w.apiOnline === false ? "недоступне" : "…"}
            <span className="muted small"> · мережа {w.cfg.chainId}{w.cfg.source === "fallback" ? " · конфігурація з deployments.json" : ""}</span>
          </div>
          <WalletBar />
        </header>
        <nav>
          {nav.filter((n) => n.show).map((n) => (
            <a key={n.to} href={`#/${n.to}`} className={effective === n.to ? "active" : ""}>{n.label}</a>
          ))}
        </nav>
      </div>
    </div>
    <div className="wrap">
      {w.address && !w.chainOk && (
        <div className="banner err" role="alert">
          Гаманець у неправильній мережі (chainId {w.walletChainId ?? "?"}), потрібна {w.cfg.chainId}.
          {w.mode === "metamask" && <button onClick={() => void w.switchNetwork()}>Перемкнути мережу</button>}
        </div>
      )}
      {!w.address && <div className="banner">Підключіть гаманець, щоб працювати зі справами. Екрани «Рішення моделі» та «Журнал аудиту» доступні всім.</div>}
      <main>{body}</main>
      <Toasts />
    </div>
    </>
  );
}
