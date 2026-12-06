import { ethers } from "hardhat";
import { time } from "@nomicfoundation/hardhat-network-helpers";

export const SLA = 14 * 24 * 3600;
export const h = (s: string) => ethers.keccak256(ethers.toUtf8Bytes(s));
export const MODEL = h("model-lgbm-v1");
export const INPUT = h("input-step-43");
export const tx = (n: number) => ethers.zeroPadValue(ethers.toBeHex(n + 1000), 32);

export const Status = { None: 0, Opened: 1, InProgress: 2, Escalated: 3, Confirmed: 4, Dismissed: 5 } as const;

export async function deploy() {
  const [admin, oracle, supervisor, analyst, analyst2, outsider, auditor] = await ethers.getSigners();

  const audit = await (await ethers.getContractFactory("AuditLog")).deploy(admin.address);
  const registry = await (await ethers.getContractFactory("EntityRegistry")).deploy(admin.address, await audit.getAddress());
  const cases = await (await ethers.getContractFactory("CaseManager")).deploy(
    admin.address, await registry.getAddress(), await audit.getAddress(), SLA);

  await registry.setCaseManager(await cases.getAddress());
  const WRITER = await audit.WRITER_ROLE();
  await audit.grantRole(WRITER, await registry.getAddress());
  await audit.grantRole(WRITER, await cases.getAddress());

  await registry.grantRole(await registry.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.SUPERVISOR_ROLE(), supervisor.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst2.address);

  await audit.registerModel(MODEL, "ipfs://model-lgbm-v1", 7900);

  return { audit, registry, cases, admin, oracle, supervisor, analyst, analyst2, outsider, auditor };
}

export type Fixture = Awaited<ReturnType<typeof deploy>>;

/** Позначає транзакцію n і відкриває справу; повертає caseId. */
export async function openCase(f: Fixture, n = 1, score = 9000) {
  await f.registry.connect(f.oracle).flagEntity(tx(n), score, MODEL, 43, INPUT);
  await f.cases.connect(f.oracle).openCase(tx(n));
  return Number(await f.cases.caseCount());
}

export async function toInProgress(f: Fixture, n = 1) {
  const id = await openCase(f, n);
  await f.cases.connect(f.supervisor).assign(id, f.analyst.address);
  return id;
}

export async function toEscalated(f: Fixture, n = 1) {
  const id = await toInProgress(f, n);
  await f.cases.connect(f.analyst).escalate(id, h("conclusion"));
  return id;
}

export { time };
