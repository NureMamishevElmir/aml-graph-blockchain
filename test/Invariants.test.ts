import { expect } from "chai";
import { deploy, tx, h, MODEL, INPUT, Status, time, SLA } from "./helpers/fixture";

/**
 * Властивості системи, що мають виконуватись за будь-якої послідовності викликів.
 * Hardhat не має вбудованого фазингу, тому послідовності генеруються псевдовипадково
 * з фіксованим зерном (відтворювано) і перевіряються після кожного кроку.
 */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 2 ** 32);
}

describe("Інваріанти (випадкові послідовності викликів)", function () {
  this.timeout(300000);
  const allowed: Record<number, number[]> = {
    [Status.Opened]: [Status.InProgress],
    [Status.InProgress]: [Status.Escalated],
    [Status.Escalated]: [Status.InProgress, Status.Confirmed, Status.Dismissed],
    [Status.Confirmed]: [],
    [Status.Dismissed]: [],
  };

  it("I1: усі переходи лише з дозволеного переліку; I2: кінцеві стани незмінні; I3: logCount не спадає", async () => {
    const f = await deploy();
    const rand = rng(42);
    const N = 6;
    const prev: number[] = [];
    for (let n = 1; n <= N; n++) {
      await f.registry.connect(f.oracle).flagEntity(tx(n), 9000, MODEL, 43, INPUT);
      await f.cases.connect(f.oracle).openCase(tx(n));
      prev[n] = Status.Opened;
    }
    let logs = Number(await f.audit.logCount());
    let ok = 0, rejected = 0;

    for (let step = 0; step < 220; step++) {
      const id = 1 + Math.floor(rand() * N);
      const action = Math.floor(rand() * 6);
      const who = [f.supervisor, f.analyst, f.analyst2, f.outsider][Math.floor(rand() * 4)];
      let promise: Promise<any>;
      switch (action) {
        case 0: promise = f.cases.connect(who).assign(id, [f.analyst, f.analyst2][Math.floor(rand() * 2)].address); break;
        case 1: promise = f.cases.connect(who).escalate(id, h("c" + step)); break;
        case 2: promise = f.cases.connect(who).returnForRework(id); break;
        case 3: promise = f.cases.connect(who).close(id, rand() > 0.5); break;
        case 4: promise = f.registry.connect(who).addEvidence(id, "cid" + step, h("e" + step)); break;
        default: promise = f.cases.connect(who).reassign(id, f.analyst2.address);
      }
      try { await (await promise).wait(); ok++; } catch { rejected++; }

      const cur = Number((await f.cases.getCase(id)).status);
      if (cur !== prev[id]) {
        expect(allowed[prev[id]], `недозволений перехід ${prev[id]}→${cur}`).to.include(cur); // I1
        prev[id] = cur;
      }
      const lc = Number(await f.audit.logCount());
      expect(lc).to.be.gte(logs); // I3
      logs = lc;
      if (step % 40 === 39) await time.increase(SLA / 2);
    }
    for (let n = 1; n <= N; n++) {
      const st = Number((await f.cases.getCase(n)).status);
      if (st === Status.Confirmed || st === Status.Dismissed) { // I2
        await expect(f.cases.connect(f.supervisor).returnForRework(n)).to.be.reverted;
      }
    }
    expect(ok).to.be.greaterThan(5);
    expect(rejected).to.be.greaterThan(50);
  });

  it("I4: доказів у справі не більше MAX_EVIDENCE; I5: кожен доказ має запис у журналі", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
    await f.cases.connect(f.oracle).openCase(tx(1));
    await f.cases.connect(f.supervisor).assign(1, f.analyst.address);
    const before = Number(await f.audit.logCount());
    let added = 0;
    for (let i = 0; i < 60; i++) {
      try { await f.registry.connect(f.analyst).addEvidence(1, "c" + i, h("x" + i)); added++; } catch { /* ліміт */ }
    }
    expect(added).to.equal(50);
    expect(Number(await f.registry.evidenceCount(1))).to.be.lte(Number(await f.registry.MAX_EVIDENCE()));
    expect(Number(await f.audit.logCount()) - before).to.equal(added);
  });

  it("I6: кількість позначок дорівнює кількості унікальних транзакцій, а справ не більше, ніж позначок", async () => {
    const f = await deploy();
    const rand = rng(7);
    const seen = new Set<number>();
    for (let i = 0; i < 40; i++) {
      const n = 1 + Math.floor(rand() * 15);
      try { await f.registry.connect(f.oracle).flagEntity(tx(n), 9000, MODEL, 43, INPUT); seen.add(n); } catch { /* дубль */ }
      try { await f.cases.connect(f.oracle).openCase(tx(1 + Math.floor(rand() * 15))); } catch { /* немає позначки / дубль */ }
    }
    expect(Number(await f.registry.flagCount())).to.equal(seen.size);
    expect(Number(await f.cases.caseCount())).to.be.lte(seen.size);
  });
});
