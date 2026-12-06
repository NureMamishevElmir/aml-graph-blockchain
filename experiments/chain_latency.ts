/**
 * Експеримент: затримка підтвердження операцій (від відправлення до отримання квитанції).
 * Запуск:
 *   локально (блок кожні 2 с, як у тестовій мережі):  MINING_INTERVAL_MS=2000 npx hardhat node   (окремий термінал)
 *                                                    REPEATS=10 npx hardhat run experiments/chain_latency.ts --network localhost
 *   Sepolia (потрібні ключі ролей у .env):            REPEATS=10 npx hardhat run experiments/chain_latency.ts --network sepolia
 * Результат: experiments/results/latency_<мережа>.csv  (мережа, операція, повторення, мс, газ)
 * Кожна операція повторюється REPEATS разів (щонайменше 5), одна транзакція за раз.
 */
import * as fs from "fs";
import * as path from "path";
import { ethers, network } from "hardhat";
import { attach, deployAll, readDeployment, writeDeployment } from "../scripts/lib/common";

const REPEATS = Number(process.env.REPEATS ?? 10);
const h = (s: string) => ethers.keccak256(ethers.toUtf8Bytes(s));

async function main() {
  const signers = await ethers.getSigners();
  const prov = ethers.provider;
  const W = (k: string | undefined, fb: any) => (k ? new ethers.Wallet(k, prov) : fb);
  const oracle = W(process.env.ORACLE_PRIVATE_KEY, signers[1]);
  const supervisor = W(process.env.SUPERVISOR_PRIVATE_KEY, signers[2]);
  const analyst = W(process.env.ANALYST_PRIVATE_KEY, signers[3]);

  let dep = network.name === "hardhat" || process.env.FRESH ? undefined : readDeployment();
  if (!dep) {
    const r = await deployAll();
    dep = r.dep;
    if (network.name !== "sepolia") {
      await (await r.registry.grantRole(await r.registry.ORACLE_ROLE(), oracle.address)).wait();
      await (await r.cases.grantRole(await r.cases.ORACLE_ROLE(), oracle.address)).wait();
      await (await r.cases.grantRole(await r.cases.SUPERVISOR_ROLE(), supervisor.address)).wait();
      await (await r.cases.grantRole(await r.cases.ANALYST_ROLE(), analyst.address)).wait();
    }
    if (network.name !== "hardhat" && !process.env.FRESH) writeDeployment(dep);
  }
  const { audit, registry, cases } = await attach(dep);
  const model = h("latency-model-" + Date.now());
  await (await audit.registerModel(model, "ipfs://latency", 7500)).wait();

  const rows: string[] = ["network,operation,repeat,ms,gas"];
  const timed = async (op: string, r: number, send: () => Promise<any>) => {
    const t0 = performance.now();
    const rc = await (await send()).wait();
    const ms = performance.now() - t0;
    rows.push(`${network.name},${op},${r},${ms.toFixed(1)},${rc.gasUsed}`);
    console.log(`${op.padEnd(14)} #${r}  ${ms.toFixed(0)} мс  газ ${rc.gasUsed}`);
  };

  const run = Date.now();
  for (let r = 1; r <= REPEATS; r++) {
    const tx = h(`lat-${run}-${r}`);
    await timed("flagEntity", r, () => registry.connect(oracle).flagEntity(tx, 9000, model, 43, h("in")));
    await timed("openCase", r, () => cases.connect(oracle).openCase(tx));
    const id = await cases.caseOfTx(tx);
    await timed("assign", r, () => cases.connect(supervisor).assign(id, analyst.address));
    await timed("addEvidence", r, () => registry.connect(analyst).addEvidence(id, "bafy-latency", h(`f-${run}-${r}`)));
    await timed("escalate", r, () => cases.connect(analyst).escalate(id, h("c")));
    await timed("close", r, () => cases.connect(supervisor).close(id, true));
  }
  const p = path.resolve(__dirname, "results", `latency_${process.env.LABEL ?? network.name}.csv`);
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, rows.join("\n") + "\n");
  console.log("Збережено", p);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
