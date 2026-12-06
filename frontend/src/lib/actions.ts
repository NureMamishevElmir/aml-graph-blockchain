import { id } from "ethers";

/** Назви дій журналу аудиту; ідентифікатор у ланцюгу = keccak256(назва). */
export const ACTION_NAMES = [
  "ENTITY_FLAGGED",
  "CASE_OPENED",
  "CASE_ASSIGNED",
  "CASE_REASSIGNED",
  "EVIDENCE_ADDED",
  "CASE_ESCALATED",
  "CASE_RETURNED",
  "CASE_CONFIRMED",
  "CASE_DISMISSED",
] as const;
export type ActionName = (typeof ACTION_NAMES)[number];

export const ACTION_LABELS: Record<ActionName, string> = {
  ENTITY_FLAGGED: "Транзакцію позначено моделлю",
  CASE_OPENED: "Справу відкрито",
  CASE_ASSIGNED: "Справу призначено аналітику",
  CASE_REASSIGNED: "Аналітика замінено",
  EVIDENCE_ADDED: "Додано доказ",
  CASE_ESCALATED: "Справу передано керівнику",
  CASE_RETURNED: "Справу повернено на доопрацювання",
  CASE_CONFIRMED: "Справу підтверджено",
  CASE_DISMISSED: "Справу відхилено (хибна тривога)",
};

export const actionHash = (name: string): string => id(name);

const BY_HASH: Record<string, ActionName> = Object.fromEntries(
  ACTION_NAMES.map((n) => [actionHash(n).toLowerCase(), n]),
);

/** Назва дії за хешем або null, якщо хеш невідомий. */
export function actionName(hash: string): ActionName | null {
  return BY_HASH[hash.toLowerCase()] ?? null;
}

export function actionLabel(hash: string): string {
  const n = actionName(hash);
  return n ? ACTION_LABELS[n] : "Невідома дія";
}
