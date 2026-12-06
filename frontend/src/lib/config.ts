export interface AppConfig {
  chainId: number;
  rpcUrl: string;
  explorerTxUrl: string;
  contracts: { AuditLog: string; EntityRegistry: string; CaseManager: string };
  ipfsGateway: string;
  fromBlock: number;
  /** Звідки отримано конфігурацію. */
  source: "api" | "fallback";
}

export const API_BASE: string = (import.meta.env.VITE_API_URL as string | undefined) ?? "";
const ENV_RPC = (import.meta.env.VITE_RPC_URL as string | undefined) ?? "http://127.0.0.1:8545";

interface RawConfig {
  chainId?: number;
  rpcUrl?: string;
  explorerTxUrl?: string;
  contracts?: Partial<AppConfig["contracts"]>;
  ipfsGateway?: string;
}

/** Зводить сиру відповідь до AppConfig; кидає помилку, якщо немає адрес контрактів. */
export function normalizeConfig(raw: RawConfig, source: AppConfig["source"], fromBlock = 0): AppConfig {
  const c = raw.contracts;
  if (!c?.AuditLog || !c.EntityRegistry || !c.CaseManager) throw new Error("У конфігурації немає адрес контрактів");
  return {
    chainId: Number(raw.chainId ?? 31337),
    rpcUrl: raw.rpcUrl || ENV_RPC,
    explorerTxUrl: raw.explorerTxUrl ?? "",
    contracts: { AuditLog: c.AuditLog, EntityRegistry: c.EntityRegistry, CaseManager: c.CaseManager },
    ipfsGateway: raw.ipfsGateway ?? `${API_BASE}/api/evidence/file/`,
    fromBlock,
    source,
  };
}

/** Спершу /api/config; якщо API недоступне, то /deployments.json (копія deployments/localhost.json). */
export async function loadConfig(): Promise<AppConfig> {
  let apiError = "";
  try {
    const r = await fetch(`${API_BASE}/api/config`);
    if (r.ok) {
      const raw = (await r.json()) as RawConfig;
      return normalizeConfig(raw, "api");
    }
    apiError = `API відповіло ${r.status}`;
  } catch (e) {
    apiError = (e as Error).message;
  }
  try {
    const r = await fetch("/deployments.json");
    if (!r.ok) throw new Error(`deployments.json: ${r.status}`);
    const d = await r.json();
    return normalizeConfig(
      { chainId: d.chainId, contracts: d, rpcUrl: ENV_RPC },
      "fallback",
      Number(d.blocks?.AuditLog ?? 0),
    );
  } catch (e) {
    throw new Error(`Не вдалося завантажити конфігурацію (${apiError}; ${(e as Error).message})`);
  }
}

/** Посилання на транзакцію в оглядачі або null для локальної мережі. */
export function explorerLink(cfg: AppConfig, txHash: string): string | null {
  return cfg.explorerTxUrl ? `${cfg.explorerTxUrl}${txHash}` : null;
}
