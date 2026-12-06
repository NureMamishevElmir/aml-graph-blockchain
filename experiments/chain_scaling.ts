/**
 * Експеримент: як газ залежить від кількості записів у контракті та від розміру вхідних даних.
 * Гіпотеза: газ функцій не залежить від кількості записів (усе в mapping, без циклів),
 * а addEvidence залежить лише від довжини CID (calldata і подія), бо CID не зберігається у сховищі.
 *   npx hardhat run experiments/chain_scaling.ts   ->  experiments/results/chain_scaling.json
 * Повторення: кожне вимірювання робиться REPEATS разів на різних записах; наводимо середнє і розкид.
 */
import * as fs from "fs";
import * as path from "path";
import { ethers } from "hardhat";

const REPEATS = 5;
const h = (s: string) => ethers.keccak256(ethers.toUtf8Bytes(s));
const stats = (a: number[]) => {
  const m = a.reduce((s, x) => s + x, 0) / a.length;
  const sd = Math.sqrt(a.reduce((s, x) => s + (x - m) ** 2, 0) / Math.max(1, a.length - 1));
  return { mean: m, sd, min: Math.min(...a), max: Math.max(...a), n: a.length };
};

async function main() {
  const [admin, oracle, supervisor, analyst] = await ethers.getSigners();
  const audit = await (await ethers.getContractFactory("AuditLog")).deploy(admin.address);
  const registry = await (await ethers.getContractFactory("EntityRegistry")).deploy(admin.address, await audit.getAddress());
  const cases = await (await ethers.getContractFactory("CaseManager")).deploy(admin.address, await registry.getAddress(), await audit.getAddress(), 14 * 86400);
  await registry.setCaseManager(await cases.getAddress());
  for (const c of [registry, cases]) await audit.grantRole(await audit.WRITER_ROLE(), await c.getAddress());
  await registry.grantRole(await registry.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.SUPERVISOR_ROLE(), supervisor.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst.address);
  const model = h("model");
  await audit.registerModel(model, "ipfs://m", 7900);
  const input = h("in");

  const gasOf = async (p: Promise<any>) => Number((await (await p).wait()).gasUsed);

  // 1. газ відкриття справи (flag + open) залежно від кількості наявних записів
  const checkpoints = [0, 100, 500, 1000, 2000, 4000];
  const flagGas: Record<number, number[]> = {}, openGas: Record<number, number[]> = {};
  let n = 0;
  const target = (k: number) => k + REPEATS;
  for (const cp of checkpoints) {
    while (n < cp) {
      await registry.connect(oracle).flagEntity(h("t" + n), 9000, model, 43, input);
      await cases.connect(oracle).openCase(h("t" + n));
      n++;
    }
    flagGas[cp] = []; openGas[cp] = [];
    for (let r = 0; r < REPEATS; r++) {
      flagGas[cp].push(await gasOf(registry.connect(oracle).flagEntity(h("t" + n), 9000, model, 43, input)));
      openGas[cp].push(await gasOf(cases.connect(oracle).openCase(h("t" + n))));
      n++;
    }
    console.log(`записів ${cp}: flag ${stats(flagGas[cp]).mean.toFixed(0)}  open ${stats(openGas[cp]).mean.toFixed(0)}`);
  }
  void target;

  // 2. addEvidence: залежність від номера доказу у справі (0..49) та від довжини CID
  const evBySize: Record<number, number[]> = {};
  const evByIndex: Record<number, number[]> = {};
  const caseId = 1;
  await cases.connect(supervisor).assign(caseId, analyst.address);
  for (let i = 0; i < 50; i++) {
    const g = await gasOf(registry.connect(analyst).addEvidence(caseId, "bafy" + "x".repeat(55), h("f" + i)));
    (evByIndex[i] = []).push(g);
  }
  const sizes = [8, 32, 59, 96, 128];
  for (const [j, s] of sizes.entries()) {
    const cid = "c".repeat(s);
    evBySize[s] = [];
    for (let r = 0; r < REPEATS; r++) {
      const id = 2 + j * REPEATS + r;
      await cases.connect(supervisor).assign(id, analyst.address);
      evBySize[s].push(await gasOf(registry.connect(analyst).addEvidence(id, cid, h(`s${s}-${r}`))));
    }
    console.log(`довжина CID ${s}: ${stats(evBySize[s]).mean.toFixed(0)}`);
  }

  const summarize = (o: Record<number, number[]>) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, stats(v)]));
  const out = {
    repeats: REPEATS,
    flagByRecords: summarize(flagGas),
    openByRecords: summarize(openGas),
    evidenceByIndex: summarize(evByIndex),
    evidenceByCidLength: summarize(evBySize),
  };
  const p = path.resolve(__dirname, "results", "chain_scaling.json");
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(out, null, 2));
  console.log("Збережено", p);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
