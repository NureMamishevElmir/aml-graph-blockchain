// Імітація REST API з docs/API.md для розробки інтерфейсу без бекенду.
// Справи, докази й журнал читаються з локального вузла Hardhat; оцінки й пояснення моделі — вигадані (детерміновані).
//   node mock/server.mjs        (порт 8000, змінні: PORT, RPC_URL)
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";
import { Contract, JsonRpcProvider, id as keccakId, keccak256, toUtf8Bytes } from "ethers";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const PORT = Number(process.env.PORT ?? 8000);
const RPC = process.env.RPC_URL ?? "http://127.0.0.1:8545";
const dep = JSON.parse(fs.readFileSync(path.join(root, "public", "deployments.json"), "utf8"));
const abi = (n) => JSON.parse(fs.readFileSync(path.join(root, "src", "abi", `${n}.json`), "utf8"));
const provider = new JsonRpcProvider(RPC);
const audit = new Contract(dep.AuditLog, abi("AuditLog"), provider);
const registry = new Contract(dep.EntityRegistry, abi("EntityRegistry"), provider);
const cases = new Contract(dep.CaseManager, abi("CaseManager"), provider);

const STATUS = ["None", "Opened", "InProgress", "Escalated", "Confirmed", "Dismissed"];
const THRESHOLD = 0.8;
const store = new Map(); // cid -> { buf, sha }
const txIdOf = new Map();
for (let i = 900000; i < 910000; i++) txIdOf.set(keccak256(toUtf8Bytes(String(i))), String(i));

const send = (res, code, body, type = "application/json") => {
  res.writeHead(code, { "Content-Type": type, "Access-Control-Allow-Origin": "*" });
  res.end(type === "application/json" ? JSON.stringify(body, (_, v) => (typeof v === "bigint" ? Number(v) : v)) : body);
};
const fail = (res, code, error, message) => send(res, code, { error, message });

function parseMultipart(buf, contentType) {
  const boundary = "--" + /boundary=(.+)$/.exec(contentType)[1];
  const fields = {}; let file = null;
  const parts = buf.toString("latin1").split(boundary).slice(1, -1);
  let offset = 0;
  for (const raw of parts) {
    const start = buf.indexOf(Buffer.from(raw, "latin1"), offset);
    offset = start + raw.length;
    const sep = raw.indexOf("\r\n\r\n");
    const head = raw.slice(0, sep);
    const body = buf.subarray(start + sep + 4, start + raw.length - 2);
    const name = /name="([^"]+)"/.exec(head)[1];
    if (/filename=/.test(head)) file = body; else fields[name] = body.toString("utf8");
  }
  return { fields, file };
}

function pseudo(txId) { let h = 0; for (const c of txId) h = (h * 131 + c.charCodeAt(0)) % 100003; return h; }
function fakeDecision(txId, flag) {
  const r = pseudo(txId);
  const prob = flag ? Number(flag.scoreBp) / 10000 : 0.2 + (r % 700) / 1000;
  const txHash = keccak256(toUtf8Bytes(txId));
  return {
    txId, txHash, step: flag ? Number(flag.step) : 43, prob, scoreBp: Math.round(prob * 10000), threshold: THRESHOLD,
    modelHash: flag?.exists ? flag.modelHash : keccakId("mock-model"), inputHash: flag?.exists ? flag.inputHash : keccakId("mock-input:" + txId),
    label: r % 3 === 0 ? "illicit" : r % 3 === 1 ? "licit" : "unknown",
    factors: [
      { feature: "local_feat_12", contribution: 1.27, value: 3.1 }, { feature: "agg_feat_5", contribution: 0.84, value: 1.9 },
      { feature: "in_degree", contribution: 0.52, value: 7 }, { feature: "local_feat_3", contribution: -0.41, value: -0.2 },
      { feature: "out_degree", contribution: -0.18, value: 1 },
    ],
    neighbors: [
      { txId: String(Number(txId) + 1), order: 1, prob: 0.71, direction: "in" }, { txId: String(Number(txId) + 2), order: 1, prob: 0.34, direction: "out" },
      { txId: String(Number(txId) + 3), order: 2, prob: 0.12, direction: "out" },
    ],
    onChain: { flagged: !!flag?.exists, scoreBp: flag?.exists ? Number(flag.scoreBp) : 0, modelHash: flag?.exists ? flag.modelHash : "0x" + "0".repeat(64), caseId: null },
  };
}

async function caseRow(i) {
  const k = await cases.getCase(i);
  const flag = await registry.getFlag(k.txHash);
  const logs = await cases.queryFilter(cases.filters.CaseOpened(i), 0);
  return {
    id: i, txId: txIdOf.get(k.txHash) ?? "", txHash: k.txHash, status: STATUS[Number(k.status)],
    analyst: k.analyst === "0x0000000000000000000000000000000000000000" ? "" : k.analyst,
    scoreBp: Number(flag.scoreBp), openedAt: Number(k.openedAt), openTx: logs[0]?.transactionHash ?? "", _flag: flag, conclusionHash: k.conclusionHash,
  };
}
const strip = ({ _flag, ...r }) => r;

async function handle(req, res) {
  const url = new URL(req.url, "http://x");
  const p = url.pathname;
  if (req.method === "OPTIONS") return send(res, 204, "");
  const chunks = []; for await (const c of req) chunks.push(c);
  const body = Buffer.concat(chunks);

  if (p === "/api/health") return send(res, 200, { status: "ok", chain: true, db: true, model: "mock" });
  if (p === "/api/config") return send(res, 200, { chainId: dep.chainId, rpcUrl: RPC, explorerTxUrl: "", contracts: { AuditLog: dep.AuditLog, EntityRegistry: dep.EntityRegistry, CaseManager: dep.CaseManager }, ipfsGateway: `http://localhost:${PORT}/api/evidence/file/` });
  if (p === "/api/model") {
    const n = Number(await audit.modelCount());
    const all = [];
    for (let i = 1; i <= n; i++) { const h = await audit.modelHashOf(i); const m = await audit.getModel(h); all.push({ name: `model-v${i}`, sha256: h, f1Bp: Number(m.f1Bp), onChain: true }); }
    return send(res, 200, { ...all[0], threshold: THRESHOLD, registeredOnChain: true, all });
  }
  if (p === "/api/steps") return send(res, 200, [{ step: 42, nodes: 3900, flagged: 5 }, { step: 43, nodes: 4100, flagged: 12 }]);
  let m;
  if ((m = /^\/api\/steps\/(\d+)\/scores$/.exec(p))) {
    const top = Number(url.searchParams.get("top") ?? 50);
    const rows = [];
    for (let i = 0; i < Math.min(top, 20); i++) {
      const txId = String(904300 + i);
      const th = keccak256(toUtf8Bytes(txId));
      const flag = await registry.getFlag(th);
      const prob = flag.exists ? Number(flag.scoreBp) / 10000 : 0.78 - i * 0.03;
      rows.push({ txId, txHash: th, prob, scoreBp: Math.round(prob * 10000), flagged: !!flag.exists, caseId: flag.exists ? Number(await cases.caseOfTx(th)) : null });
    }
    return send(res, 200, rows.sort((a, b) => b.prob - a.prob));
  }
  if ((m = /^\/api\/transactions\/(\d+)$/.exec(p))) {
    const th = keccak256(toUtf8Bytes(m[1]));
    const flag = await registry.getFlag(th);
    const d = fakeDecision(m[1], flag.exists ? flag : null);
    if (flag.exists) d.onChain.caseId = Number(await cases.caseOfTx(th));
    return send(res, 200, d);
  }
  if (p === "/api/cases") {
    const n = Number(await cases.caseCount());
    let rows = await Promise.all(Array.from({ length: n }, (_, i) => caseRow(i + 1)));
    const an = url.searchParams.get("analyst"), st = url.searchParams.get("status");
    if (an) rows = rows.filter((r) => r.analyst.toLowerCase() === an.toLowerCase());
    if (st) rows = rows.filter((r) => r.status === st);
    return send(res, 200, rows.sort((a, b) => b.scoreBp - a.scoreBp).map(strip));
  }
  if ((m = /^\/api\/cases\/(\d+)$/.exec(p))) {
    const i = Number(m[1]);
    if (i < 1 || i > Number(await cases.caseCount())) return fail(res, 404, "NOT_FOUND", "Справу не знайдено");
    const r = await caseRow(i);
    const n = Number(await registry.evidenceCount(i));
    const logs = await registry.queryFilter(registry.filters.EvidenceAdded(i), 0);
    const evidence = [];
    for (let k = 0; k < n; k++) { const e = await registry.evidenceAt(i, k); evidence.push({ index: k, cid: logs[k]?.args[1] ?? "", contentHash: e.contentHash, author: e.author, addedAt: Number(e.addedAt), txHash: logs[k]?.transactionHash ?? "" }); }
    const d = fakeDecision(r.txId || "0", r._flag); d.onChain.caseId = i;
    const acts = await audit.queryFilter(audit.filters.ActionLogged(null, null, i), 0);
    const names = ["ENTITY_FLAGGED", "CASE_OPENED", "CASE_ASSIGNED", "CASE_REASSIGNED", "EVIDENCE_ADDED", "CASE_ESCALATED", "CASE_RETURNED", "CASE_CONFIRMED", "CASE_DISMISSED"];
    const history = acts.map((l) => ({ action: names.find((x) => keccakId(x) === l.args[1]) ?? l.args[1], actor: l.args[0], blockNumber: l.blockNumber, timestamp: Number(l.args[4]), txHash: l.transactionHash }));
    return send(res, 200, { ...strip(r), conclusionHash: r.conclusionHash, evidence, decision: d, history });
  }
  if (p === "/api/evidence/upload" && req.method === "POST") {
    const { file } = parseMultipart(body, req.headers["content-type"]);
    if (!file) return fail(res, 400, "NO_FILE", "Файл не передано");
    const sha = crypto.createHash("sha256").update(file).digest("hex");
    const cid = "bafy" + sha.slice(0, 40);
    store.set(cid, { buf: file, sha });
    return send(res, 200, { cid, sha256: sha, size: file.length, encrypted: true });
  }
  if ((m = /^\/api\/evidence\/file\/(.+)$/.exec(p))) {
    const f = store.get(m[1]);
    return f ? send(res, 200, f.buf, "application/octet-stream") : fail(res, 404, "NOT_FOUND", "Файл не знайдено");
  }
  if (p === "/api/evidence/verify" && req.method === "POST") {
    const { fields, file } = parseMultipart(body, req.headers["content-type"]);
    const fileHash = "0x" + crypto.createHash("sha256").update(file).digest("hex");
    try {
      const e = await registry.evidenceAt(Number(fields.caseId), Number(fields.index));
      return send(res, 200, { ok: e.contentHash.toLowerCase() === fileHash, fileHash, chainHash: e.contentHash });
    } catch { return fail(res, 404, "NOT_FOUND", "Такого доказу немає"); }
  }
  if (p === "/api/oracle/status") return send(res, 200, { address: (await provider.listAccounts())[1]?.address ?? "", running: false, lastStep: 43, processed: 3, pending: 0, lastError: null });
  if (p === "/api/oracle/run" && req.method === "POST") return send(res, 200, { step: Number(url.searchParams.get("step")), scored: 4100, flagged: 0, casesOpened: 0, txHashes: [], seconds: 1.4 });
  if (p === "/api/audit/models") return send(res, 200, []);
  return fail(res, 404, "NOT_FOUND", "Невідомий шлях " + p);
}

http.createServer((req, res) => handle(req, res).catch((e) => { console.error(e); fail(res, 503, "UNAVAILABLE", String(e.message ?? e)); }))
  .listen(PORT, () => console.log(`mock API: http://localhost:${PORT}`));
