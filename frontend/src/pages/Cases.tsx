import { useMemo, useState } from "react";
import { useApp, useAsync } from "../store";
import { api, type CaseRow } from "../lib/api";
import { readAllCases } from "../lib/chain";
import { STATUS_LABELS, STATUS_NAMES } from "../lib/fsm";
import { formatScoreBp, formatTs, shortHash } from "../lib/format";
import { go } from "../router";
import { Empty, ErrorBox, Loading, StatusBadge } from "../components/ui";

export function sortByScoreDesc<T extends { scoreBp: number | null }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => (b.scoreBp ?? -1) - (a.scoreBp ?? -1));
}

export function CasesPage() {
  const { reads, address, roles, apiOnline, version } = useApp();
  const [status, setStatus] = useState("");
  const mineOnly = roles.analyst && !roles.supervisor && !roles.admin && !roles.oracle;
  const title = mineOnly ? "Мої справи" : "Усі справи";

  const { data, error, loading, reload } = useAsync<{ rows: CaseRow[]; fromChain: boolean }>(async () => {
    if (!reads) return { rows: [], fromChain: false };
    const analyst = mineOnly ? address ?? undefined : undefined;
    try {
      const rows = await api.cases({ analyst, status: status || undefined });
      return { rows, fromChain: false };
    } catch {
      // API недоступне: збираємо список прямо з ланцюга
      const all = await readAllCases(reads);
      const rows: CaseRow[] = all
        .filter((c) => (!analyst || c.analyst.toLowerCase() === analyst.toLowerCase()) && (!status || c.status === status))
        .map((c) => ({ id: c.id, txId: "", txHash: c.txHash, status: c.status, analyst: c.analyst, scoreBp: c.scoreBp ?? 0, openedAt: c.openedAt, openTx: "" }));
      return { rows, fromChain: true };
    }
  }, [reads, address, mineOnly, status, version]);

  const rows = useMemo(() => sortByScoreDesc(data?.rows.map((r) => ({ ...r })) ?? []), [data]);

  return (
    <section>
      <div className="head">
        <h2>{title}</h2>
        <label>Статус:&nbsp;
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Фільтр за статусом">
            <option value="">усі</option>
            {STATUS_NAMES.slice(1).map((s) => <option key={s} value={s}>{STATUS_LABELS[s]}</option>)}
          </select>
        </label>
        <button onClick={reload}>Оновити</button>
      </div>
      {data?.fromChain && <div className="banner warn">API недоступне ({apiOnline === false ? "офлайн" : "помилка"}): список зібрано прямо з ланцюга, без ідентифікаторів транзакцій.</div>}
      {loading && <Loading />}
      {error && <ErrorBox text={error} onRetry={reload} />}
      {!loading && !error && rows.length === 0 && <Empty text={mineOnly ? "Вам ще не призначено справ." : "Справ немає."} />}
      {rows.length > 0 && (
        <table className="tbl clickable">
          <thead><tr><th>№</th><th>Транзакція</th><th>Статус</th><th>Оцінка ризику ↓</th><th>Аналітик</th><th>Відкрито</th></tr></thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id} onClick={() => go(`cases/${c.id}`)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && go(`cases/${c.id}`)}>
                <td><a href={`#/cases/${c.id}`}>#{c.id}</a></td>
                <td>{c.txId || shortHash(c.txHash, 8, 6)}</td>
                <td><StatusBadge status={c.status} /></td>
                <td><b>{formatScoreBp(c.scoreBp)}</b></td>
                <td>{c.analyst ? shortHash(c.analyst, 6, 4) : "—"}</td>
                <td>{formatTs(c.openedAt)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
