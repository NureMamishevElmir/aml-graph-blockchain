import { expect } from "chai";
import { ethers } from "hardhat";
import { deploy, h, MODEL } from "./helpers/fixture";

describe("AuditLog", () => {
  it("реєструє версію моделі і зберігає хеш, адресу ваг та F1", async () => {
    const { audit } = await deploy();
    const m = await audit.getModel(MODEL);
    expect(m.exists).to.equal(true);
    expect(m.active).to.equal(true);
    expect(m.f1Bp).to.equal(7900);
    expect(m.uri).to.equal("ipfs://model-lgbm-v1");
    expect(await audit.modelCount()).to.equal(1);
  });

  it("подія ModelRegistered містить хеш, uri та F1", async () => {
    const { audit } = await deploy();
    const mh = h("model-sage-v1");
    await expect(audit.registerModel(mh, "ipfs://sage", 6500))
      .to.emit(audit, "ModelRegistered").withArgs(mh, "ipfs://sage", 6500);
  });

  it("відхиляє повторну реєстрацію тієї ж версії (ModelExists)", async () => {
    const { audit } = await deploy();
    await expect(audit.registerModel(MODEL, "x", 100))
      .to.be.revertedWithCustomError(audit, "ModelExists").withArgs(MODEL);
  });

  it("відхиляє нульовий хеш і F1 > 10000 (InvalidModel)", async () => {
    const { audit } = await deploy();
    await expect(audit.registerModel(ethers.ZeroHash, "x", 1)).to.be.revertedWithCustomError(audit, "InvalidModel");
    await expect(audit.registerModel(h("m2"), "x", 10001)).to.be.revertedWithCustomError(audit, "InvalidModel");
  });

  it("registerModel і deactivateModel доступні лише адміністратору", async () => {
    const { audit, outsider } = await deploy();
    await expect(audit.connect(outsider).registerModel(h("m3"), "x", 1))
      .to.be.revertedWithCustomError(audit, "AccessControlUnauthorizedAccount");
    await expect(audit.connect(outsider).deactivateModel(MODEL))
      .to.be.revertedWithCustomError(audit, "AccessControlUnauthorizedAccount");
  });

  it("deactivateModel вимикає версію, але запис лишається для аудиту", async () => {
    const { audit } = await deploy();
    await expect(audit.deactivateModel(MODEL)).to.emit(audit, "ModelDeactivated").withArgs(MODEL);
    expect(await audit.isActiveModel(MODEL)).to.equal(false);
    expect(await audit.isKnownModel(MODEL)).to.equal(true);
    expect((await audit.getModel(MODEL)).f1Bp).to.equal(7900);
  });

  it("deactivateModel і getModel для невідомої версії дають UnknownModel", async () => {
    const { audit } = await deploy();
    await expect(audit.deactivateModel(h("nope"))).to.be.revertedWithCustomError(audit, "UnknownModel");
    await expect(audit.getModel(h("nope"))).to.be.revertedWithCustomError(audit, "UnknownModel");
  });

  it("log() приймає запис лише від ролі WRITER (стороння адреса відхиляється)", async () => {
    const { audit, outsider } = await deploy();
    await expect(audit.connect(outsider).log(outsider.address, h("X"), 1, h("d")))
      .to.be.revertedWithCustomError(audit, "AccessControlUnauthorizedAccount");
  });

  it("log() від WRITER емітує ActionLogged і збільшує лічильник", async () => {
    const { audit, admin, outsider } = await deploy();
    await audit.grantRole(await audit.WRITER_ROLE(), outsider.address);
    await expect(audit.connect(outsider).log(admin.address, h("X"), 7, h("d")))
      .to.emit(audit, "ActionLogged");
    expect(await audit.logCount()).to.equal(1);
  });
});
