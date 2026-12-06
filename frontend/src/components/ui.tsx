import { useState, type ReactNode } from "react";
import { STATUS_LABELS, statusName, PROGRESS_STEPS, progressIndex } from "../lib/fsm";
import { shortHash } from "../lib/format";
import { useApp } from "../store";
import type { Decision } from "../lib/api";
import { formatProb, formatScoreBp } from "../lib/format";

export const Loading = ({ text = "Завантаження…" }: { text?: string }) => <div className="state loading">{text}</div>;
export const Empty = ({ text }: { text: string }) => <div className="state empty">{text}</div>;
export const ErrorBox = ({ text, onRetry }: { text: string; onRetry?: () => void }) => (
  <div className="state error" role="alert">
    {text}
    {onRetry && <button className="link" onClick={onRetry}>Повторити</button>}
  </div>
);

export function StatusBadge({ status }: { status: number | string }) {
  const n = statusName(status);
  return <span className={`badge st-${n}`}>{STATUS_LABELS[n] ?? n}</span>;
}

export function CopyHash({ value, short = true }: { value: string | null | undefined; short?: boolean }) {
  const [done, setDone] = useState(false);
  if (!value) return <span>—</span>;
  return (
    <span className="hash" title={value}>
      <code>{short ? shortHash(value, 8, 6) : value}</code>
      <button
        className="copy"
        aria-label="Копіювати"
        onClick={() => {
          void navigator.clipboard?.writeText(value);
          setDone(true);
          setTimeout(() => setDone(false), 1200);
        }}
      >{done ? "✓" : "⧉"}</button>
    </span>
  );
}

/** Посилання на транзакцію в оглядачі або, на локальній мережі, хеш з кнопкою копіювання. */
export function TxRef({ hash }: { hash: string | null | undefined }) {
  const { cfg } = useApp();
  if (!hash) return <span>—</span>;
  if (cfg?.explorerTxUrl) return <a href={`${cfg.explorerTxUrl}${hash}`} target="_blank" rel="noreferrer"><code>{shortHash(hash, 8, 6)}</code> ↗</a>;
  return <CopyHash value={hash} />;
}

export function FsmProgress({ status }: { status: number | string }) {
  const idx = progressIndex(status);
  const n = statusName(status);
  const labels: Record<string, string> = { Opened: "Відкрита", InProgress: "У роботі", Escalated: "У керівника", Closed: n === "Dismissed" ? "Відхилена" : n === "Confirmed" ? "Підтверджена" : "Закрита" };
  return (
    <ol className="fsm" aria-label="Етапи справи">
      {PROGRESS_STEPS.map((s, i) => (
        <li key={s} className={i < idx ? "done" : i === idx ? `current ${n}` : ""}>{labels[s]}</li>
      ))}
    </ol>
  );
}

export function ProbBar({ prob, threshold }: { prob: number; threshold?: number }) {
  return (
    <div className="probbar" title={`Імовірність: ${formatProb(prob)}`}>
      <div className="fill" style={{ width: `${Math.min(100, Math.max(0, prob * 100))}%` }} />
      {threshold !== undefined && <div className="thr" style={{ left: `${threshold * 100}%` }} title={`Поріг ${formatProb(threshold)}`} />}
    </div>
  );
}

/** Рішення моделі: імовірність, поріг, хеші, фактори, сусіди. */
export function DecisionView({ d, modelLabel }: { d: Decision; modelLabel?: ReactNode }) {
  const maxC = Math.max(0.0001, ...d.factors.map((f) => Math.abs(f.contribution)));
  return (
    <div className="decision">
      <div className="grid2">
        <div>
          <div className="kv"><span>Транзакція</span><b>{d.txId}</b></div>
          <div className="kv"><span>Крок</span><b>{d.step}</b></div>
          <div className="kv"><span>Висновок моделі</span><b>{d.prob >= d.threshold ? "підозріла" : "нижче порога"}</b></div>
          <div className="kv"><span>Оцінка (ланцюг/API)</span><b>{formatScoreBp(d.scoreBp)}</b></div>
          <ProbBar prob={d.prob} threshold={d.threshold} />
          <div className="muted small">Імовірність {formatProb(d.prob)}, поріг {formatProb(d.threshold)} (риска на шкалі)</div>
          {d.label !== "unknown" && <div className="muted small">Розмітка набору Elliptic: {d.label === "illicit" ? "незаконна" : "законна"}</div>}
        </div>
        <div>
          <div className="kv"><span>Версія моделі</span><b>{modelLabel ?? "—"}</b></div>
          <div className="kv"><span>Хеш моделі</span><CopyHash value={d.modelHash} /></div>
          <div className="kv"><span>Хеш вхідних даних</span><CopyHash value={d.inputHash} /></div>
          <div className="kv"><span>Хеш транзакції</span><CopyHash value={d.txHash} /></div>
          {d.onChain && (
            <div className="kv"><span>Запис у ланцюгу</span><b>{d.onChain.flagged ? `так, ${formatScoreBp(d.onChain.scoreBp)}` : "немає"}</b></div>
          )}
        </div>
      </div>
      <h4>Головні фактори</h4>
      {d.factors.length === 0 ? <Empty text="Пояснення відсутнє" /> : (
        <div className="factors">
          {d.factors.map((f) => (
            <div className="factor" key={f.feature}>
              <span className="fname" title={`значення ознаки: ${f.value}`}>{f.feature}</span>
              <div className="fbar">
                <div className={f.contribution >= 0 ? "pos" : "neg"} style={{ width: `${(Math.abs(f.contribution) / maxC) * 100}%` }} />
              </div>
              <span className="fval">{f.contribution >= 0 ? "+" : ""}{f.contribution.toFixed(2)}</span>
            </div>
          ))}
          <div className="muted small">Червоне підвищує ризик, зелене знижує.</div>
        </div>
      )}
      <h4>Сусіди (до 2-го порядку)</h4>
      {d.neighbors.length === 0 ? <Empty text="Сусідів немає" /> : (
        <table className="tbl">
          <thead><tr><th>Транзакція</th><th>Порядок</th><th>Напрям</th><th>Імовірність</th></tr></thead>
          <tbody>
            {d.neighbors.map((n) => (
              <tr key={`${n.txId}-${n.direction}`}>
                <td>{n.txId}</td><td>{n.order}</td><td>{n.direction === "in" ? "вхідний" : "вихідний"}</td>
                <td><ProbBar prob={n.prob} /> {formatProb(n.prob)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
