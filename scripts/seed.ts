/**
 * Наповнення системи демонстраційними даними: реєструє версію моделі
 * (з ml/models/registry.json, якщо вона є; інакше демонстраційну),
 * а також видає ролі на локальній мережі.
 *   npx hardhat run scripts/seed.ts --network localhost
 */
import * as fs from "fs";
import * as path from "path";
import { ethers, network } from "hardhat";
import { ROOT, attach, readDeployment } from "./lib/common";

export interface RegistryEntry {
  name: string; sha256: string; f1_bp: number; uri?: string; file?: string; threshold?: number;
}

export function readModelRegistry(): RegistryEntry[] {
  const p = path.join(ROOT, "ml", "models", "registry.json");
  if (!fs.existsSync(p)) return [];
  const raw = JSON.parse(fs.readFileSync(p, "utf8"));
  const list = Array.isArray(raw) ? raw : raw.models ?? Object.values(raw);
  return list.map((m: any) => ({
    name: m.name, sha256: m.sha256, f1_bp: Number(m.f1_bp ?? Math.round(Number(m.f1_test ?? 0) * 10000)),
    uri: m.uri, file: m.file, threshold: m.threshold,
  }));
}

async function main() {
  const dep = readDeployment();
  if (!dep) throw new Error(`Немає deployments/${network.name}.json: спершу запустіть scripts/deploy.ts`);
  const { audit } = await attach(dep);

  let models = readModelRegistry();
  if (models.length === 0) {
    models = [{ name: "demo-stub", sha256: ethers.sha256(ethers.toUtf8Bytes("demo-model-v1")), f1_bp: 7500 }];
    console.log("ml/models/registry.json не знайдено: реєструємо демонстраційну версію");
  }
  for (const m of models) {
    const hash = m.sha256.startsWith("0x") ? m.sha256 : "0x" + m.sha256;
    if (await audit.isKnownModel(hash)) { console.log(`Модель ${m.name} уже зареєстрована`); continue; }
    const uri = m.uri ?? `file://ml/models/${m.file ?? m.name}`;
    const r = await (await audit.registerModel(hash, uri, m.f1_bp)).wait();
    console.log(`Модель ${m.name}: ${hash}  F1=${m.f1_bp / 100}%  газ ${r!.gasUsed}  tx ${r!.hash}`);
  }
  console.log("Готово. Усього версій моделі:", (await audit.modelCount()).toString());
}

if (require.main === module) main().catch((e) => { console.error(e); process.exitCode = 1; });
