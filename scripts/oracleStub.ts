/**
 * Заглушка оракула: від імені ORACLE надсилає в контракти тестові «рішення моделі».
 * Справжній сервіс (oracle/) у ЛР 3 замінює цей скрипт, не змінюючи контрактів.
 *   npx hardhat run scripts/oracleStub.ts --network localhost
 * Змінні: STUB_COUNT (кількість вузлів, 3), STUB_STEP (крок, 43).
 */
import { ethers, network } from "hardhat";
import { attach, readDeployment, sha256Hex, txIdToBytes32 } from "./lib/common";
import { readModelRegistry } from "./seed";

export async function sendStubResults(count = 3, step = 43) {
  const dep = readDeployment();
  if (!dep) throw new Error("Немає розгортання: запустіть scripts/deploy.ts");
  const { audit, registry, cases } = await attach(dep);
  const signers = await ethers.getSigners();
  const oracle = network.name === "sepolia" ? new ethers.Wallet(process.env.ORACLE_PRIVATE_KEY!, ethers.provider) : signers[1];

  const models = readModelRegistry();
  const modelHash = models.length ? (models[0].sha256.startsWith("0x") ? models[0].sha256 : "0x" + models[0].sha256)
    : ethers.sha256(ethers.toUtf8Bytes("demo-model-v1"));
  if (!(await audit.isActiveModel(modelHash))) throw new Error("Версія моделі не зареєстрована: запустіть scripts/seed.ts");

  const out: { txId: string; caseId: bigint; flagTx: string; caseTx: string }[] = [];
  for (let i = 0; i < count; i++) {
    const txId = String(900000 + step * 100 + i);
    const txHash = txIdToBytes32(txId);
    if (await registry.isFlagged(txHash)) { console.log(`Вузол ${txId} уже позначений`); continue; }
    const score = 9000 - i * 250; // базисні пункти
    const inputHash = sha256Hex(`stub-features:${step}:${txId}`);
    const f = await (await registry.connect(oracle).flagEntity(txHash, score, modelHash, step, inputHash)).wait();
    const c = await (await cases.connect(oracle).openCase(txHash)).wait();
    const caseId = await cases.caseOfTx(txHash);
    console.log(`вузол ${txId}: оцінка ${score / 100}%  справа #${caseId}  flag tx ${f!.hash}  open tx ${c!.hash}`);
    out.push({ txId, caseId, flagTx: f!.hash, caseTx: c!.hash });
  }
  return out;
}

if (require.main === module) {
  sendStubResults(Number(process.env.STUB_COUNT ?? 3), Number(process.env.STUB_STEP ?? 43))
    .catch((e) => { console.error(e); process.exitCode = 1; });
}
