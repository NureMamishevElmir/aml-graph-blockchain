/** Стани справи; порядок збігається з enum Status у ICaseManager. */
export enum Status {
  None = 0,
  Opened = 1,
  InProgress = 2,
  Escalated = 3,
  Confirmed = 4,
  Dismissed = 5,
}

export const STATUS_NAMES = ["None", "Opened", "InProgress", "Escalated", "Confirmed", "Dismissed"] as const;

export const STATUS_LABELS: Record<string, string> = {
  None: "Немає",
  Opened: "Відкрита",
  InProgress: "У роботі",
  Escalated: "У керівника",
  Confirmed: "Підтверджена",
  Dismissed: "Відхилена",
};

export const statusName = (s: number | string): string =>
  typeof s === "string" ? s : (STATUS_NAMES[s] ?? "None");
export const statusLabel = (s: number | string): string => STATUS_LABELS[statusName(s)] ?? String(s);
export const isFinal = (s: number | string): boolean => ["Confirmed", "Dismissed"].includes(statusName(s));

/** Кроки лінійки прогресу на картці справи. */
export const PROGRESS_STEPS = ["Opened", "InProgress", "Escalated", "Closed"] as const;

/** Індекс активного кроку (0..3) у лінійці прогресу; -1 для невідомого стану. */
export function progressIndex(s: number | string): number {
  switch (statusName(s)) {
    case "Opened": return 0;
    case "InProgress": return 1;
    case "Escalated": return 2;
    case "Confirmed":
    case "Dismissed": return 3;
    default: return -1;
  }
}

export type CaseAction = "assign" | "reassign" | "addEvidence" | "escalate" | "returnForRework" | "closeConfirmed" | "closeDismissed";

export interface Roles {
  admin: boolean;
  analyst: boolean;
  supervisor: boolean;
  oracle: boolean;
}
export const NO_ROLES: Roles = { admin: false, analyst: false, supervisor: false, oracle: false };

/** Які дії взагалі можливі в стані (незалежно від ролі). */
export function actionsByStatus(s: number | string): CaseAction[] {
  switch (statusName(s)) {
    case "Opened": return ["assign"];
    case "InProgress": return ["addEvidence", "escalate", "reassign"];
    case "Escalated": return ["returnForRework", "closeConfirmed", "closeDismissed"];
    default: return [];
  }
}

/** Чи має роль право на дію (без урахування стану). */
export function roleAllows(action: CaseAction, roles: Roles, isAssignee: boolean): boolean {
  switch (action) {
    case "assign":
    case "reassign":
    case "returnForRework":
    case "closeConfirmed":
    case "closeDismissed":
      return roles.supervisor;
    case "addEvidence":
    case "escalate":
      return isAssignee;
  }
}

/** Дії, доступні користувачеві зараз: стан справи І роль. */
export function allowedActions(s: number | string, roles: Roles, isAssignee: boolean): CaseAction[] {
  return actionsByStatus(s).filter((a) => roleAllows(a, roles, isAssignee));
}

export const ACTION_TITLES: Record<CaseAction, string> = {
  assign: "Призначити аналітика",
  reassign: "Замінити аналітика",
  addEvidence: "Додати доказ",
  escalate: "Передати керівнику",
  returnForRework: "Повернути на доопрацювання",
  closeConfirmed: "Закрити як підтверджену",
  closeDismissed: "Закрити як хибну тривогу",
};
