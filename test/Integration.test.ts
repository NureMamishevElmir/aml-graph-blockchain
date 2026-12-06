import { expect } from "chai";
import { ethers } from "hardhat";
import { deploy, h, tx, MODEL, INPUT, Status } from "./helpers/fixture";

describe("Інтеграція: повний сценарій захисту", () => {
  it("модель позначає вузол → справа → докази → висновок → закриття; історія читається з подій", async () => {
    const f = await deploy();
    const file = ethers.sha256(ethers.toUtf8Bytes("evidence.pdf"));

    await f.registry.connect(f.oracle).flagEntity(tx(1), 9300, MODEL, 43, INPUT);
    await f.cases.connect(f.oracle).openCase(tx(1));
    await f.cases.connect(f.supervisor).assign(1, f.analyst.address);
    await f.registry.connect(f.analyst).addEvidence(1, "bafyEvidence", file);
    await f.cases.connect(f.analyst).escalate(1, h("висновок"));
    await f.cases.connect(f.supervisor).returnForRework(1);
    await f.cases.connect(f.analyst).escalate(1, h("висновок v2"));
    await f.cases.connect(f.supervisor).close(1, true);

    expect((await f.cases.getCase(1)).status).to.equal(Status.Confirmed);

    // FR-09: історію відновлюємо лише з ActionLogged, без нашого бекенду
    const logs = await f.audit.queryFilter(f.audit.filters.ActionLogged());
    const names = ["ENTITY_FLAGGED", "CASE_OPENED", "CASE_ASSIGNED", "EVIDENCE_ADDED", "CASE_ESCALATED",
      "CASE_RETURNED", "CASE_ESCALATED", "CASE_CONFIRMED"].map(h);
    expect(logs.map((l) => l.args.action)).to.deep.equal(names);
    expect(await f.audit.logCount()).to.equal(8);
    // кожна дія підписана конкретним акаунтом
    expect(logs[3].args.actor).to.equal(f.analyst.address);
    expect(logs[7].args.actor).to.equal(f.supervisor.address);
  });

  it("рішення моделі прив'язане до версії та вхідних даних і лишається доказовим після деактивації моделі", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9300, MODEL, 43, INPUT);
    await f.audit.deactivateModel(MODEL);
    const fl = await f.registry.getFlag(tx(1));
    expect(fl.modelHash).to.equal(MODEL);
    expect(fl.inputHash).to.equal(INPUT);
    expect((await f.audit.getModel(MODEL)).f1Bp).to.equal(7900);
    await expect(f.registry.connect(f.oracle).flagEntity(tx(2), 9000, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "ModelNotActive");
  });

  it("дві справи йдуть паралельно й не впливають одна на одну", async () => {
    const f = await deploy();
    for (const n of [1, 2]) {
      await f.registry.connect(f.oracle).flagEntity(tx(n), 9000, MODEL, 43, INPUT);
      await f.cases.connect(f.oracle).openCase(tx(n));
    }
    await f.cases.connect(f.supervisor).assign(1, f.analyst.address);
    await f.cases.connect(f.supervisor).assign(2, f.analyst2.address);
    await f.registry.connect(f.analyst).addEvidence(1, "bafy1", h("1"));
    await expect(f.registry.connect(f.analyst).addEvidence(2, "bafy2", h("2")))
      .to.be.revertedWithCustomError(f.registry, "NotAssignee");
    expect(await f.registry.evidenceCount(1)).to.equal(1);
    expect(await f.registry.evidenceCount(2)).to.equal(0);
  });

  it("AuditLog приймає записи лише від двох контрактів системи", async () => {
    const f = await deploy();
    const W = await f.audit.WRITER_ROLE();
    expect(await f.audit.hasRole(W, await f.registry.getAddress())).to.equal(true);
    expect(await f.audit.hasRole(W, await f.cases.getAddress())).to.equal(true);
    expect(await f.audit.hasRole(W, f.oracle.address)).to.equal(false);
    expect(await f.audit.hasRole(W, f.admin.address)).to.equal(false);
  });

  it("у ланцюзі немає файлів і персональних даних: позначка містить лише числа та хеші (NFR-07)", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
    const fl = await f.registry.getFlag(tx(1));
    expect(fl.modelHash).to.match(/^0x[0-9a-f]{64}$/);
    expect(fl.inputHash).to.match(/^0x[0-9a-f]{64}$/);
  });
});
