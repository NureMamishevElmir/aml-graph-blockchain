/** Оцінка в базисних пунктах → «93,00 %». */
export function formatScoreBp(bp: number | bigint | null | undefined): string {
  if (bp === null || bp === undefined) return "—";
  return `${(Number(bp) / 100).toFixed(2).replace(".", ",")} %`;
}

/** Імовірність 0..1 → «93,0 %». */
export function formatProb(p: number | null | undefined): string {
  if (p === null || p === undefined || Number.isNaN(p)) return "—";
  return `${(p * 100).toFixed(1).replace(".", ",")} %`;
}

/** Скорочення довгого хеша/адреси: 0x1234…abcd. */
export function shortHash(h: string | null | undefined, head = 6, tail = 4): string {
  if (!h) return "—";
  if (h.length <= head + tail + 3) return h;
  return `${h.slice(0, head)}…${h.slice(-tail)}`;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} Б`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1).replace(".", ",")} КБ`;
  return `${(n / 1024 / 1024).toFixed(1).replace(".", ",")} МБ`;
}

/** Unix-час (секунди) → локальний рядок. */
export function formatTs(sec: number | bigint | null | undefined): string {
  if (sec === null || sec === undefined || Number(sec) === 0) return "—";
  return new Date(Number(sec) * 1000).toLocaleString("uk-UA");
}

/** Відсотки F1 (0..100, можна з комою) → базисні пункти; null, якщо не число або поза діапазоном. */
export function percentToBp(text: string): number | null {
  const v = Number(text.trim().replace(",", "."));
  if (!Number.isFinite(v) || v < 0 || v > 100) return null;
  return Math.round(v * 100);
}

/** Чи схоже значення на bytes32 (0x + 64 hex). */
export const isBytes32 = (v: string): boolean => /^0x[0-9a-fA-F]{64}$/.test(v.trim());
export const isAddress = (v: string): boolean => /^0x[0-9a-fA-F]{40}$/.test(v.trim());
