/**
 * Перевірка цілісності файлу доказу: SHA-256 файлу порівнюється з хешем, записаним у ланцюгу.
 *   FILE=docs/evidence/report.txt CASE_ID=1 INDEX=0 npx hardhat run scripts/verifyIntegrity.ts --network localhost
 */
import * as fs from "fs";
import { attach, readDeployment, sha256Hex } from "./lib/common";
import { ethers } from "hardhat";

export async function verifyFile(file: string, caseId: number, index: number) {
  const dep = readDeployment();
  if (!dep) throw new Error("Немає розгортання");
  const { registry } = await attach(dep);
  const local = sha256Hex(fs.readFileSync(file));
  const onchain = (await registry.evidenceAt(caseId, index)).contentHash;
  const ok = await registry.verifyEvidence(caseId, index, local);
  return { file, local, onchain, ok };
}

async function main() {
  const file = process.env.FILE;
  if (!file) throw new Error("Вкажіть FILE=шлях");
  const r = await verifyFile(file, Number(process.env.CASE_ID ?? 1), Number(process.env.INDEX ?? 0));
  console.log(`Файл          : ${r.file}`);
  console.log(`SHA-256 файлу : ${r.local}`);
  console.log(`Хеш у ланцюгу : ${r.onchain}`);
  console.log(r.ok ? "РЕЗУЛЬТАТ: цілісність підтверджено" : "РЕЗУЛЬТАТ: ФАЙЛ ПІДМІНЕНО (хеші не збігаються)");
  process.exitCode = r.ok ? 0 : 2;
}

if (require.main === module) main().catch((e) => { console.error(e); process.exitCode = 1; });
void ethers;
