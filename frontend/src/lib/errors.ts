import { Interface } from "ethers";
import auditAbi from "../abi/AuditLog.json";
import registryAbi from "../abi/EntityRegistry.json";
import casesAbi from "../abi/CaseManager.json";
import { STATUS_LABELS, statusName } from "./fsm";
import { shortHash } from "./format";

type AbiItem = { type: string; name?: string; inputs?: { type: string }[] };

/** Усі користувацькі помилки трьох контрактів в одному інтерфейсі (без дублікатів). */
function buildIface(): Interface {
  const seen = new Set<string>();
  const items: AbiItem[] = [];
  for (const abi of [casesAbi, registryAbi, auditAbi] as AbiItem[][]) {
    for (const it of abi) {
      if (it.type !== "error") continue;
      const sig = `${it.name}(${(it.inputs ?? []).map((i) => i.type).join(",")})`;
      if (seen.has(sig)) continue;
      seen.add(sig);
      items.push(it);
    }
  }
  return new Interface(items as never);
}
export const errorInterface = buildIface();

export interface DecodedRevert {
  name: string;
  args: unknown[];
}

/** Розбирає revert-дані (селектор + аргументи) за ABI. null, якщо помилка невідома. */
export function decodeRevertData(data: string | null | undefined): DecodedRevert | null {
  if (!data || typeof data !== "string" || !data.startsWith("0x") || data.length < 10) return null;
  try {
    const parsed = errorInterface.parseError(data);
    if (!parsed) return null;
    return { name: parsed.name, args: [...parsed.args] };
  } catch {
    return null;
  }
}

const statusArg = (v: unknown) => {
  const n = typeof v === "bigint" ? Number(v) : v;
  return STATUS_LABELS[statusName(n as number)] ?? String(v);
};

/** Дружнє повідомлення українською для розібраної помилки контракту. */
export function revertMessage(d: DecodedRevert): string {
  const a = d.args;
  switch (d.name) {
    case "AccessControlUnauthorizedAccount":
      return `У акаунта ${shortHash(String(a[0]))} немає потрібної ролі для цієї дії.`;
    case "AccessControlBadConfirmation":
      return "Роль можна зректися лише від власного імені.";
    case "EnforcedPause":
      return "Контракт призупинено (аварійна зупинка). Зміни стану тимчасово неможливі.";
    case "ExpectedPause":
      return "Контракт не на паузі, тому зняти паузу неможливо.";
    case "InvalidTransition":
      return `Перехід неможливий: зі стану «${statusArg(a[0])}» у «${statusArg(a[1])}».`;
    case "NotAssignee":
      return "Ви не призначені аналітиком цієї справи.";
    case "NotAnalyst":
      return `Адреса ${shortHash(String(a[0]))} не має ролі аналітика.`;
    case "ConflictOfInterest":
      return "Конфлікт інтересів: керівник не може закрити справу, у якій сам є аналітиком.";
    case "NotOverdue":
      return `Строк на справу #${String(a[0])} ще не вийшов, а аналітик досі має роль: замінити його не можна.`;
    case "UnknownCase":
      return `Справи #${String(a[0])} не існує.`;
    case "CaseAlreadyOpen":
      return `На цю транзакцію вже відкрито справу #${String(a[1])}.`;
    case "NotFlagged":
      return "Транзакцію не позначено оракулом.";
    case "EmptyValue":
      return "Порожнє значення: хеш або CID не може бути порожнім.";
    case "InvalidSla":
      return "Строк на справу поза допустимими межами.";
    case "InvalidOracle":
      return `Недопустима адреса нового оракула ${shortHash(String(a[0]))} (нульова або вже має роль).`;
    case "NotAnOracle":
      return `Адреса ${shortHash(String(a[0]))} не має ролі оракула.`;
    case "AlreadyFlagged":
      return "Транзакцію вже позначено.";
    case "UnknownModel":
      return `Версію моделі ${shortHash(String(a[0]))} не зареєстровано.`;
    case "ModelNotActive":
      return `Версію моделі ${shortHash(String(a[0]))} вимкнено.`;
    case "ModelExists":
      return `Версію моделі ${shortHash(String(a[0]))} уже зареєстровано.`;
    case "InvalidModel":
      return "Некоректна модель: нульовий хеш або F1 поза діапазоном 0–100 %.";
    case "ScoreOutOfRange":
      return "Оцінка поза діапазоном 0–10000 б.п.";
    case "CaseNotInProgress":
      return `Справа #${String(a[0])} не у стані «У роботі»: докази додавати не можна.`;
    case "TooManyEvidence":
      return `У справі #${String(a[0])} досягнуто ліміту доказів.`;
    case "CaseManagerAlreadySet":
      return "Менеджер справ уже підключено.";
    default:
      return `Контракт відхилив операцію (${d.name}).`;
  }
}

/** Шукає hex-дані помилки в типових місцях об'єкта помилки ethers/MetaMask. */
export function extractRevertData(err: unknown): string | null {
  const seen = new Set<unknown>();
  const walk = (e: unknown, depth: number): string | null => {
    if (!e || typeof e !== "object" || depth > 5 || seen.has(e)) return null;
    seen.add(e);
    const o = e as Record<string, unknown>;
    for (const k of ["data", "revert"]) {
      const v = o[k];
      if (typeof v === "string" && /^0x[0-9a-fA-F]{8,}$/.test(v)) return v;
    }
    for (const k of ["error", "info", "cause", "payload", "data"]) {
      const r = walk(o[k], depth + 1);
      if (r) return r;
    }
    return null;
  };
  const direct = walk(err, 0);
  if (direct) return direct;
  const msg = err instanceof Error ? err.message : String(err);
  const m = msg.match(/0x[0-9a-fA-F]{8,}/g);
  return m ? m.find((x) => decodeRevertData(x)) ?? null : null;
}

/** Підсумок: будь-яку помилку (контракт, гаманець, мережа, API) → зрозумілий рядок українською. */
export function friendlyError(err: unknown): string {
  const e = err as { name?: string; code?: string | number; message?: string; shortMessage?: string; reason?: string } | null;
  if (!e) return "Невідома помилка.";
  if (e.name === "ApiError" && e.message) return e.message;
  if (e.code === "ACTION_REJECTED" || e.code === 4001) return "Підпис скасовано користувачем.";
  const data = extractRevertData(err);
  const dec = decodeRevertData(data);
  if (dec) return revertMessage(dec);
  if (e.code === "NETWORK_ERROR" || e.code === "SERVER_ERROR" || e.code === "TIMEOUT") {
    return "Немає зв'язку з вузлом мережі. Перевірте, що RPC доступний.";
  }
  if (e.code === "INSUFFICIENT_FUNDS") return "Недостатньо коштів на газ.";
  if (e.code === "NONCE_EXPIRED" || e.code === "REPLACEMENT_UNDERPRICED") return "Конфлікт nonce: повторіть дію.";
  if (e.code === "INVALID_ARGUMENT") return `Некоректне значення: ${e.shortMessage ?? e.message ?? ""}`;
  const reason = e.reason ?? e.shortMessage ?? e.message;
  return reason ? `Помилка: ${reason}` : "Невідома помилка.";
}
