import { useState } from "react";
import { useApp, useAsync } from "../store";
import { readModels, roleMembers, ROLE_HASH } from "../lib/chain";
import { isAddress, isBytes32, percentToBp, formatScoreBp, shortHash } from "../lib/format";
import { sha256File } from "../lib/hash";
import { CopyHash, Empty, ErrorBox, Loading } from "../components/ui";

type ContractKey = "cases" | "registry" | "audit";
const CONTRACT_NAMES: Record<ContractKey, string> = { cases: "CaseManager", registry: "EntityRegistry", audit: "AuditLog" };
const ROLES_BY_CONTRACT: Record<ContractKey, { key: keyof typeof ROLE_HASH; label: string }[]> = {
  cases: [{ key: "analyst", label: "Аналітик" }, { key: "supervisor", label: "Керівник" }, { key: "oracle", label: "Оракул" }, { key: "admin", label: "Адміністратор" }],
  registry: [{ key: "oracle", label: "Оракул" }, { key: "admin", label: "Адміністратор" }],
  audit: [{ key: "writer", label: "Записувач журналу (WRITER)" }, { key: "admin", label: "Адміністратор" }],
};

export function AdminPage() {
  const { reads, cfg, version, roles, address } = useApp();
  if (!reads || !cfg) return <Loading />;
  if (!address) return <div className="banner">Підключіть гаманець адміністратора.</div>;
  return (
    <section>
      <div className="head"><h2>Адміністрування</h2></div>
      {!roles.admin && <div className="banner warn">У цього акаунта немає ролі DEFAULT_ADMIN_ROLE: кнопки покажуть відмову контракту.</div>}
      <PauseBox key={`p${version}`} />
      <RolesBox />
      <ModelsBox />
      <OracleBox />
    </section>
  );
}

function PauseBox() {
  const { reads, sendTx } = useApp();
  const st = useAsync(async () => ({
    cases: (await reads!.cases.paused()) as boolean,
    registry: (await reads!.registry.paused()) as boolean,
  }), [reads]);
  const items: { key: "cases" | "registry"; name: string }[] = [{ key: "cases", name: "CaseManager" }, { key: "registry", name: "EntityRegistry" }];
  return (
    <div className="card">
      <h3>Аварійна зупинка</h3>
      {st.loading ? <Loading /> : st.error ? <ErrorBox text={st.error} onRetry={st.reload} /> : (
        <table className="tbl"><tbody>
          {items.map((it) => {
            const paused = st.data![it.key];
            return (
              <tr key={it.key}>
                <td>{it.name}</td>
                <td><span className={`badge ${paused ? "st-Dismissed" : "st-Confirmed"}`}>{paused ? "на паузі" : "працює"}</span></td>
                <td><button onClick={() => void sendTx(`${paused ? "Зняття паузи" : "Пауза"}: ${it.name}`, (k) => (paused ? k[it.key].unpause() : k[it.key].pause()))}>{paused ? "Зняти паузу" : "Поставити на паузу"}</button></td>
              </tr>
            );
          })}
          <tr><td>AuditLog</td><td colSpan={2} className="muted small">Журнал не має паузи: він лише приймає записи від дозволених контрактів.</td></tr>
        </tbody></table>
      )}
    </div>
  );
}

function RolesBox() {
  const { reads, cfg, sendTx, version } = useApp();
  const [ck, setCk] = useState<ContractKey>("cases");
  const [roleKey, setRoleKey] = useState<keyof typeof ROLE_HASH>("analyst");
  const [who, setWho] = useState("");
  const roleOpts = ROLES_BY_CONTRACT[ck];
  const effRole = roleOpts.some((r) => r.key === roleKey) ? roleKey : roleOpts[0].key;
  const members = useAsync(() => roleMembers(reads![ck], ROLE_HASH[effRole], cfg!.fromBlock), [reads, ck, effRole, version]);
  const label = `${roleOpts.find((r) => r.key === effRole)!.label} @ ${CONTRACT_NAMES[ck]}`;
  return (
    <div className="card">
      <h3>Ролі</h3>
      <div className="row">
        <select value={ck} onChange={(e) => setCk(e.target.value as ContractKey)} aria-label="Контракт">
          {(Object.keys(CONTRACT_NAMES) as ContractKey[]).map((k) => <option key={k} value={k}>{CONTRACT_NAMES[k]}</option>)}
        </select>
        <select value={effRole} onChange={(e) => setRoleKey(e.target.value as keyof typeof ROLE_HASH)} aria-label="Роль">
          {roleOpts.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
        </select>
        <input value={who} onChange={(e) => setWho(e.target.value.trim())} placeholder="адреса 0x…" size={44} aria-label="Адреса" />
        <button disabled={!isAddress(who)} onClick={() => void sendTx(`Видача ролі: ${label}`, (k) => k[ck].grantRole(ROLE_HASH[effRole], who))}>Видати роль</button>
        <button className="danger" disabled={!isAddress(who)} onClick={() => void sendTx(`Відкликання ролі: ${label}`, (k) => k[ck].revokeRole(ROLE_HASH[effRole], who))}>Відкликати</button>
      </div>
      <h4>Поточні власники ролі</h4>
      {members.loading ? <Loading /> : members.error ? <ErrorBox text={members.error} onRetry={members.reload} /> :
        (members.data ?? []).length === 0 ? <Empty text="Немає власників." /> : (
          <ul className="plain">{members.data!.map((a) => <li key={a}><CopyHash value={a} short={false} /> <button className="link" onClick={() => setWho(a)}>підставити</button></li>)}</ul>
        )}
    </div>
  );
}

function ModelsBox() {
  const { reads, cfg, sendTx, version, notify } = useApp();
  const [hash, setHash] = useState("");
  const [uri, setUri] = useState("");
  const [f1, setF1] = useState("");
  const models = useAsync(() => readModels(reads!, cfg!.fromBlock), [reads, version]);
  const bp = percentToBp(f1);
  const valid = isBytes32(hash) && uri.trim().length > 0 && bp !== null;
  return (
    <div className="card">
      <h3>Версії моделі</h3>
      <div className="row">
        <input value={hash} onChange={(e) => setHash(e.target.value.trim())} placeholder="SHA-256 ваг: 0x + 64 hex" size={68} aria-label="Хеш моделі" />
        <label className="filebtn small">Порахувати з файлу<input type="file" onChange={async (e) => {
          const f = e.target.files?.[0];
          if (f) { try { setHash(await sha256File(f)); } catch { notify("err", "Не вдалося прочитати файл"); } }
          e.target.value = "";
        }} /></label>
      </div>
      <div className="row">
        <input value={uri} onChange={(e) => setUri(e.target.value)} placeholder="uri ваг (ipfs://… або https://…)" size={44} aria-label="URI моделі" />
        <input value={f1} onChange={(e) => setF1(e.target.value)} placeholder="F1, %" size={8} aria-label="F1 у відсотках" />
        <button disabled={!valid} onClick={() => void sendTx("Реєстрація версії моделі", (k) => k.audit.registerModel(hash, uri.trim(), bp!))}>Зареєструвати</button>
      </div>
      {f1 && bp === null && <div className="small err">F1 має бути числом від 0 до 100.</div>}
      {models.loading ? <Loading /> : models.error ? <ErrorBox text={models.error} onRetry={models.reload} /> :
        (models.data ?? []).length === 0 ? <Empty text="Версій моделі ще немає." /> : (
          <table className="tbl">
            <thead><tr><th>№</th><th>Хеш</th><th>F1</th><th>uri</th><th>Стан</th><th></th></tr></thead>
            <tbody>{models.data!.map((m) => (
              <tr key={m.hash}>
                <td>v{m.id}</td><td><CopyHash value={m.hash} /></td><td>{formatScoreBp(m.f1Bp)}</td><td title={m.uri}>{shortHash(m.uri, 18, 8)}</td>
                <td><span className={`badge ${m.active ? "st-Confirmed" : "st-Dismissed"}`}>{m.active ? "чинна" : "вимкнена"}</span></td>
                <td><button className="danger" disabled={!m.active} onClick={() => void sendTx(`Вимкнення моделі v${m.id}`, (k) => k.audit.deactivateModel(m.hash))}>Вимкнути</button></td>
              </tr>
            ))}</tbody>
          </table>
        )}
    </div>
  );
}

function OracleBox() {
  const { reads, cfg, sendTx, version } = useApp();
  const [next, setNext] = useState("");
  const members = useAsync(() => roleMembers(reads!.cases, ROLE_HASH.oracle, cfg!.fromBlock), [reads, version]);
  const old = members.data?.[0] ?? "";
  return (
    <div className="card">
      <h3>Заміна оракула</h3>
      <p className="muted small">Атомарно передає роль ORACLE у CaseManager та EntityRegistry (дві транзакції).</p>
      <div className="kv"><span>Поточний оракул</span>{old ? <CopyHash value={old} short={false} /> : <b>—</b>}</div>
      <div className="row">
        <input value={next} onChange={(e) => setNext(e.target.value.trim())} placeholder="адреса нового оракула 0x…" size={44} aria-label="Новий оракул" />
        <button disabled={!isAddress(next) || !old} onClick={async () => {
          const ok1 = await sendTx("Заміна оракула: CaseManager", (k) => k.cases.replaceOracle(old, next));
          if (ok1) await sendTx("Заміна оракула: EntityRegistry", (k) => k.registry.replaceOracle(old, next));
        }}>Замінити</button>
      </div>
    </div>
  );
}
