import { useState } from "react";
import { useApp, useAsync } from "../store";
import { api, type OracleRun } from "../lib/api";
import { friendlyError } from "../lib/errors";
import { CopyHash, ErrorBox, Loading } from "../components/ui";

export function OraclePage() {
  const { apiOnline, notify, refresh, version } = useApp();
  const [step, setStep] = useState("43");
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<OracleRun | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const st = useAsync(() => api.oracleStatus(), [apiOnline, version]);

  const run = async () => {
    const n = Number(step);
    if (!Number.isInteger(n) || n < 1) { notify("err", "Крок має бути додатним цілим числом."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.oracleRun(n);
      setLast(r);
      notify("ok", `Крок ${r.step}: оцінено ${r.scored}, позначено ${r.flagged}, відкрито справ ${r.casesOpened}.`);
      refresh(); st.reload();
    } catch (e) { setErr(friendlyError(e)); notify("err", friendlyError(e)); } finally { setBusy(false); }
  };

  return (
    <section>
      <div className="head"><h2>Оракул</h2><button onClick={st.reload}>Оновити статус</button></div>
      <div className="card">
        {st.loading ? <Loading /> : st.error ? <ErrorBox text={st.error} onRetry={st.reload} /> : st.data && (
          <>
            <div className="kv"><span>Адреса оракула</span><CopyHash value={st.data.address} short={false} /></div>
            <div className="kv"><span>Стан</span><b>{st.data.running ? "виконується" : "очікує"}</b></div>
            <div className="kv"><span>Останній крок</span><b>{st.data.lastStep ?? "—"}</b></div>
            <div className="kv"><span>Оброблено / у черзі</span><b>{st.data.processed} / {st.data.pending}</b></div>
            {st.data.lastError && <div className="state error">Остання помилка: {st.data.lastError}</div>}
          </>
        )}
      </div>
      <div className="card">
        <div className="row">
          <label>Крок:&nbsp;<input value={step} onChange={(e) => setStep(e.target.value)} size={6} aria-label="Номер кроку" /></label>
          <button disabled={busy || apiOnline === false} onClick={() => void run()}>{busy ? "Виконується…" : `Запустити крок ${step}`}</button>
        </div>
        {apiOnline === false && <div className="small err">API недоступне: запуск неможливий.</div>}
        {err && <ErrorBox text={err} />}
        {last && (
          <div className="verify ok">
            <b>Крок {last.step} виконано за {last.seconds.toFixed(1)} с</b>
            <div className="small">Оцінено {last.scored}, позначено {last.flagged}, відкрито справ {last.casesOpened}</div>
            <div className="small">Транзакцій у ланцюгу: {last.txHashes.length}</div>
          </div>
        )}
      </div>
    </section>
  );
}
