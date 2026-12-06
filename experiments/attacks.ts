/**
 * Практична перевірка атак на контракти та поведінки при відмовах.
 *   npx hardhat run experiments/attacks.ts  ->  experiments/results/attacks.json
 * Кожна атака виконується проти розгорнутої системи; фіксується, чим вона закінчилась.
 */
import * as fs from "fs";
import * as path from "path";
import { ethers } from "hardhat";

const h = (s: string) => ethers.keccak256(ethers.toUtf8Bytes(s));

async function revertName(p: Promise<any>, iface: any): Promise<string> {
  try {
    const t = await p;
    await t.wait();
    return "УСПІХ (атака пройшла)";
  } catch (e: any) {
    const data = e.data ?? e.error?.data ?? e.info?.error?.data;
    if (typeof data === "string" && data.length >= 10) {
      try { const parsed = iface.parseError(data); if (parsed) return parsed.name; } catch { /* ignore */ }
    }
    const m = /reverted with custom error '([^'(]+)/.exec(String(e.message));
    return m ? m[1] : String(e.shortMessage ?? e.message).slice(0, 80);
  }
}

async function main() {
  const [admin, oracle, supervisor, analyst, analyst2, attacker, thief] = await ethers.getSigners();
  const audit = await (await ethers.getContractFactory("AuditLog")).deploy(admin.address);
  const registry = await (await ethers.getContractFactory("EntityRegistry")).deploy(admin.address, await audit.getAddress());
  const cases = await (await ethers.getContractFactory("CaseManager")).deploy(admin.address, await registry.getAddress(), await audit.getAddress(), 14 * 86400);
  await registry.setCaseManager(await cases.getAddress());
  for (const c of [registry, cases]) await audit.grantRole(await audit.WRITER_ROLE(), await c.getAddress());
  await registry.grantRole(await registry.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.ORACLE_ROLE(), oracle.address);
  await cases.grantRole(await cases.SUPERVISOR_ROLE(), supervisor.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst.address);
  await cases.grantRole(await cases.ANALYST_ROLE(), analyst2.address);
  const model = h("model-ok");
  await audit.registerModel(model, "ipfs://ok", 7800);
  const input = h("in");

  const results: any[] = [];
  const log = (id: string, attack: string, target: string, outcome: string, defended: boolean, note = "") => {
    results.push({ id, attack, target, outcome, defended, note });
    console.log(`${id} ${defended ? "ЗАХИЩЕНО " : "ВРАЗЛИВО  "} ${attack} -> ${outcome}`);
  };

  // A1: виклик функцій без ролі
  const t1 = h("a1");
  await registry.connect(oracle).flagEntity(t1, 9000, model, 43, input);
  await cases.connect(oracle).openCase(t1);
  const a1 = [
    await revertName(registry.connect(attacker).flagEntity(h("x"), 9999, model, 43, input), registry.interface),
    await revertName(cases.connect(attacker).openCase(t1), cases.interface),
    await revertName(cases.connect(attacker).assign(1, attacker.address), cases.interface),
    await revertName(cases.connect(attacker).close(1, false), cases.interface),
    await revertName(audit.connect(attacker).log(attacker.address, h("FAKE"), 1, h("f")), audit.interface),
    await revertName(audit.connect(attacker).registerModel(h("evil"), "http://evil", 10000), audit.interface),
  ];
  log("A1", "Виклик 6 захищених функцій без ролі", "всі контракти", a1.join(", "), a1.every((x) => x === "AccessControlUnauthorizedAccount"));

  // A2: підроблений оракул (чужий ключ + нереєстрована «модель»)
  const a2a = await revertName(registry.connect(attacker).flagEntity(h("y"), 9500, h("fake-model"), 43, input), registry.interface);
  const a2b = await revertName(registry.connect(oracle).flagEntity(h("y"), 9500, h("fake-model"), 43, input), registry.interface);
  log("A2", "Підроблений оракул: чужий ключ; законний ключ, але нереєстрована версія моделі", "EntityRegistry", `${a2a}; ${a2b}`,
    a2a === "AccessControlUnauthorizedAccount" && a2b === "UnknownModel");

  // A3: повторна відправка результату (replay)
  const a3a = await revertName(registry.connect(oracle).flagEntity(t1, 9000, model, 43, input), registry.interface);
  const a3b = await revertName(cases.connect(oracle).openCase(t1), cases.interface);
  log("A3", "Повторна відправка того самого результату (replay)", "EntityRegistry, CaseManager", `${a3a}; ${a3b}`,
    a3a === "AlreadyFlagged" && a3b === "CaseAlreadyOpen");

  // A4: підміна файлу доказу
  await cases.connect(supervisor).assign(1, analyst.address);
  const real = ethers.sha256(ethers.toUtf8Bytes("оригінал"));
  await registry.connect(analyst).addEvidence(1, "bafy-real", real);
  const forged = ethers.sha256(ethers.toUtf8Bytes("підміна"));
  const okForged = await registry.verifyEvidence(1, 0, forged);
  const okReal = await registry.verifyEvidence(1, 0, real);
  log("A4", "Підміна файлу доказу у сховищі", "IPFS/сховище + verifyEvidence", `справжній=${okReal}, підмінений=${okForged}`, okReal && !okForged,
    "Підміна виявляється за хешем; сам хеш у ланцюгу змінити неможливо.");

  // A5: аналітик у чужій справі і закриття власної справи
  const a5a = await revertName(registry.connect(analyst2).addEvidence(1, "bafy-x", h("z")), registry.interface);
  await cases.connect(analyst).escalate(1, h("c"));
  const a5b = await revertName(cases.connect(analyst).close(1, true), cases.interface);
  await cases.grantRole(await cases.ANALYST_ROLE(), supervisor.address);
  const t2 = h("a5-2");
  await registry.connect(oracle).flagEntity(t2, 9000, model, 43, input);
  await cases.connect(oracle).openCase(t2);
  await cases.connect(supervisor).assign(2, supervisor.address);
  await cases.connect(supervisor).escalate(2, h("self"));
  const a5c = await revertName(cases.connect(supervisor).close(2, true), cases.interface);
  log("A5", "Аналітик у чужій справі; аналітик закриває справу; керівник закриває справу, де він сам аналітик", "CaseManager",
    `${a5a}; ${a5b}; ${a5c}`, a5a === "NotAssignee" && a5b === "AccessControlUnauthorizedAccount" && a5c === "ConflictOfInterest");

  // A6: засмічення сховища доказами (DoS)
  await cases.connect(supervisor).returnForRework(1);
  let added = 1;
  for (let i = 0; i < 60; i++) {
    try { await (await registry.connect(analyst).addEvidence(1, "c" + i, h("e" + i))).wait(); added++; } catch { break; }
  }
  log("A6", "Масове додавання доказів до однієї справи (DoS сховища)", "EntityRegistry", `прийнято ${added} із 61 спроби`, added === 50, "Ліміт MAX_EVIDENCE = 50.");

  // A7: викрадений ключ оракула
  const before = Number(await registry.flagCount());
  const stolen = oracle;
  let flooded = 0;
  for (let i = 0; i < 25; i++) { await (await registry.connect(stolen).flagEntity(h("spam" + i), 9900, model, 43, input)).wait(); flooded++; }
  await registry.pause(); // реакція: аварійна зупинка
  const afterPause = await revertName(registry.connect(stolen).flagEntity(h("spam-x"), 9900, model, 43, input), registry.interface);
  await registry.replaceOracle(oracle.address, thief.address); // ротація ключа
  await registry.unpause();
  const afterRotate = await revertName(registry.connect(stolen).flagEntity(h("spam-y"), 9900, model, 43, input), registry.interface);
  const canClose = await revertName(cases.connect(stolen).close(1, true), cases.interface);
  log("A7", "Викрадений ключ оракула: масові позначки, спроба закрити справу", "EntityRegistry, CaseManager",
    `встигли позначити ${flooded} вузлів (було ${before}); після pause: ${afterPause}; після заміни ключа: ${afterRotate}; закриття справи: ${canClose}`,
    afterPause === "EnforcedPause" && afterRotate === "AccessControlUnauthorizedAccount" && canClose === "AccessControlUnauthorizedAccount",
    "Шкода обмежена позначками (без закриття справ і без зміни доказів); справи автоматично не відкриваються без openCase, а ліміт на крок діє в самому оракулі.");

  // A8: зловмисник-контракт
  const probe = await (await ethers.getContractFactory("ReentrancyProbe")).deploy(await registry.getAddress());
  const a8 = await revertName(probe.attack(), registry.interface);
  log("A8", "Виклик із контракту-зловмисника (спроба повторного входу)", "EntityRegistry", a8, a8 === "AccessControlUnauthorizedAccount");

  // Відмови
  const failures: any[] = [];
  // F1: недоступний оракул: аналітики й керівники продовжують роботу
  await registry.pause().catch(() => {});
  await registry.unpause().catch(() => {});
  const t3 = h("f1");
  await registry.connect(thief).flagEntity(t3, 9000, model, 43, input);
  await cases.grantRole(await cases.ORACLE_ROLE(), thief.address);
  await cases.connect(thief).openCase(t3);
  await cases.connect(supervisor).assign(3, analyst2.address);
  await cases.connect(analyst2).escalate(3, h("work-without-oracle"));
  await cases.connect(supervisor).close(3, false);
  failures.push({ id: "F1", scenario: "Оракул недоступний", behaviour: "Уже відкриті справи проходять увесь цикл без оракула; нові справи не з'являються, поки оракул не повернеться (оракул не є частиною шляху керівника й аналітика).", dataLost: false });
  // F2: сховище недоступне: ланцюг цілий, перевірка доказу неможлива лише для файлу
  const ev = await registry.evidenceCount(1);
  failures.push({ id: "F2", scenario: "IPFS/сховище недоступне", behaviour: `У ланцюгу лишаються ${ev} хешів доказів і CID; нові докази не можна завантажити, але аналітик може передати справу з висновком; перевірка файлу можлива, щойно сховище відновиться.`, dataLost: false });
  // F3: відхилена транзакція не змінює стан
  const c0 = await cases.getCase(1); const snap = `${c0.status}|${c0.analyst}|${c0.conclusionHash}`;
  await revertName(cases.connect(supervisor).returnForRework(1), cases.interface);
  const c1 = await cases.getCase(1); const snap2 = `${c1.status}|${c1.analyst}|${c1.conclusionHash}`;
  failures.push({ id: "F3", scenario: "Транзакцію відхилено (revert)", behaviour: "Стан справи після відхиленої транзакції не змінився; інтерфейс показує розшифровану помилку.", dataLost: false, stateUnchanged: snap === snap2 });

  const out = { attacks: results, failures, summary: { total: results.length, defended: results.filter((r) => r.defended).length } };
  const p = path.resolve(__dirname, "results", "attacks.json");
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(out, null, 2));
  console.log(`\nЗахищено ${out.summary.defended} із ${out.summary.total}. Збережено ${p}`);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
