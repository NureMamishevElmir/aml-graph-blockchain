import { describe, expect, it } from "vitest";
import { Interface, id, keccak256, toUtf8Bytes } from "ethers";
import { ACTION_NAMES, actionHash, actionName, actionLabel } from "./actions";
import { allowedActions, actionsByStatus, progressIndex, Status, statusLabel, NO_ROLES, isFinal } from "./fsm";
import { decodeRevertData, friendlyError, revertMessage, errorInterface } from "./errors";
import { formatScoreBp, formatProb, shortHash, percentToBp, isBytes32, isAddress } from "./format";
import { sha256Text, sha256Bytes, sameHash } from "./hash";
import { normalizeConfig } from "./config";

const iface = (sig: string) => new Interface([`error ${sig}`]);

describe("хеші дій журналу", () => {
  it("хеш дії = keccak256 від назви", () => {
    for (const n of ACTION_NAMES) expect(actionHash(n)).toBe(keccak256(toUtf8Bytes(n)));
  });
  it("розпізнає назву за хешем, незалежно від регістру", () => {
    expect(actionName(id("CASE_OPENED"))).toBe("CASE_OPENED");
    expect(actionName(id("CASE_OPENED").toUpperCase().replace("0X", "0x"))).toBe("CASE_OPENED");
    expect(actionName(id("SOMETHING"))).toBeNull();
    expect(actionLabel(id("SOMETHING"))).toBe("Невідома дія");
  });
  it("усі 9 дій різні", () => {
    expect(new Set(ACTION_NAMES.map(actionHash)).size).toBe(9);
  });
});

describe("автомат станів справи", () => {
  const sup = { ...NO_ROLES, supervisor: true };
  const an = { ...NO_ROLES, analyst: true };
  it("Opened: лише призначення, лише керівник", () => {
    expect(actionsByStatus(Status.Opened)).toEqual(["assign"]);
    expect(allowedActions("Opened", sup, false)).toEqual(["assign"]);
    expect(allowedActions("Opened", an, false)).toEqual([]);
  });
  it("InProgress: аналітик-виконавець додає докази й передає; сторонній аналітик нічого", () => {
    expect(allowedActions("InProgress", an, true)).toEqual(["addEvidence", "escalate"]);
    expect(allowedActions("InProgress", an, false)).toEqual([]);
    expect(allowedActions("InProgress", sup, false)).toEqual(["reassign"]);
  });
  it("Escalated: керівник повертає або закриває", () => {
    expect(allowedActions("Escalated", sup, false)).toEqual(["returnForRework", "closeConfirmed", "closeDismissed"]);
    expect(allowedActions("Escalated", an, true)).toEqual([]);
  });
  it("кінцеві стани без дій", () => {
    expect(allowedActions(Status.Confirmed, sup, false)).toEqual([]);
    expect(allowedActions(Status.Dismissed, sup, false)).toEqual([]);
    expect(isFinal("Confirmed")).toBe(true);
    expect(isFinal("Escalated")).toBe(false);
  });
  it("прогрес і підписи", () => {
    expect([1, 2, 3, 4, 5].map(progressIndex)).toEqual([0, 1, 2, 3, 3]);
    expect(statusLabel(2)).toBe("У роботі");
  });
});

describe("розбір помилок контрактів", () => {
  it("AccessControlUnauthorizedAccount", () => {
    const data = iface("AccessControlUnauthorizedAccount(address account, bytes32 neededRole)").encodeErrorResult(
      "AccessControlUnauthorizedAccount", ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8", id("SUPERVISOR_ROLE")]);
    const d = decodeRevertData(data);
    expect(d?.name).toBe("AccessControlUnauthorizedAccount");
    expect(revertMessage(d!)).toContain("немає потрібної ролі");
  });
  it("InvalidTransition показує назви станів українською", () => {
    const data = iface("InvalidTransition(uint8 from, uint8 to)").encodeErrorResult("InvalidTransition", [2, 4]);
    const msg = friendlyError({ data });
    expect(msg).toContain("У роботі");
    expect(msg).toContain("Підтверджена");
  });
  it("помилка всередині вкладеного об'єкта ethers", () => {
    const data = errorInterface.encodeErrorResult("EnforcedPause", []);
    expect(friendlyError({ code: "CALL_EXCEPTION", info: { error: { data } } })).toContain("призупинено");
  });
  it("NotAssignee, ConflictOfInterest, NotOverdue", () => {
    expect(friendlyError({ data: errorInterface.encodeErrorResult("NotAssignee", ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8"]) })).toContain("не призначені");
    expect(friendlyError({ data: errorInterface.encodeErrorResult("ConflictOfInterest", ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8"]) })).toContain("Конфлікт інтересів");
    expect(friendlyError({ data: errorInterface.encodeErrorResult("NotOverdue", [7]) })).toContain("#7");
  });
  it("відхилений підпис і невідома помилка", () => {
    expect(friendlyError({ code: "ACTION_REJECTED" })).toContain("скасовано");
    expect(friendlyError({ code: 4001 })).toContain("скасовано");
    expect(friendlyError(new Error("щось інше"))).toContain("щось інше");
    expect(decodeRevertData("0xdeadbeef")).toBeNull();
  });
});

describe("форматування", () => {
  it("оцінка в базисних пунктах", () => {
    expect(formatScoreBp(9300)).toBe("93,00 %");
    expect(formatScoreBp(8750)).toBe("87,50 %");
    expect(formatScoreBp(null)).toBe("—");
    expect(formatProb(0.9312)).toBe("93,1 %");
  });
  it("скорочення хеша, F1 у б.п., перевірки форматів", () => {
    expect(shortHash("0x1234567890abcdef1234567890abcdef", 6, 4)).toBe("0x1234…cdef");
    expect(percentToBp("78,37")).toBe(7837);
    expect(percentToBp("101")).toBeNull();
    expect(percentToBp("abc")).toBeNull();
    expect(isBytes32("0x" + "ab".repeat(32))).toBe(true);
    expect(isBytes32("0x12")).toBe(false);
    expect(isAddress("0x70997970C51812dc3A010C7d01b50e0d17dc79C8")).toBe(true);
  });
});

describe("SHA-256", () => {
  it("порожній рядок і «abc» відповідають еталонним значенням", async () => {
    expect(await sha256Text("")).toBe("0xe3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    expect(await sha256Text("abc")).toBe("0xba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });
  it("працює з байтами та порівнює хеші без регістру й префікса", async () => {
    const h = await sha256Bytes(new Uint8Array([97, 98, 99]));
    expect(sameHash(h, "BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD")).toBe(true);
    expect(sameHash(h, h.replace(/.$/, "0"))).toBe(false);
  });
});

describe("конфігурація", () => {
  it("нормалізує відповідь API", () => {
    const c = normalizeConfig({ chainId: 31337, contracts: { AuditLog: "0xa", EntityRegistry: "0xb", CaseManager: "0xc" } }, "api");
    expect(c.chainId).toBe(31337);
    expect(c.explorerTxUrl).toBe("");
  });
  it("без адрес контрактів — помилка", () => {
    expect(() => normalizeConfig({}, "api")).toThrow();
  });
});
