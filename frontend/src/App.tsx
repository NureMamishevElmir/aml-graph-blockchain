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
      <WalletPicker />
      <span className={`rolechip${w.mode === "none" ? " off" : ""}`} data-testid="roles">{w.mode === "none" ? "не підключено" : roleNames(w.roles)}</span>
      {w.mode === "none"
        ? <button className="ghost" onClick={() => void w.connectTest()}>Підключити</button>
        : <button className="ghost" onClick={w.disconnect}>Відключити</button>}
    </div>
  );
}

/** Один список і для MetaMask, і для тестових акаунтів локальної мережі, щоб шапка не змінювалась. */
function WalletPicker() {
  const w = useApp();
  const value = w.mode === "metamask" ? "mm" : String(w.testIndex);
  return (
    <select
      aria-label="Акаунт"
      title="MetaMask або тестовий акаунт локальної мережі"
      value={value}
      onChange={(e) => (e.target.value === "mm" ? void w.connectMetaMask() : void w.connectTest(Number(e.target.value)))}
    >
      <option value="mm">MetaMask{w.mode === "metamask" && w.address ? ` (${shortHash(w.address, 6, 4)})` : ""}</option>
      {TEST_ACCOUNT_LABELS.map((l, i) => <option key={i} value={i}>{l}{w.testAccounts[i] ? ` (${shortHash(w.testAccounts[i], 6, 4)})` : ""}</option>)}
    </select>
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
          <WalletBar />
        </header>
        <div className="navrow">
          <nav>
            {nav.filter((n) => n.show).map((n) => (
              <a key={n.to} href={`#/${n.to}`} className={effective === n.to ? "active" : ""}>{n.label}</a>
            ))}
          </nav>
          <div className="status" title={w.cfg.source === "fallback" ? "конфігурація з deployments.json" : undefined}>
            <span className={`dot ${w.apiOnline ? "on" : w.apiOnline === false ? "off" : ""}`} />API {w.apiOnline ? "доступне" : w.apiOnline === false ? "недоступне" : "…"}
            <span className="muted small"> · мережа {w.cfg.chainId}</span>
          </div>
        </div>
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
