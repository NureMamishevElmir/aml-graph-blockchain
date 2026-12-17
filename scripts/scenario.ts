/**
 * Головний сценарій теми без інтерфейсу: порція транзакцій → позначка моделі → справа →
 * призначення → докази (з перевіркою цілісності) → висновок → закриття → читання історії з ланцюга.
 *   npx hardhat run scripts/scenario.ts --network localhost
 * На локальній мережі ролі беруться з акаунтів Hardhat; у Sepolia потрібні ключі
 * ORACLE_PRIVATE_KEY, SUPERVISOR_PRIVATE_KEY, ANALYST_PRIVATE_KEY у .env.
 */
import * as fs from "fs";
import * as path from "path";
import { ethers, network } from "hardhat";
import { ROOT, attach, deployAll, readDeployment, sha256Hex, txIdToBytes32, writeDeployment } from "./lib/common";
import { readModelRegistry } from "./seed";

const NAMES: Record<string, string> = {};
for (const n of ["ENTITY_FLAGGED", "CASE_OPENED", "CASE_ASSIGNED", "CASE_REASSIGNED", "EVIDENCE_ADDED",
  "CASE_ESCALATED", "CASE_RETURNED", "CASE_CONFIRMED", "CASE_DISMISSED"]) NAMES[ethers.keccak256(ethers.toUtf8Bytes(n))] = n;

const STATUS = ["None", "Opened", "InProgress", "Escalated", "Confirmed", "Dismissed"];

export async function runScenario(verbose = true) {
  const log = (...a: unknown[]) => verbose && console.log(...a);
  const signers = await ethers.getSigners();
  const local = network.name === "hardhat" || network.name === "localhost";
  const prov = ethers.provider;
  const wallet = (k?: string, fallback?: any) => (k ? new ethers.Wallet(k, prov) : fallback);

  let dep = network.name === "hardhat" ? undefined : readDeployment();
  if (!dep) {
    const r = await deployAll();
    dep = r.dep;
    if (local) {
      await (await r.registry.grantRole(await r.registry.ORACLE_ROLE(), signers[1].address)).wait();
      await (await r.cases.grantRole(await r.cases.ORACLE_ROLE(), signers[1].address)).wait();
      await (await r.cases.grantRole(await r.cases.SUPERVISOR_ROLE(), signers[2].address)).wait();
      await (await r.cases.grantRole(await r.cases.ANALYST_ROLE(), signers[3].address)).wait();
    }
    if (network.name !== "hardhat") writeDeployment(dep);
  }
  const { audit, registry, cases } = await attach(dep);

  // ключі з .env потрібні лише в Sepolia; локально ролі мають акаунти Hardhat
  const key = (name: string) => (local ? undefined : process.env[name]);
  const oracle = wallet(key("ORACLE_PRIVATE_KEY"), signers[1]);
  const supervisor = wallet(key("SUPERVISOR_PRIVATE_KEY"), signers[2]);
  const analyst = wallet(key("ANALYST_PRIVATE_KEY"), signers[3]);

  // версія моделі
  const models = readModelRegistry();
  const modelHash = models.length ? (models[0].sha256.startsWith("0x") ? models[0].sha256 : "0x" + models[0].sha256)
    : sha256Hex("demo-model-v1");
  if (!(await audit.isKnownModel(modelHash))) {
    await (await audit.registerModel(modelHash, "demo://model", models[0]?.f1_bp ?? 7500)).wait();
  }

  const tag = Date.now() % 100000;
  const txId = String(5000000 + tag);
  const txHash = txIdToBytes32(txId);
  const hashes: Record<string, string> = {};
  const step = async (label: string, p: Promise<any>) => {
    const r = await (await p).wait();
    hashes[label] = r.hash;
    log(`  ${label.padEnd(28)} газ ${String(r.gasUsed).padStart(7)}  tx ${r.hash}`);
    return r;
  };

  log(`\n== Сценарій на мережі ${network.name}, вузол Elliptic txId=${txId} ==`);
  await step("1. flagEntity (оракул)", registry.connect(oracle).flagEntity(txHash, 9200, modelHash, 43, sha256Hex(`features:${txId}`)));
  await step("2. openCase (оракул)", cases.connect(oracle).openCase(txHash));
  const caseId = Number(await cases.caseOfTx(txHash));
  await step("3. assign (керівник)", cases.connect(supervisor).assign(caseId, analyst.address));

  const dir = path.join(ROOT, "docs", "evidence");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `report-${txId}.txt`);
  fs.writeFileSync(file, `Звіт аналітика по транзакції ${txId}\nЛанцюжок із 4 переказів, дроблення суми, кінцева адреса в чорному списку.\n`);
  const fileHash = sha256Hex(fs.readFileSync(file));
  await step("4. addEvidence (аналітик)", registry.connect(analyst).addEvidence(caseId, "bafy-demo-" + fileHash.slice(2, 14), fileHash));

  // перевірка цілісності: справжній і підмінений файл
  const genuine = await registry.verifyEvidence(caseId, 0, sha256Hex(fs.readFileSync(file)));
  const tampered = path.join(dir, `report-${txId}-tampered.txt`);
  fs.writeFileSync(tampered, fs.readFileSync(file, "utf8").replace("4 переказів", "1 переказу"));
  const forged = await registry.verifyEvidence(caseId, 0, sha256Hex(fs.readFileSync(tampered)));
  log(`  перевірка цілісності: справжній файл -> ${genuine}, підмінений файл -> ${forged}`);

  await step("5. escalate (аналітик)", cases.connect(analyst).escalate(caseId, sha256Hex("висновок: підтверджено схему розшарування")));
  await step("6. close(true) (керівник)", cases.connect(supervisor).close(caseId, true));

  // історія з ланцюга без бекенду
  // від блоку розгортання AuditLog: публічні RPC (Infura) обмежують діапазон eth_getLogs
  const fromBlock = dep.blocks?.AuditLog ?? 0;
  const events = await audit.queryFilter(audit.filters.ActionLogged(undefined, undefined, caseId), fromBlock);
  const flagEv = await audit.queryFilter(audit.filters.ActionLogged(undefined, undefined, BigInt(txHash)), fromBlock);
  log(`\n  Історія справи #${caseId} з ActionLogged:`);
  for (const e of [...flagEv, ...events]) {
    log(`    ${NAMES[e.args.action] ?? e.args.action}  актор ${e.args.actor}  блок ${e.blockNumber}`);
  }
  const final = await cases.getCase(caseId);
  log(`  Підсумковий стан справи: ${STATUS[Number(final.status)]}`);
  return { txId, caseId, genuine, forged, hashes, status: STATUS[Number(final.status)], events: flagEv.length + events.length };
}

if (require.main === module) {
  runScenario().catch((e) => { console.error(e); process.exitCode = 1; });
}
