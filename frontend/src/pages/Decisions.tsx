import { useState } from "react";
import { useApp, useAsync } from "../store";
import { api, type Decision } from "../lib/api";
import { findFlagTx, readModels } from "../lib/chain";
import { formatProb, formatScoreBp, shortHash } from "../lib/format";
import { CopyHash, DecisionView, Empty, ErrorBox, Loading, ProbBar, TxRef } from "../components/ui";
import { modelLabel } from "./CaseCard";

export function DecisionsPage() {
  const { reads, cfg, apiOnline, version } = useApp();
  const steps = useAsync(() => api.steps(), [apiOnline, version]);
  const [step, setStep] = useState<number | null>(null);
  const [txId, setTxId] = useState<string>("");
  const [manual, setManual] = useState("");
  const cur = step ?? steps.data?.[steps.data.length - 1]?.step ?? null;

  const scores = useAsync(async () => (cur === null ? [] : api.scores(cur, 50)), [cur, version]);
  const decision = useAsync<Decision | null>(async () => (txId ? api.transaction(txId) : null), [txId, version]);
  const models = useAsync(() => readModels(reads!, cfg!.fromBlock), [reads, version]);
  const flagTx = useAsync(async () => (decision.data ? findFlagTx(reads!, decision.data.txHash, cfg!.fromBlock) : null), [decision.data?.txHash]);
  const modelRec = decision.data ? models.data?.find((m) => m.hash.toLowerCase() === decision.data!.modelHash.toLowerCase()) : undefined;

  return (
    <section>
      <div className="head"><h2>Рішення моделі</h2></div>
      {apiOnline === false && <div className="banner warn">API недоступне: результати моделі не можна отримати. Журнал аудиту з ланцюга доступний на екрані «Журнал аудиту».</div>}
      <div className="row">
        <label>Крок:&nbsp;
          <select value={cur ?? ""} onChange={(e) => { setStep(Number(e.target.value)); setTxId(""); }} aria-label="Крок">
            {(steps.data ?? []).map((s) => <option key={s.step} value={s.step}>{s.step} ({s.flagged} позначено з {s.nodes})</option>)}
          </select>
        </label>
        <label>Транзакція:&nbsp;
          <input value={manual} onChange={(e) => setManual(e.target.value.trim())} placeholder="txId" aria-label="Ідентифікатор транзакції" />
        </label>
        <button disabled={!manual} onClick={() => setTxId(manual)}>Показати рішення</button>
      </div>
      {steps.loading && <Loading />}
      {steps.error && !steps.loading && <ErrorBox text={steps.error} onRetry={steps.reload} />}

      <div className="split">
        <div>
          <h3>Топ за оцінкою{cur !== null ? `, крок ${cur}` : ""}</h3>
          {scores.loading ? <Loading /> : scores.error ? <ErrorBox text={scores.error} onRetry={scores.reload} /> :
            (scores.data ?? []).length === 0 ? <Empty text="Для цього кроку оцінок немає." /> : (
              <table className="tbl clickable">
                <thead><tr><th>Транзакція</th><th>Оцінка</th><th>Імовірність</th><th>Справа</th></tr></thead>
                <tbody>
                  {scores.data!.map((r) => (
                    <tr key={r.txId} className={r.txId === txId ? "sel" : ""} onClick={() => setTxId(r.txId)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setTxId(r.txId)}>
                      <td>{r.txId}</td><td>{formatScoreBp(r.scoreBp)}</td>
                      <td><ProbBar prob={r.prob} /> {formatProb(r.prob)}</td>
                      <td>{r.caseId ? <a href={`#/cases/${r.caseId}`} onClick={(e) => e.stopPropagation()}>#{r.caseId}</a> : r.flagged ? "—" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
        </div>
        <div>
          <h3>Результат</h3>
          {!txId ? <Empty text="Оберіть транзакцію зі списку або введіть її номер." /> : decision.loading ? <Loading /> :
            decision.error ? <ErrorBox text={decision.error} onRetry={decision.reload} /> : decision.data && (
              <div className="card">
                <div className="kv"><span>Впевненість моделі</span><b>{formatProb(Math.max(decision.data.prob, 1 - decision.data.prob))} ({decision.data.prob >= decision.data.threshold ? "підозріла" : "не підозріла"})</b></div>
                <DecisionView d={decision.data} modelLabel={modelLabel(models.data, decision.data.modelHash)} />
                {modelRec && <div className="kv"><span>Реєстр моделей (ланцюг)</span><b>v{modelRec.id}, {modelRec.active ? "чинна" : "вимкнена"}, <span title={modelRec.uri}>{shortHash(modelRec.uri, 18, 10)}</span></b></div>}
                <div className="kv">
                  <span>Транзакція запису в ланцюг</span>
                  {flagTx.loading ? <span>…</span> : flagTx.data ? (cfg?.explorerTxUrl
                    ? <TxRef hash={flagTx.data} /> : <span className="row"><CopyHash value={flagTx.data} short={false} /><span className="muted small">локальна мережа: оглядача немає</span></span>)
                    : <b>позначки в ланцюгу немає</b>}
                </div>
              </div>
            )}
        </div>
      </div>
    </section>
  );
}
