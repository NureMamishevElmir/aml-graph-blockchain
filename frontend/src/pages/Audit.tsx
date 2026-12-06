import { useMemo, useState } from "react";
import { getAddress } from "ethers";
import { useApp, useAsync } from "../store";
import { readAudit, readCase, readModels, type AuditEntry, type ModelRecord } from "../lib/chain";
import { ACTION_LABELS, ACTION_NAMES, actionName, type ActionName } from "../lib/actions";
import { formatScoreBp, formatTs, shortHash } from "../lib/format";
import { CopyHash, Empty, ErrorBox, Loading, TxRef } from "../components/ui";
import { modelLabel } from "./CaseCard";

const MAX_U64 = (1n << 64n) - 1n;

export function AuditPage() {
  const { reads, cfg, version } = useApp();
  const [caseFilter, setCaseFilter] = useState("");
  const [actFilter, setActFilter] = useState("");

  const data = useAsync(async () => {
    const [entries, models] = await Promise.all([readAudit(reads!, cfg!.fromBlock), readModels(reads!, cfg!.fromBlock)]);
    return { entries, models };
  }, [reads, version]);

  const caseTx = useAsync(async () => {
    const n = Number(caseFilter);
    if (!caseFilter || !Number.isInteger(n) || n < 1) return null;
    return (await readCase(reads!, n)).txHash;
  }, [caseFilter, reads]);

  const rows = useMemo(() => {
    const list = data.data?.entries ?? [];
    const cid = caseFilter ? BigInt(Number(caseFilter) || 0) : null;
    return list.filter((e) => {
      if (cid !== null) {
        if (e.kind === "action") {
          // ENTITY_FLAGGED пише ref = uint256(txHash); його підтягуємо за хешем транзакції справи
          if (actionName(e.action) === "ENTITY_FLAGGED") return !!caseTx.data && e.ref === BigInt(caseTx.data);
          if (e.ref !== cid) return false;
        } else if (e.kind === "flag") return !!caseTx.data && e.txHash === caseTx.data;
        else return false;
      }
      if (actFilter) {
        if (e.kind === "action") return actionName(e.action) === actFilter;
        if (e.kind === "flag") return actFilter === "ENTITY_FLAGGED";
        return false;
      }
      return true;
    });
  }, [data.data, caseFilter, actFilter, caseTx.data]);

  const models = data.data?.models;
  return (
    <section>
      <div className="head">
        <h2>Журнал аудиту</h2>
        <span className="muted small">Дані читаються напряму з контрактів (події ActionLogged, ModelRegistered, ModelDeactivated, EntityFlagged), без бекенду.</span>
      </div>
      <div className="row">
        <label>Справа №&nbsp;<input value={caseFilter} onChange={(e) => setCaseFilter(e.target.value.trim())} size={6} aria-label="Фільтр за справою" placeholder="усі" /></label>
        <label>Дія:&nbsp;
          <select value={actFilter} onChange={(e) => setActFilter(e.target.value)} aria-label="Фільтр за дією">
            <option value="">усі</option>
            {ACTION_NAMES.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </label>
        <button onClick={data.reload}>Оновити</button>
        <span className="muted">Записів: {rows.length}</span>
      </div>
      {data.loading && <Loading text="Читаємо події з ланцюга…" />}
      {data.error && <ErrorBox text={`Не вдалося прочитати ланцюг: ${data.error}`} onRetry={data.reload} />}
      {!data.loading && !data.error && rows.length === 0 && <Empty text="Записів немає." />}
      {rows.length > 0 && (
        <table className="tbl">
          <thead><tr><th>Блок</th><th>Час</th><th>Подія</th><th>Виконавець</th><th>Справа / об'єкт</th><th>Дані і версія моделі</th><th>Транзакція</th></tr></thead>
          <tbody>
            {[...rows].reverse().map((e, i) => <AuditRow key={`${e.blockNumber}-${e.logIndex}-${i}`} e={e} models={models} />)}
          </tbody>
        </table>
      )}
    </section>
  );
}

function AuditRow({ e, models }: { e: AuditEntry; models: ModelRecord[] | undefined }) {
  const ts = formatTs(e.timestamp);
  if (e.kind === "action") {
    const name = actionName(e.action);
    const isTx = e.ref > MAX_U64;
    const modelData = name === "ENTITY_FLAGGED" || name === "CASE_OPENED";
    const isAssign = name === "CASE_ASSIGNED" || name === "CASE_REASSIGNED";
    return (
      <tr>
        <td>{e.blockNumber}</td><td>{ts}</td>
        <td><b>{name ?? "?"}</b><div className="muted small">{name ? ACTION_LABELS[name as ActionName] : shortHash(e.action)}</div></td>
        <td><CopyHash value={e.actor} /></td>
        <td>{isTx ? <CopyHash value={"0x" + e.ref.toString(16).padStart(64, "0")} /> : `справа #${e.ref}`}</td>
        <td>{modelData ? <>модель: <b>{modelLabel(models, e.dataHash)}</b></> : isAssign ? <>аналітик: <CopyHash value={getAddress("0x" + e.dataHash.slice(-40))} /></> : <CopyHash value={e.dataHash} />}</td>
        <td><TxRef hash={e.txHash} /></td>
      </tr>
    );
  }
  if (e.kind === "model") {
    return (
      <tr className="modelrow"><td>{e.blockNumber}</td><td>{ts}</td><td><b>ModelRegistered</b><div className="muted small">Зареєстровано версію моделі</div></td><td>—</td>
        <td><CopyHash value={e.modelHash} /></td><td>F1 {formatScoreBp(e.f1Bp)} · <span title={e.uri}>{shortHash(e.uri, 16, 8)}</span></td><td><TxRef hash={e.txHash} /></td></tr>
    );
  }
  if (e.kind === "modelOff") {
    return (
      <tr className="modelrow"><td>{e.blockNumber}</td><td>{ts}</td><td><b>ModelDeactivated</b><div className="muted small">Версію моделі вимкнено</div></td><td>—</td>
        <td><CopyHash value={e.modelHash} /></td><td>{modelLabel(models, e.modelHash)}</td><td><TxRef hash={e.txHash} /></td></tr>
    );
  }
  return (
    <tr className="flagrow"><td>{e.blockNumber}</td><td>{ts}</td><td><b>EntityFlagged</b><div className="muted small">Позначка в реєстрі: оцінка {formatScoreBp(e.scoreBp)}, крок {e.step}</div></td><td>—</td>
      <td><CopyHash value={e.txHash} /></td><td>модель: <b>{modelLabel(models, e.modelHash)}</b><div className="small">вхід: <CopyHash value={e.inputHash} /></div></td><td><TxRef hash={e.tx} /></td></tr>
  );
}
