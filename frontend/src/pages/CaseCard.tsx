import { useRef, useState } from "react";
import { useApp, useAsync } from "../store";
import { api, type CaseDetail } from "../lib/api";
import { readCase, readEvidence, readModels, roleMembers, ROLE_HASH, type ChainEvidence, type ModelRecord } from "../lib/chain";
import { ACTION_TITLES, allowedActions, actionsByStatus, roleAllows, statusLabel, type CaseAction } from "../lib/fsm";
import { formatBytes, formatScoreBp, formatTs, isAddress, shortHash } from "../lib/format";
import { sameHash, sha256File, sha256Text } from "../lib/hash";
import { friendlyError } from "../lib/errors";
import { ACTION_LABELS, type ActionName } from "../lib/actions";
import { CopyHash, DecisionView, Empty, ErrorBox, FsmProgress, Loading, StatusBadge, TxRef } from "../components/ui";

export const modelLabel = (models: ModelRecord[] | null | undefined, hash: string) => {
  const m = models?.find((x) => sameHash(x.hash, hash));
  return m ? `v${m.id} · F1 ${(m.f1Bp / 100).toFixed(2).replace(".", ",")} %${m.active ? "" : " (вимкнена)"}` : shortHash(hash);
};

export function CaseCardPage({ caseId }: { caseId: number }) {
  const { reads, cfg, address, roles, version, sendTx, apiOnline } = useApp();
  const [showAll, setShowAll] = useState(false);

  const chain = useAsync(async () => {
    const c = await readCase(reads!, caseId);
    const ev = await readEvidence(reads!, caseId, cfg!.fromBlock);
    const models = await readModels(reads!, cfg!.fromBlock);
    return { c, ev, models };
  }, [reads, caseId, version]);

  const detail = useAsync<CaseDetail | null>(async () => {
    try { return await api.caseDetail(caseId); } catch { return null; }
  }, [caseId, version, apiOnline]);

  const analysts = useAsync(() => roleMembers(reads!.cases, ROLE_HASH.analyst, cfg!.fromBlock), [reads, version]);

  if (!reads || !cfg || chain.loading) return <Loading />;
  if (chain.error || !chain.data) return <ErrorBox text={`Не вдалося прочитати справу #${caseId} з ланцюга: ${chain.error ?? ""}`} onRetry={chain.reload} />;
  const { c, ev, models } = chain.data;
  const d = detail.data;
  const isAssignee = !!address && c.analyst.toLowerCase() === address.toLowerCase();
  const allowed = allowedActions(c.statusNum, roles, isAssignee);
  const visible = showAll ? actionsByStatus(c.statusNum) : allowed;
  const can = (a: CaseAction) => roleAllows(a, roles, isAssignee);
  // у демонстраційному режимі кнопки активні: відмову дає сам контракт
  const dis = (a: CaseAction) => !showAll && !can(a);

  return (
    <section>
      <div className="head">
        <a href="#/cases">← До списку</a>
        <h2>Справа #{c.id}</h2>
        <StatusBadge status={c.status} />
        <button onClick={() => { chain.reload(); detail.reload(); }}>Оновити</button>
      </div>
      <FsmProgress status={c.status} />
      <div className="card">
        <div className="grid2">
          <div>
            <div className="kv"><span>Транзакція (txId)</span><b>{d?.txId ?? "—"}</b></div>
            <div className="kv"><span>Хеш транзакції</span><CopyHash value={c.txHash} /></div>
            <div className="kv"><span>Статус (з ланцюга)</span><b>{statusLabel(c.status)}</b></div>
            <div className="kv"><span>Аналітик</span>{c.analyst ? <CopyHash value={c.analyst} /> : <b>не призначено</b>}</div>
          </div>
          <div>
            <div className="kv"><span>Оцінка ризику</span><b>{formatScoreBp(c.scoreBp)}</b></div>
            <div className="kv"><span>Відкрито</span><b>{formatTs(c.openedAt)}</b></div>
            <div className="kv"><span>Призначено / повернено</span><b>{formatTs(c.assignedAt)}</b></div>
            <div className="kv"><span>Хеш висновку</span><CopyHash value={c.conclusionHash} /></div>
          </div>
        </div>
      </div>

      <h3>Рішення моделі</h3>
      <div className="card">
        {detail.loading ? <Loading /> : d ? (
          <DecisionView d={d.decision} modelLabel={modelLabel(models, d.decision.modelHash)} />
        ) : (
          <>
            <div className="banner warn">API недоступне: фактори й сусідів показати неможливо. Нижче дані запису в ланцюгу.</div>
            <div className="kv"><span>Версія моделі</span><b>{c.modelHash ? modelLabel(models, c.modelHash) : "—"}</b></div>
            <div className="kv"><span>Хеш моделі</span><CopyHash value={c.modelHash} /></div>
            <div className="kv"><span>Хеш вхідних даних</span><CopyHash value={c.inputHash} /></div>
            <div className="kv"><span>Крок</span><b>{c.step ?? "—"}</b></div>
          </>
        )}
      </div>

      <h3>Докази ({ev.length})</h3>
      {ev.length === 0 ? <Empty text="Доказів ще немає." /> : ev.map((e) => <EvidenceItem key={e.index} caseId={c.id} e={e} />)}

      <h3>Дії</h3>
      <div className="card actions">
        <label className="small"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> Показати всі дії для цього стану (демонстрація відмови контракту)</label>
        {visible.length === 0 && <Empty text={roles.supervisor || roles.analyst ? "У цьому стані для вашої ролі дій немає." : "Для вашої ролі дії над справою недоступні."} />}
        {(visible.includes("assign") || visible.includes("reassign")) && (
          <AssignBox
            caseId={c.id}
            mode={visible.includes("assign") ? "assign" : "reassign"}
            analysts={analysts.data ?? []}
            disabled={dis(visible.includes("assign") ? "assign" : "reassign")}
            onSubmit={(addr) => sendTx(ACTION_TITLES[visible.includes("assign") ? "assign" : "reassign"], (k) =>
              visible.includes("assign") ? k.cases.assign(c.id, addr) : k.cases.reassign(c.id, addr))}
          />
        )}
        {visible.includes("addEvidence") && (
          <UploadBox disabled={dis("addEvidence")} caseId={c.id} />
        )}
        {visible.includes("escalate") && (
          <EscalateBox
            disabled={dis("escalate")}
            onSubmit={async (text) => {
              const h = await sha256Text(text);
              return sendTx(ACTION_TITLES.escalate, (k) => k.cases.escalate(c.id, h));
            }}
          />
        )}
        {visible.includes("returnForRework") && (
          <button disabled={dis("returnForRework")} onClick={() => void sendTx(ACTION_TITLES.returnForRework, (k) => k.cases.returnForRework(c.id))}>
            {ACTION_TITLES.returnForRework}
          </button>
        )}
        {visible.includes("closeConfirmed") && (
          <div className="row">
            <button className="danger" disabled={dis("closeConfirmed")} onClick={() => void sendTx(ACTION_TITLES.closeConfirmed, (k) => k.cases.close(c.id, true))}>{ACTION_TITLES.closeConfirmed}</button>
            <button disabled={dis("closeDismissed")} onClick={() => void sendTx(ACTION_TITLES.closeDismissed, (k) => k.cases.close(c.id, false))}>{ACTION_TITLES.closeDismissed}</button>
          </div>
        )}
      </div>
      {!address && <div className="banner">Підключіть гаманець, щоб виконувати дії.</div>}

      {d && d.history.length > 0 && (
        <>
          <h3>Історія справи (кеш API)</h3>
          <table className="tbl">
            <thead><tr><th>Дія</th><th>Виконавець</th><th>Час</th><th>Транзакція</th></tr></thead>
            <tbody>{d.history.map((h, i) => (
              <tr key={i}><td>{ACTION_LABELS[h.action as ActionName] ?? h.action}</td><td>{shortHash(h.actor)}</td><td>{formatTs(h.timestamp)}</td><td><TxRef hash={h.txHash} /></td></tr>
            ))}</tbody>
          </table>
        </>
      )}
      <p className="muted small">Повну історію з ланцюга дивіться на екрані <a href="#/audit">«Журнал аудиту»</a>.</p>
    </section>
  );
}

function AssignBox({ caseId, mode, analysts, disabled, onSubmit }: {
  caseId: number; mode: "assign" | "reassign"; analysts: string[]; disabled: boolean; onSubmit: (a: string) => Promise<boolean>;
}) {
  const [addr, setAddr] = useState("");
  return (
    <div className="box">
      <b>{ACTION_TITLES[mode]}</b>
      <div className="row">
        <select aria-label="Аналітик" value={analysts.includes(addr) ? addr : ""} onChange={(e) => setAddr(e.target.value)}>
          <option value="">— обрати зі списку —</option>
          {analysts.map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
        <input placeholder="або адреса 0x…" value={addr} onChange={(e) => setAddr(e.target.value.trim())} size={44} aria-label="Адреса аналітика" />
        <button disabled={disabled || !isAddress(addr)} data-case={caseId} onClick={() => void onSubmit(addr)}>{mode === "assign" ? "Призначити" : "Замінити"}</button>
      </div>
      {mode === "reassign" && <div className="muted small">Заміна можлива лише після спливу строку або якщо аналітик втратив роль.</div>}
    </div>
  );
}

function EscalateBox({ disabled, onSubmit }: { disabled: boolean; onSubmit: (t: string) => Promise<boolean> }) {
  const [text, setText] = useState("");
  const [hash, setHash] = useState("");
  return (
    <div className="box">
      <b>{ACTION_TITLES.escalate}</b>
      <textarea rows={4} placeholder="Висновок аналітика. У ланцюг піде лише його SHA-256." value={text}
        onChange={(e) => { setText(e.target.value); void sha256Text(e.target.value).then(setHash); }} aria-label="Висновок" />
      {text && <div className="small muted">SHA-256 висновку: <code>{hash}</code></div>}
      <button disabled={disabled || !text.trim()} onClick={() => void onSubmit(text.trim())}>Передати керівнику</button>
    </div>
  );
}

function UploadBox({ caseId, disabled }: { caseId: number; disabled: boolean }) {
  const { sendTx, notify, apiOnline } = useApp();
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const submit = async () => {
    if (!file) return;
    setBusy(true);
    try {
      const local = await sha256File(file);
      const up = await api.upload(file, caseId);
      const apiHash = up.sha256.startsWith("0x") ? up.sha256 : "0x" + up.sha256;
      if (!sameHash(local, apiHash)) throw new Error("SHA-256, який повернув сервер, не збігається з локальним. Запис скасовано.");
      const ok = await sendTx(`Запис доказу (${formatBytes(up.size)})`, (k) => k.registry.addEvidence(caseId, up.cid, local));
      if (ok) { setFile(null); if (input.current) input.current.value = ""; }
    } catch (e) {
      notify("err", `Завантаження доказу: ${friendlyError(e)}`);
    } finally { setBusy(false); }
  };

  return (
    <div className="box">
      <b>{ACTION_TITLES.addEvidence}</b>
      <div className="row">
        <input ref={input} type="file" aria-label="Файл доказу" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <button disabled={disabled || !file || busy || apiOnline === false} onClick={() => void submit()}>{busy ? "Завантаження…" : "Завантажити та записати в ланцюг"}</button>
      </div>
      <div className="muted small">Файл шифрується на сервері; у ланцюг записується CID і SHA-256 оригіналу{apiOnline === false ? ". API недоступне: завантаження неможливе." : "."}</div>
    </div>
  );
}

interface VerifyOutcome {
  local: string; chainHash: string; chainOk: boolean | null; api: { ok: boolean } | null; apiError?: string; ok: boolean;
}

function EvidenceItem({ caseId, e }: { caseId: number; e: ChainEvidence }) {
  const { reads, apiOnline } = useApp();
  const [res, setRes] = useState<VerifyOutcome | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const check = async (file: File) => {
    setBusy(true); setErr(null); setRes(null);
    try {
      const local = await sha256File(file);
      const chainOk: boolean = await reads!.registry.verifyEvidence(caseId, e.index, local);
      let apiRes: { ok: boolean } | null = null;
      let apiError: string | undefined;
      try { apiRes = await api.verify(file, caseId, e.index); } catch (x) { apiError = friendlyError(x); }
      const localMatch = sameHash(local, e.contentHash);
      setRes({ local, chainHash: e.contentHash, chainOk, api: apiRes, apiError, ok: localMatch && chainOk && (apiRes ? apiRes.ok : true) });
    } catch (x) { setErr(friendlyError(x)); } finally { setBusy(false); }
  };

  return (
    <div className="card evidence">
      <div className="kv"><span>Доказ №{e.index + 1}</span><b>{formatTs(e.addedAt)}</b></div>
      <div className="kv"><span>CID</span><CopyHash value={e.cid} /></div>
      <div className="kv"><span>SHA-256</span><CopyHash value={e.contentHash} /></div>
      <div className="kv"><span>Автор</span><CopyHash value={e.author} /></div>
      <div className="kv"><span>Транзакція запису</span><TxRef hash={e.txHash} /></div>
      <div className="row">
        <label className="filebtn">
          Перевірити цілісність
          <input type="file" aria-label={`Перевірити цілісність доказу ${e.index + 1}`} data-evidence={e.index} onChange={(ev) => { const f = ev.target.files?.[0]; if (f) void check(f); ev.target.value = ""; }} />
        </label>
        {busy && <span className="muted">Перевірка…</span>}
      </div>
      {err && <ErrorBox text={err} />}
      {res && (
        <div className={`verify ${res.ok ? "ok" : "bad"}`} role="status">
          <b>{res.ok ? "✔ Файл цілий: хеш збігається з записаним у ланцюгу" : "✖ Файл змінено: хеш не збігається з записаним у ланцюгу"}</b>
          <div className="small">SHA-256 файлу (браузер): <code>{res.local}</code></div>
          <div className="small">Хеш у ланцюгу: <code>{res.chainHash}</code></div>
          <div className="small">verifyEvidence у ланцюгу: {res.chainOk ? "збігається" : "не збігається"}</div>
          <div className="small">POST /api/evidence/verify: {res.api ? (res.api.ok ? "збігається" : "не збігається") : `недоступно (${res.apiError ?? (apiOnline === false ? "API офлайн" : "")})`}</div>
        </div>
      )}
    </div>
  );
}
