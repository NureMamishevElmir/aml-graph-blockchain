import { useApp } from "../store";
import { shortHash } from "../lib/format";

const ICON = { sign: "✍", wait: "⏳", ok: "✔", err: "✖", info: "ℹ" } as const;

export function Toasts() {
  const { toasts, dismissToast } = useApp();
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`} role={t.kind === "err" ? "alert" : "status"}>
          <span className="ticon">{ICON[t.kind]}</span>
          <div className="tbody">
            <div>{t.text}</div>
            {t.hash && (
              <div className="small">
                tx: {t.link ? <a href={t.link} target="_blank" rel="noreferrer">{shortHash(t.hash, 10, 8)} ↗</a> : <code title={t.hash}>{shortHash(t.hash, 10, 8)}</code>}
                {!t.link && <button className="copy" onClick={() => void navigator.clipboard?.writeText(t.hash!)} aria-label="Копіювати хеш">⧉</button>}
              </div>
            )}
          </div>
          <button className="x" onClick={() => dismissToast(t.id)} aria-label="Закрити">×</button>
        </div>
      ))}
    </div>
  );
}
