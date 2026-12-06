import { expect } from "chai";
import { ethers } from "hardhat";
import { deploy, h, MODEL, INPUT, tx, toInProgress, openCase, toEscalated } from "./helpers/fixture";

describe("EntityRegistry", () => {
  it("flagEntity зберігає оцінку, версію моделі і хеш вхідних даних", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9100, MODEL, 43, INPUT);
    const fl = await f.registry.getFlag(tx(1));
    expect(fl.exists).to.equal(true);
    expect(fl.scoreBp).to.equal(9100);
    expect(fl.step).to.equal(43);
    expect(fl.modelHash).to.equal(MODEL);
    expect(fl.inputHash).to.equal(INPUT);
    expect(await f.registry.isFlagged(tx(1))).to.equal(true);
    expect(await f.registry.flagModelOf(tx(1))).to.equal(MODEL);
    expect(await f.registry.flagCount()).to.equal(1);
  });

  it("flagEntity емітує EntityFlagged і пише в журнал аудиту", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9100, MODEL, 43, INPUT))
      .to.emit(f.registry, "EntityFlagged").withArgs(tx(1), 9100, MODEL, 43, INPUT)
      .and.to.emit(f.audit, "ActionLogged");
  });

  it("користувач без ролі ORACLE не може позначити транзакцію", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.outsider).flagEntity(tx(1), 9100, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
  });

  it("повторне позначення тієї ж транзакції відхиляється (AlreadyFlagged)", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9100, MODEL, 43, INPUT);
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9500, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "AlreadyFlagged").withArgs(tx(1));
  });

  it("оцінка понад 10000 відхиляється (ScoreOutOfRange); 10000 допустима", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 10001, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "ScoreOutOfRange").withArgs(10001);
    await f.registry.connect(f.oracle).flagEntity(tx(2), 10000, MODEL, 43, INPUT);
  });

  it("незареєстрована версія моделі відхиляється (UnknownModel)", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9000, h("fake"), 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "UnknownModel");
  });

  it("вимкнена версія моделі відхиляється (ModelNotActive)", async () => {
    const f = await deploy();
    await f.audit.deactivateModel(MODEL);
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "ModelNotActive");
  });

  it("нульові хеші відхиляються (EmptyValue)", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.oracle).flagEntity(ethers.ZeroHash, 9000, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "EmptyValue");
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, ethers.ZeroHash))
      .to.be.revertedWithCustomError(f.registry, "EmptyValue");
  });

  it("setCaseManager можна викликати лише раз і лише адміністратору", async () => {
    const f = await deploy();
    await expect(f.registry.setCaseManager(await f.cases.getAddress()))
      .to.be.revertedWithCustomError(f.registry, "CaseManagerAlreadySet");
    await expect(f.registry.connect(f.outsider).setCaseManager(await f.cases.getAddress()))
      .to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
  });

  it("addEvidence: призначений аналітик додає доказ; CID у події, хеш у сховищі", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    const hash = h("file-1");
    await expect(f.registry.connect(f.analyst).addEvidence(id, "bafy123", hash))
      .to.emit(f.registry, "EvidenceAdded").withArgs(id, "bafy123", hash, f.analyst.address);
    expect(await f.registry.evidenceCount(id)).to.equal(1);
    const e = await f.registry.evidenceAt(id, 0);
    expect(e.contentHash).to.equal(hash);
    expect(e.author).to.equal(f.analyst.address);
  });

  it("addEvidence: непризначений аналітик отримує відмову (NotAssignee)", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.registry.connect(f.analyst2).addEvidence(id, "bafy", h("x")))
      .to.be.revertedWithCustomError(f.registry, "NotAssignee");
  });

  it("addEvidence: у стані Opened (ще без аналітика) і в Escalated відхиляється", async () => {
    const f = await deploy();
    const opened = await openCase(f, 1);
    await expect(f.registry.connect(f.analyst).addEvidence(opened, "bafy", h("x")))
      .to.be.revertedWithCustomError(f.registry, "NotAssignee");
    const esc = await toEscalated(f, 2);
    await expect(f.registry.connect(f.analyst).addEvidence(esc, "bafy", h("x")))
      .to.be.revertedWithCustomError(f.registry, "CaseNotInProgress").withArgs(esc);
  });

  it("addEvidence: порожній CID або нульовий хеш відхиляються", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.registry.connect(f.analyst).addEvidence(id, "", h("x")))
      .to.be.revertedWithCustomError(f.registry, "EmptyValue");
    await expect(f.registry.connect(f.analyst).addEvidence(id, "bafy", ethers.ZeroHash))
      .to.be.revertedWithCustomError(f.registry, "EmptyValue");
  });

  it("addEvidence: ліміт 50 доказів на справу (захист від DoS)", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    for (let i = 0; i < 50; i++) await f.registry.connect(f.analyst).addEvidence(id, "cid" + i, h("f" + i));
    await expect(f.registry.connect(f.analyst).addEvidence(id, "cid-extra", h("extra")))
      .to.be.revertedWithCustomError(f.registry, "TooManyEvidence");
  });

  it("verifyEvidence: справжній файл проходить перевірку, підмінений ні (FR-10)", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    const original = ethers.sha256(ethers.toUtf8Bytes("звіт про переказ"));
    const forged = ethers.sha256(ethers.toUtf8Bytes("звіт про переказ (змінено)"));
    await f.registry.connect(f.analyst).addEvidence(id, "bafy", original);
    expect(await f.registry.verifyEvidence(id, 0, original)).to.equal(true);
    expect(await f.registry.verifyEvidence(id, 0, forged)).to.equal(false);
  });

  it("на паузі flagEntity і addEvidence відхиляються, після unpause працюють", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await f.registry.pause();
    await expect(f.registry.connect(f.oracle).flagEntity(tx(9), 9000, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "EnforcedPause");
    await expect(f.registry.connect(f.analyst).addEvidence(id, "bafy", h("x")))
      .to.be.revertedWithCustomError(f.registry, "EnforcedPause");
    await f.registry.unpause();
    await f.registry.connect(f.oracle).flagEntity(tx(9), 9000, MODEL, 43, INPUT);
  });

  it("replaceOracle: старий оракул втрачає роль, новий отримує; подія OracleReplaced", async () => {
    const f = await deploy();
    await expect(f.registry.replaceOracle(f.oracle.address, f.outsider.address))
      .to.emit(f.registry, "OracleReplaced").withArgs(f.oracle.address, f.outsider.address);
    await expect(f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT))
      .to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
    await f.registry.connect(f.outsider).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
  });

  it("replaceOracle: некоректні аргументи й чужий виклик відхиляються", async () => {
    const f = await deploy();
    await expect(f.registry.replaceOracle(f.outsider.address, f.analyst.address))
      .to.be.revertedWithCustomError(f.registry, "NotAnOracle");
    await expect(f.registry.replaceOracle(f.oracle.address, ethers.ZeroAddress))
      .to.be.revertedWithCustomError(f.registry, "InvalidOracle");
    await expect(f.registry.replaceOracle(f.oracle.address, f.oracle.address))
      .to.be.revertedWithCustomError(f.registry, "InvalidOracle");
    await expect(f.registry.connect(f.outsider).replaceOracle(f.oracle.address, f.analyst.address))
      .to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
  });

  it("pause() доступна лише адміністратору", async () => {
    const f = await deploy();
    await expect(f.registry.connect(f.oracle).pause())
      .to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
  });

  it("контракт-зловмисник без ролі не може викликати flagEntity", async () => {
    const f = await deploy();
    const probe = await (await ethers.getContractFactory("ReentrancyProbe")).deploy(await f.registry.getAddress());
    await expect(probe.attack()).to.be.revertedWithCustomError(f.registry, "AccessControlUnauthorizedAccount");
  });
});
