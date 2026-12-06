import { Contract, JsonRpcProvider, Network, id, ZeroHash, type ContractRunner, type EventLog, type Log } from "ethers";
import auditAbi from "../abi/AuditLog.json";
import registryAbi from "../abi/EntityRegistry.json";
import casesAbi from "../abi/CaseManager.json";
import type { AppConfig } from "./config";
import { Status, statusName, type Roles } from "./fsm";

export const ROLE_HASH = {
  admin: ZeroHash,
  analyst: id("ANALYST_ROLE"),
  supervisor: id("SUPERVISOR_ROLE"),
  oracle: id("ORACLE_ROLE"),
  writer: id("WRITER_ROLE"),
} as const;

export function makeProvider(cfg: AppConfig): JsonRpcProvider {
  const net = Network.from(cfg.chainId);
  return new JsonRpcProvider(cfg.rpcUrl, net, { staticNetwork: net, pollingInterval: 600, batchMaxCount: 1 });
}

export interface Contracts { audit: Contract; registry: Contract; cases: Contract }

export function getContracts(cfg: AppConfig, runner: ContractRunner): Contracts {
  return {
    audit: new Contract(cfg.contracts.AuditLog, auditAbi, runner),
    registry: new Contract(cfg.contracts.EntityRegistry, registryAbi, runner),
    cases: new Contract(cfg.contracts.CaseManager, casesAbi, runner),
  };
}

export async function readRoles(c: Contracts, address: string): Promise<Roles> {
  const [admin, analyst, supervisor, oracle] = await Promise.all([
    c.cases.hasRole(ROLE_HASH.admin, address),
    c.cases.hasRole(ROLE_HASH.analyst, address),
    c.cases.hasRole(ROLE_HASH.supervisor, address),
    c.cases.hasRole(ROLE_HASH.oracle, address),
  ]);
  return { admin, analyst, supervisor, oracle };
}

/** Поточні власники ролі: події RoleGranted/RoleRevoked, потім перевірка hasRole. */
export async function roleMembers(contract: Contract, role: string, fromBlock: number): Promise<string[]> {
  const logs = await contract.queryFilter(contract.filters.RoleGranted(role), fromBlock);
  const cand = [...new Set(logs.map((l) => (l as EventLog).args[1] as string))];
  const flags = await Promise.all(cand.map((a) => contract.hasRole(role, a)));
  return cand.filter((_, i) => flags[i]);
}

export interface ChainCase {
  id: number; txHash: string; status: string; statusNum: number; analyst: string; openedAt: number; assignedAt: number;
  conclusionHash: string; scoreBp: number | null; modelHash: string | null; inputHash: string | null; step: number | null;
}

const ZERO_ADDR = "0x0000000000000000000000000000000000000000";

export async function readCase(c: Contracts, caseId: number): Promise<ChainCase> {
  const k = await c.cases.getCase(caseId);
  const flag = await c.registry.getFlag(k.txHash);
  return {
    id: caseId,
    txHash: k.txHash,
    statusNum: Number(k.status),
    status: statusName(Number(k.status)),
    analyst: k.analyst === ZERO_ADDR ? "" : k.analyst,
    openedAt: Number(k.openedAt),
    assignedAt: Number(k.assignedAt),
    conclusionHash: k.conclusionHash === ZeroHash ? "" : k.conclusionHash,
    scoreBp: flag.exists ? Number(flag.scoreBp) : null,
    modelHash: flag.exists ? flag.modelHash : null,
    inputHash: flag.exists ? flag.inputHash : null,
    step: flag.exists ? Number(flag.step) : null,
  };
}

/** Усі справи прямо з ланцюга (запасний шлях, коли API недоступне). */
export async function readAllCases(c: Contracts): Promise<ChainCase[]> {
  const n = Number(await c.cases.caseCount());
  const out = await Promise.all(Array.from({ length: n }, (_, i) => readCase(c, i + 1)));
  return out;
}

export interface ChainEvidence { index: number; contentHash: string; author: string; addedAt: number; cid: string; txHash: string }

export async function readEvidence(c: Contracts, caseId: number, fromBlock: number): Promise<ChainEvidence[]> {
  const n = Number(await c.registry.evidenceCount(caseId));
  const logs = (await c.registry.queryFilter(c.registry.filters.EvidenceAdded(caseId), fromBlock)) as EventLog[];
  const out: ChainEvidence[] = [];
  for (let i = 0; i < n; i++) {
    const e = await c.registry.evidenceAt(caseId, i);
    const log = logs[i];
    out.push({
      index: i,
      contentHash: e.contentHash,
      author: e.author,
      addedAt: Number(e.addedAt),
      cid: log ? (log.args[1] as string) : "",
      txHash: log?.transactionHash ?? "",
    });
  }
  return out;
}

export interface ModelRecord { hash: string; id: number; uri: string; f1Bp: number; active: boolean; registeredAt: number; txHash: string }

export async function readModels(c: Contracts, fromBlock: number): Promise<ModelRecord[]> {
  const logs = (await c.audit.queryFilter(c.audit.filters.ModelRegistered(), fromBlock)) as EventLog[];
  return Promise.all(
    logs.map(async (l) => {
      const hash = l.args[0] as string;
      const m = await c.audit.getModel(hash);
      return { hash, id: Number(m.id), uri: m.uri, f1Bp: Number(m.f1Bp), active: m.active, registeredAt: Number(m.registeredAt), txHash: l.transactionHash };
    }),
  );
}

export type AuditEntry =
  | { kind: "action"; actor: string; action: string; ref: bigint; dataHash: string; timestamp: number; blockNumber: number; logIndex: number; txHash: string }
  | { kind: "model"; modelHash: string; uri: string; f1Bp: number; blockNumber: number; logIndex: number; txHash: string; timestamp: number }
  | { kind: "modelOff"; modelHash: string; blockNumber: number; logIndex: number; txHash: string; timestamp: number }
  | { kind: "flag"; txHash: string; scoreBp: number; modelHash: string; step: number; inputHash: string; blockNumber: number; logIndex: number; tx: string; timestamp: number };

const pos = (l: Log) => ({ blockNumber: l.blockNumber, logIndex: l.index });

/** Читає журнал напряму з ланцюга: ActionLogged, ModelRegistered, ModelDeactivated, EntityFlagged. */
export async function readAudit(c: Contracts, fromBlock: number): Promise<AuditEntry[]> {
  const [acts, regs, offs, flags] = await Promise.all([
    c.audit.queryFilter(c.audit.filters.ActionLogged(), fromBlock),
    c.audit.queryFilter(c.audit.filters.ModelRegistered(), fromBlock),
    c.audit.queryFilter(c.audit.filters.ModelDeactivated(), fromBlock),
    c.registry.queryFilter(c.registry.filters.EntityFlagged(), fromBlock),
  ]);
  const blockTs = new Map<number, number>();
  const provider = c.audit.runner!.provider!;
  const nums = new Set<number>([...acts, ...regs, ...offs, ...flags].map((l) => l.blockNumber));
  await Promise.all([...nums].map(async (n) => {
    const b = await provider.getBlock(n);
    blockTs.set(n, b ? b.timestamp : 0);
  }));
  const out: AuditEntry[] = [];
  for (const l of acts as EventLog[]) {
    out.push({ kind: "action", actor: l.args[0], action: l.args[1], ref: l.args[2], dataHash: l.args[3], timestamp: Number(l.args[4]), txHash: l.transactionHash, ...pos(l) });
  }
  for (const l of regs as EventLog[]) {
    out.push({ kind: "model", modelHash: l.args[0], uri: l.args[1], f1Bp: Number(l.args[2]), txHash: l.transactionHash, timestamp: blockTs.get(l.blockNumber) ?? 0, ...pos(l) });
  }
  for (const l of offs as EventLog[]) {
    out.push({ kind: "modelOff", modelHash: l.args[0], txHash: l.transactionHash, timestamp: blockTs.get(l.blockNumber) ?? 0, ...pos(l) });
  }
  for (const l of flags as EventLog[]) {
    out.push({ kind: "flag", txHash: l.args[0], scoreBp: Number(l.args[1]), modelHash: l.args[2], step: Number(l.args[3]), inputHash: l.args[4], tx: l.transactionHash, timestamp: blockTs.get(l.blockNumber) ?? 0, ...pos(l) });
  }
  out.sort((a, b) => a.blockNumber - b.blockNumber || a.logIndex - b.logIndex);
  return out;
}

/** Хеш транзакції, у якій оракул записав позначку (для посилання в оглядач). */
export async function findFlagTx(c: Contracts, txHash: string, fromBlock: number): Promise<string | null> {
  const logs = await c.registry.queryFilter(c.registry.filters.EntityFlagged(txHash), fromBlock);
  return logs.length ? logs[0].transactionHash : null;
}

export const isFinalStatus = (s: number) => s === Status.Confirmed || s === Status.Dismissed;
