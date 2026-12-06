/**
 * Вимірювання газу: розгортання, усі функції, що змінюють стан, оптимізації до/після
 * (NaiveRegistry проти EntityRegistry) і вартість головного сценарію.
 *   npx hardhat run scripts/measureGas.ts   ->  docs/gas.json
 * Ціни газу та курс ETH – припущення, їх можна змінити змінними GAS_GWEI_LOW, GAS_GWEI_HIGH, ETH_USD.
 */
import * as fs from "fs";
import * as path from "path";
import { ethers } from "hardhat";
import { ROOT } from "./lib/common";

const GWEI_LOW = Number(process.env.GAS_GWEI_LOW ?? 5);
const GWEI_HIGH = Number(process.env.GAS_GWEI_HIGH ?? 30);
const ETH_USD = Number(process.env.ETH_USD ?? 3000);
const h = (s: string) => ethers.keccak256(ethers.toUtf8Bytes(s));

async function main() {
  const [admin, oracle, supervisor, analyst, analyst2] = await ethers.getSigners();
  const gas: Record<string, number> = {};
  const rec = async (label: string, p: Promise<any>) => {
    const r = await (await p).wait();
    gas[label] = Number(r.gasUsed);
    return r;
  };
  const deploy = async (name: string, ...a: unknown[]) => {
    const c = await (await ethers.getContractFactory(name)).deploy(...a);
    gas["deploy:" + name] = Number((await c.deploymentTransaction()!.wait())!.gasUsed);
    return c;
  };

  const audit = await deploy("AuditLog", admin.address);
  const registry = await deploy("EntityRegistry", admin.address, await audit.getAddress());
  const cases = await deploy("CaseManager", admin.address, await registry.getAddress(), await audit.getAddress(), 14 * 86400);
  const naive = await deploy("NaiveRegistry");

  await rec("EntityRegistry.setCaseManager", registry.setCaseManager(await cases.getAddress()));
  await rec("AuditLog.grantRole (WRITER)", audit.grantRole(await audit.WRITER_ROLE(), await registry.getAddress()));
  await audit.grantRole(await audit.WRITER_ROLE(), await cases.getAddress());
  await rec("EntityRegistry.grantRole (ORACLE)", registry.grantRole(await registry.ORACLE_ROLE(), oracle.address));
  await cases.grantRole(await cases.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.SUPERVISOR_ROLE(), supervisor.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst2.address);

  const model = h("model-v1");
  await rec("AuditLog.registerModel", audit.registerModel(model, "ipfs://QmModelWeights", 7900));

  // головний сценарій
  const cid = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"; // типовий CID v1 (59 символів)
  const tx1 = h("tx-1"), input = h("input");
  await rec("EntityRegistry.flagEntity", registry.connect(oracle).flagEntity(tx1, 9200, model, 43, input));
  await rec("CaseManager.openCase", cases.connect(oracle).openCase(tx1));
  await rec("CaseManager.assign", cases.connect(supervisor).assign(1, analyst.address));
  await rec("EntityRegistry.addEvidence (1-й доказ)", registry.connect(analyst).addEvidence(1, cid, h("file-1")));
  await rec("EntityRegistry.addEvidence (2-й доказ)", registry.connect(analyst).addEvidence(1, cid, h("file-2")));
  await rec("CaseManager.escalate", cases.connect(analyst).escalate(1, h("conclusion")));
  await rec("CaseManager.returnForRework", cases.connect(supervisor).returnForRework(1));
  await cases.connect(analyst).escalate(1, h("conclusion2"));
  await rec("CaseManager.close", cases.connect(supervisor).close(1, true));
  // reassign / pause / replaceOracle / deactivate
  await registry.connect(oracle).flagEntity(h("tx-2"), 9000, model, 43, input);
  await cases.connect(oracle).openCase(h("tx-2"));
  await cases.connect(supervisor).assign(2, analyst.address);
  await ethers.provider.send("evm_increaseTime", [15 * 86400]);
  await ethers.provider.send("evm_mine", []);
  await rec("CaseManager.reassign", cases.connect(supervisor).reassign(2, analyst2.address));
  await rec("CaseManager.setSla", cases.setSla(7 * 86400));
  await rec("OracleManaged.replaceOracle", cases.replaceOracle(oracle.address, admin.address));
  await rec("OracleManaged.pause", cases.pause());
  await rec("OracleManaged.unpause", cases.unpause());
  await rec("AuditLog.deactivateModel", audit.deactivateModel(model));

  // до / після оптимізацій
  const before: Record<string, number> = {}, after: Record<string, number> = {};
  const model2 = h("model-v2");
  await audit.registerModel(model2, "ipfs://v2", 8000);
  await (await naive.flagEntity(h("tx-warm"), 1, model2, 1, input)).wait(); // прогрів лічильника: порівнюємо однакові умови
  await (await registry.connect(oracle).flagEntity(h("tx-warm"), 1, model2, 1, input)).wait();
  await rec("_after:flagEntity", registry.connect(oracle).flagEntity(h("tx-3"), 9300, model2, 44, input));
  after.flagEntity = gas["_after:flagEntity"]; delete gas["_after:flagEntity"];
  before.flagEntity = Number((await (await naive.flagEntity(h("tx-3"), 9300, model2, 44, input)).wait())!.gasUsed);
  // для addEvidence потрібна справа InProgress у EntityRegistry: використовуємо справу 2 (аналітик 2)
  const rs = await (await registry.connect(analyst2).addEvidence(2, cid, h("file-x"))).wait();
  after.addEvidence = Number(rs!.gasUsed);
  before.addEvidence = Number((await (await naive.connect(analyst2).addEvidence(2, cid, h("file-x"))).wait())!.gasUsed);
  const rs2 = await (await registry.connect(analyst2).addEvidence(2, cid, h("file-y"))).wait();
  after.addEvidence2 = Number(rs2!.gasUsed);
  before.addEvidence2 = Number((await (await naive.connect(analyst2).addEvidence(2, cid, h("file-y"))).wait())!.gasUsed);

  // вартість сценарію: flag + open + assign + 2 докази + escalate + close
  const scenarioKeys = ["EntityRegistry.flagEntity", "CaseManager.openCase", "CaseManager.assign",
    "EntityRegistry.addEvidence (1-й доказ)", "EntityRegistry.addEvidence (2-й доказ)", "CaseManager.escalate", "CaseManager.close"];
  const scenarioGas = scenarioKeys.reduce((s, k) => s + gas[k], 0);
  const cost = (g: number, gwei: number) => (g * gwei * 1e9) / 1e18;
  const scenarioCost = {
    gas: scenarioGas,
    steps: scenarioKeys,
    low: { gwei: GWEI_LOW, eth: cost(scenarioGas, GWEI_LOW), usd: cost(scenarioGas, GWEI_LOW) * ETH_USD },
    high: { gwei: GWEI_HIGH, eth: cost(scenarioGas, GWEI_HIGH), usd: cost(scenarioGas, GWEI_HIGH) * ETH_USD },
  };

  const out = { gas, optimizations: { before, after }, scenario: scenarioCost, assumptions: { GWEI_LOW, GWEI_HIGH, ETH_USD } };
  const p = path.join(ROOT, "docs", "gas.json");
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(out, null, 2));

  console.log("\nГаз по функціях:");
  for (const [k, v] of Object.entries(gas)) console.log(`  ${k.padEnd(44)} ${String(v).padStart(8)}`);
  console.log("\nОптимізації (до -> після):");
  for (const k of Object.keys(before)) console.log(`  ${k.padEnd(16)} ${before[k]} -> ${after[k]}  (${(((before[k] - after[k]) / before[k]) * 100).toFixed(1)}%)`);
  console.log(`\nСценарій: ${scenarioGas} газу; ${GWEI_LOW} gwei = ${scenarioCost.low.eth.toFixed(6)} ETH ≈ $${scenarioCost.low.usd.toFixed(2)}; ${GWEI_HIGH} gwei = ${scenarioCost.high.eth.toFixed(6)} ETH ≈ $${scenarioCost.high.usd.toFixed(2)}`);
  console.log("Збережено docs/gas.json");
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
