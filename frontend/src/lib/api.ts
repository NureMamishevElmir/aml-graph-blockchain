import { API_BASE } from "./config";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`${API_BASE}${path}`, init);
  } catch {
    throw new ApiError(0, "API_DOWN", "API недоступне. Екрани, що читають ланцюг напряму, працюють.");
  }
  if (!r.ok) {
    let code = "HTTP_" + r.status;
    let msg = `API повернуло помилку ${r.status}`;
    try {
      const j = await r.json();
      if (j?.error) code = j.error;
      if (j?.message) msg = j.message;
    } catch { /* тіло не JSON */ }
    throw new ApiError(r.status, code, msg);
  }
  return (await r.json()) as T;
}

export interface Factor { feature: string; contribution: number; value: number }
export interface Neighbor { txId: string; order: number; prob: number; direction: "in" | "out" }
export interface Decision {
  txId: string; txHash: string; step: number; prob: number; scoreBp: number; threshold: number;
  modelHash: string; inputHash: string; label: "illicit" | "licit" | "unknown";
  factors: Factor[]; neighbors: Neighbor[];
  onChain?: { flagged: boolean; scoreBp: number; modelHash: string; caseId: number | null };
}
export interface CaseRow {
  id: number; txId: string; txHash: string; status: string; analyst: string; scoreBp: number; openedAt: number; openTx: string;
}
export interface EvidenceRow { index: number; cid: string; contentHash: string; author: string; addedAt: number; txHash: string }
export interface CaseDetail extends CaseRow {
  conclusionHash: string; evidence: EvidenceRow[]; decision: Decision;
  history: { action: string; actor: string; blockNumber: number; timestamp: number; txHash: string }[];
}
export interface StepRow { step: number; nodes: number; flagged: number }
export interface ScoreRow { txId: string; txHash: string; prob: number; scoreBp: number; flagged: boolean; caseId: number | null }
export interface ModelInfo {
  name: string; sha256: string; f1Bp: number; threshold: number; registeredOnChain: boolean;
  all: { name: string; sha256: string; f1Bp: number; onChain: boolean }[];
}
export interface OracleStatus { address: string; running: boolean; lastStep: number | null; processed: number; pending: number; lastError: string | null }
export interface OracleRun { step: number; scored: number; flagged: number; casesOpened: number; txHashes: string[]; seconds: number }
export interface UploadResult { cid: string; sha256: string; size: number; encrypted: boolean }
export interface VerifyResult { ok: boolean; fileHash: string; chainHash: string }
export interface Health { status: string; chain: boolean; db: boolean; model: string }

export const api = {
  health: () => request<Health>("/api/health"),
  model: () => request<ModelInfo>("/api/model"),
  steps: () => request<StepRow[]>("/api/steps"),
  scores: (step: number, top = 50) => request<ScoreRow[]>(`/api/steps/${step}/scores?top=${top}`),
  transaction: (txId: string) => request<Decision>(`/api/transactions/${encodeURIComponent(txId)}`),
  cases: (p: { analyst?: string; status?: string } = {}) => {
    const q = new URLSearchParams({ sort: "score" });
    if (p.analyst) q.set("analyst", p.analyst);
    if (p.status) q.set("status", p.status);
    return request<CaseRow[]>(`/api/cases?${q}`);
  },
  caseDetail: (id: number) => request<CaseDetail>(`/api/cases/${id}`),
  oracleStatus: () => request<OracleStatus>("/api/oracle/status"),
  oracleRun: (step: number) => request<OracleRun>(`/api/oracle/run?step=${step}`, { method: "POST" }),
  upload: (file: File, caseId: number) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("caseId", String(caseId));
    return request<UploadResult>("/api/evidence/upload", { method: "POST", body: fd });
  },
  verify: (file: File, caseId: number, index: number) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("caseId", String(caseId));
    fd.append("index", String(index));
    return request<VerifyResult>("/api/evidence/verify", { method: "POST", body: fd });
  },
};
