import { expect } from "chai";
import { ethers } from "hardhat";
import { deploy, h, tx, MODEL, INPUT, Status, SLA, time, openCase, toInProgress, toEscalated } from "./helpers/fixture";

describe("CaseManager: скінченний автомат справи", () => {
  it("openCase: справа створюється у стані Opened, подія CaseOpened", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
    await expect(f.cases.connect(f.oracle).openCase(tx(1)))
      .to.emit(f.cases, "CaseOpened").withArgs(1, tx(1));
    const c = await f.cases.getCase(1);
    expect(c.status).to.equal(Status.Opened);
    expect(c.txHash).to.equal(tx(1));
    expect(await f.cases.caseOfTx(tx(1))).to.equal(1);
  });

  it("openCase: транзакція без позначки відхиляється (NotFlagged)", async () => {
    const f = await deploy();
    await expect(f.cases.connect(f.oracle).openCase(tx(5)))
      .to.be.revertedWithCustomError(f.cases, "NotFlagged").withArgs(tx(5));
  });

  it("openCase: на одну транзакцію лише одна справа (CaseAlreadyOpen)", async () => {
    const f = await deploy();
    await openCase(f, 1);
    await expect(f.cases.connect(f.oracle).openCase(tx(1)))
      .to.be.revertedWithCustomError(f.cases, "CaseAlreadyOpen").withArgs(tx(1), 1);
  });

  it("openCase: без ролі ORACLE відхиляється", async () => {
    const f = await deploy();
    await f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
    await expect(f.cases.connect(f.supervisor).openCase(tx(1)))
      .to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
  });

  it("assign: Opened→InProgress, у справі записано аналітика", async () => {
    const f = await deploy();
    const id = await openCase(f);
    await expect(f.cases.connect(f.supervisor).assign(id, f.analyst.address))
      .to.emit(f.cases, "CaseAssigned").withArgs(id, f.analyst.address);
    const c = await f.cases.getCase(id);
    expect(c.status).to.equal(Status.InProgress);
    expect(c.analyst).to.equal(f.analyst.address);
  });

  it("assign: адреса без ролі аналітика відхиляється (NotAnalyst)", async () => {
    const f = await deploy();
    const id = await openCase(f);
    await expect(f.cases.connect(f.supervisor).assign(id, f.outsider.address))
      .to.be.revertedWithCustomError(f.cases, "NotAnalyst");
  });

  it("assign: аналітик не може призначати (потрібна роль SUPERVISOR)", async () => {
    const f = await deploy();
    const id = await openCase(f);
    await expect(f.cases.connect(f.analyst).assign(id, f.analyst.address))
      .to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
  });

  it("assign: повторне призначення справи InProgress – недопустимий перехід", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.cases.connect(f.supervisor).assign(id, f.analyst2.address))
      .to.be.revertedWithCustomError(f.cases, "InvalidTransition").withArgs(Status.InProgress, Status.InProgress);
  });

  it("escalate: InProgress→Escalated, висновок збережено", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    const hash = h("conclusion");
    await expect(f.cases.connect(f.analyst).escalate(id, hash))
      .to.emit(f.cases, "CaseEscalated").withArgs(id, hash);
    const c = await f.cases.getCase(id);
    expect(c.status).to.equal(Status.Escalated);
    expect(c.conclusionHash).to.equal(hash);
  });

  it("escalate: чужий аналітик отримує NotAssignee", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.cases.connect(f.analyst2).escalate(id, h("c")))
      .to.be.revertedWithCustomError(f.cases, "NotAssignee");
  });

  it("escalate: справа без аналітика (Opened) або вже Escalated – відмова", async () => {
    const f = await deploy();
    const id = await openCase(f);
    await expect(f.cases.connect(f.analyst).escalate(id, h("c"))).to.be.revertedWithCustomError(f.cases, "NotAssignee");
    const esc = await toEscalated(f, 2);
    await expect(f.cases.connect(f.analyst).escalate(esc, h("c2")))
      .to.be.revertedWithCustomError(f.cases, "InvalidTransition").withArgs(Status.Escalated, Status.Escalated);
  });

  it("escalate: порожній висновок відхиляється", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.cases.connect(f.analyst).escalate(id, ethers.ZeroHash))
      .to.be.revertedWithCustomError(f.cases, "EmptyValue");
  });

  it("returnForRework: Escalated→InProgress; дія потрапляє в журнал", async () => {
    const f = await deploy();
    const id = await toEscalated(f);
    await expect(f.cases.connect(f.supervisor).returnForRework(id))
      .to.emit(f.cases, "CaseReturned").withArgs(id)
      .and.to.emit(f.audit, "ActionLogged");
    expect((await f.cases.getCase(id)).status).to.equal(Status.InProgress);
  });

  it("returnForRework: зі стану InProgress – недопустимий перехід", async () => {
    const f = await deploy();
    const id = await toInProgress(f);
    await expect(f.cases.connect(f.supervisor).returnForRework(id))
      .to.be.revertedWithCustomError(f.cases, "InvalidTransition");
  });

  it("close(true): Escalated→Confirmed", async () => {
    const f = await deploy();
    const id = await toEscalated(f);
    await expect(f.cases.connect(f.supervisor).close(id, true))
      .to.emit(f.cases, "CaseClosed").withArgs(id, true);
    expect((await f.cases.getCase(id)).status).to.equal(Status.Confirmed);
  });

  it("close(false): Escalated→Dismissed", async () => {
    const f = await deploy();
    const id = await toEscalated(f);
    await f.cases.connect(f.supervisor).close(id, false);
    expect((await f.cases.getCase(id)).status).to.equal(Status.Dismissed);
  });

  it("close: зі стану InProgress або Opened – недопустимий перехід", async () => {
    const f = await deploy();
    const a = await toInProgress(f, 1);
    const b = await openCase(f, 2);
    await expect(f.cases.connect(f.supervisor).close(a, true))
      .to.be.revertedWithCustomError(f.cases, "InvalidTransition").withArgs(Status.InProgress, Status.Confirmed);
    await expect(f.cases.connect(f.supervisor).close(b, false))
      .to.be.revertedWithCustomError(f.cases, "InvalidTransition").withArgs(Status.Opened, Status.Dismissed);
  });

  it("кінцеві стани незмінні: після Confirmed жодна функція не змінює справу (FR-07)", async () => {
    const f = await deploy();
    const id = await toEscalated(f);
    await f.cases.connect(f.supervisor).close(id, true);
    await expect(f.cases.connect(f.supervisor).close(id, false)).to.be.revertedWithCustomError(f.cases, "InvalidTransition");
    await expect(f.cases.connect(f.supervisor).returnForRework(id)).to.be.revertedWithCustomError(f.cases, "InvalidTransition");
    await expect(f.cases.connect(f.supervisor).assign(id, f.analyst2.address)).to.be.revertedWithCustomError(f.cases, "InvalidTransition");
    await expect(f.cases.connect(f.analyst).escalate(id, h("z"))).to.be.revertedWithCustomError(f.cases, "InvalidTransition");
    await expect(f.registry.connect(f.analyst).addEvidence(id, "bafy", h("z")))
      .to.be.revertedWithCustomError(f.registry, "CaseNotInProgress");
  });

  it("конфлікт інтересів: керівник, призначений аналітиком, не може закрити власну справу (T4)", async () => {
    const f = await deploy();
    await f.cases.grantRole(await f.cases.ANALYST_ROLE(), f.supervisor.address);
    const id = await openCase(f);
    await f.cases.connect(f.supervisor).assign(id, f.supervisor.address);
    await f.cases.connect(f.supervisor).escalate(id, h("c"));
    await expect(f.cases.connect(f.supervisor).close(id, true))
      .to.be.revertedWithCustomError(f.cases, "ConflictOfInterest");
  });

  it("аналітик не може закрити справу (потрібна SUPERVISOR)", async () => {
    const f = await deploy();
    const id = await toEscalated(f);
    await expect(f.cases.connect(f.analyst).close(id, true))
      .to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
  });

  it("неіснуюча справа: UnknownCase", async () => {
    const f = await deploy();
    await expect(f.cases.getCase(77)).to.be.revertedWithCustomError(f.cases, "UnknownCase");
    await expect(f.cases.connect(f.supervisor).assign(77, f.analyst.address)).to.be.revertedWithCustomError(f.cases, "UnknownCase");
    await expect(f.cases.isOverdue(77)).to.be.revertedWithCustomError(f.cases, "UnknownCase");
  });

  it("відкликання ролі: після revokeRole виклик відхиляється AccessControlUnauthorizedAccount (FR-12)", async () => {
    const f = await deploy();
    const id = await openCase(f);
    await f.cases.revokeRole(await f.cases.SUPERVISOR_ROLE(), f.supervisor.address);
    await expect(f.cases.connect(f.supervisor).assign(id, f.analyst.address))
      .to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
  });

  describe("строк на справу (керування часом)", () => {
    it("до закінчення строку reassign відхиляється (NotOverdue)", async () => {
      const f = await deploy();
      const id = await toInProgress(f);
      expect(await f.cases.isOverdue(id)).to.equal(false);
      await time.increase(SLA - 100);
      await expect(f.cases.connect(f.supervisor).reassign(id, f.analyst2.address))
        .to.be.revertedWithCustomError(f.cases, "NotOverdue");
    });

    it("після строку керівник замінює аналітика; новий аналітик може діяти", async () => {
      const f = await deploy();
      const id = await toInProgress(f);
      await time.increase(SLA + 10);
      expect(await f.cases.isOverdue(id)).to.equal(true);
      await expect(f.cases.connect(f.supervisor).reassign(id, f.analyst2.address))
        .to.emit(f.cases, "CaseReassigned").withArgs(id, f.analyst.address, f.analyst2.address);
      await f.registry.connect(f.analyst2).addEvidence(id, "bafy", h("e"));
      await expect(f.registry.connect(f.analyst).addEvidence(id, "bafy", h("e2")))
        .to.be.revertedWithCustomError(f.registry, "NotAssignee");
      expect(await f.cases.isOverdue(id)).to.equal(false);
    });

    it("аналітик, що втратив роль, замінюється одразу, без очікування строку", async () => {
      const f = await deploy();
      const id = await toInProgress(f);
      await f.cases.revokeRole(await f.cases.ANALYST_ROLE(), f.analyst.address);
      await f.cases.connect(f.supervisor).reassign(id, f.analyst2.address);
      expect((await f.cases.getCase(id)).analyst).to.equal(f.analyst2.address);
    });

    it("reassign: новий аналітик без ролі відхиляється; справа не в InProgress – теж", async () => {
      const f = await deploy();
      const id = await toInProgress(f);
      await time.increase(SLA + 10);
      await expect(f.cases.connect(f.supervisor).reassign(id, f.outsider.address))
        .to.be.revertedWithCustomError(f.cases, "NotAnalyst");
      const opened = await openCase(f, 2);
      await expect(f.cases.connect(f.supervisor).reassign(opened, f.analyst2.address))
        .to.be.revertedWithCustomError(f.cases, "InvalidTransition");
    });

    it("returnForRework скидає відлік строку", async () => {
      const f = await deploy();
      const id = await toEscalated(f);
      await time.increase(SLA + 10);
      await f.cases.connect(f.supervisor).returnForRework(id);
      expect(await f.cases.isOverdue(id)).to.equal(false);
    });

    it("setSla: межі перевіряються, доступно лише адміністратору", async () => {
      const f = await deploy();
      await expect(f.cases.setSla(60)).to.be.revertedWithCustomError(f.cases, "InvalidSla");
      await expect(f.cases.setSla(100 * 24 * 3600)).to.be.revertedWithCustomError(f.cases, "InvalidSla");
      await expect(f.cases.connect(f.outsider).setSla(7200)).to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
      await expect(f.cases.setSla(7200)).to.emit(f.cases, "SlaChanged").withArgs(7200);
      expect(await f.cases.slaSeconds()).to.equal(7200);
    });

    it("конструктор відхиляє некоректний строк", async () => {
      const f = await deploy();
      const factory = await ethers.getContractFactory("CaseManager");
      await expect(factory.deploy(f.admin.address, await f.registry.getAddress(), await f.audit.getAddress(), 10))
        .to.be.revertedWithCustomError(factory, "InvalidSla");
    });
  });

  describe("аварійна зупинка і заміна оракула", () => {
    it("на паузі жодна зміна стану не проходить", async () => {
      const f = await deploy();
      const id = await toEscalated(f);
      await f.cases.pause();
      await expect(f.cases.connect(f.supervisor).close(id, true)).to.be.revertedWithCustomError(f.cases, "EnforcedPause");
      await expect(f.cases.connect(f.supervisor).returnForRework(id)).to.be.revertedWithCustomError(f.cases, "EnforcedPause");
      await f.cases.unpause();
      await f.cases.connect(f.supervisor).close(id, true);
    });

    it("після заміни оракула старий ключ не відкриває справи, новий відкриває", async () => {
      const f = await deploy();
      await f.registry.connect(f.oracle).flagEntity(tx(1), 9000, MODEL, 43, INPUT);
      await f.cases.replaceOracle(f.oracle.address, f.outsider.address);
      await expect(f.cases.connect(f.oracle).openCase(tx(1)))
        .to.be.revertedWithCustomError(f.cases, "AccessControlUnauthorizedAccount");
      await f.cases.connect(f.outsider).openCase(tx(1));
    });

    it("заміна оракула працює і під час паузи (аварійна процедура)", async () => {
      const f = await deploy();
      await f.cases.pause();
      await f.cases.replaceOracle(f.oracle.address, f.outsider.address);
      expect(await f.cases.hasRole(await f.cases.ORACLE_ROLE(), f.outsider.address)).to.equal(true);
    });
  });
});
