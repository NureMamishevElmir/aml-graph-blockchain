import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { BrowserProvider, JsonRpcProvider, type ContractTransactionResponse, type JsonRpcSigner, type Signer } from "ethers";
import { loadConfig, explorerLink, type AppConfig } from "./lib/config";
import { getContracts, makeProvider, readRoles, type Contracts } from "./lib/chain";
import { NO_ROLES, type Roles } from "./lib/fsm";
import { friendlyError } from "./lib/errors";
import { api } from "./lib/api";

export type WalletMode = "none" | "test" | "metamask";

/** Підписи п'яти тестових акаунтів Hardhat за ролями. */
export const TEST_ACCOUNT_LABELS = ["Адмін", "Оракул", "Керівник", "Аналітик 1", "Аналітик 2"];

export interface Toast {
  id: number;
  kind: "sign" | "wait" | "ok" | "err" | "info";
  text: string;
  hash?: string;
  link?: string | null;
}

interface AppState {
  cfg: AppConfig | null;
  cfgError: string | null;
  provider: JsonRpcProvider | null;
  reads: Contracts | null;
  apiOnline: boolean | null;
  mode: WalletMode;
  address: string | null;
  signer: Signer | null;
  chainOk: boolean;
  walletChainId: number | null;
  roles: Roles;
  testIndex: number;
  testAccounts: string[];
  /** Лічильник оновлень: збільшується після кожної підтвердженої транзакції. */
  version: number;
  toasts: Toast[];
  connectTest: (index?: number) => Promise<void>;
  connectMetaMask: () => Promise<void>;
  disconnect: () => void;
  switchNetwork: () => Promise<void>;
  /** Виконує запис у ланцюг з показом статусів; повертає чи вдалося. */
  sendTx: (label: string, fn: (c: Contracts) => Promise<ContractTransactionResponse>) => Promise<boolean>;
  notify: (kind: Toast["kind"], text: string) => void;
  dismissToast: (id: number) => void;
  refresh: () => void;
}

const Ctx = createContext<AppState | null>(null);
export const useApp = (): AppState => {
  const v = useContext(Ctx);
  if (!v) throw new Error("useApp поза AppProvider");
  return v;
};

declare global {
  interface Window {
    ethereum?: {
      request: (a: { method: string; params?: unknown[] }) => Promise<unknown>;
      on?: (ev: string, cb: (...a: unknown[]) => void) => void;
      removeListener?: (ev: string, cb: (...a: unknown[]) => void) => void;
    };
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [cfg, setCfg] = useState<AppConfig | null>(null);
  const [cfgError, setCfgError] = useState<string | null>(null);
  const [provider, setProvider] = useState<JsonRpcProvider | null>(null);
  const [apiOnline, setApiOnline] = useState<boolean | null>(null);
  const [mode, setMode] = useState<WalletMode>("none");
  const [signer, setSigner] = useState<Signer | null>(null);
  const [address, setAddress] = useState<string | null>(null);
  const [walletChainId, setWalletChainId] = useState<number | null>(null);
  const [roles, setRoles] = useState<Roles>(NO_ROLES);
  const [testIndex, setTestIndex] = useState<number>(() => Number(localStorage.getItem("testIndex") ?? 3));
  const [testAccounts, setTestAccounts] = useState<string[]>([]);
  const [version, setVersion] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const toastId = useRef(0);

  const reads = useMemo(() => (cfg && provider ? getContracts(cfg, provider) : null), [cfg, provider]);

  useEffect(() => {
    loadConfig()
      .then((c) => {
        setCfg(c);
        setProvider(makeProvider(c));
      })
      .catch((e: Error) => setCfgError(e.message));
  }, []);

  useEffect(() => {
    const check = () => api.health().then(() => setApiOnline(true)).catch(() => setApiOnline(false));
    check();
    const t = setInterval(check, 15000);
    return () => clearInterval(t);
  }, []);

  const dismissToast = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const pushToast = useCallback((t: Omit<Toast, "id">): number => {
    const id = ++toastId.current;
    setToasts((l) => [...l, { ...t, id }]);
    return id;
  }, []);
  const patchToast = useCallback((id: number, p: Partial<Toast>) => setToasts((l) => l.map((x) => (x.id === id ? { ...x, ...p } : x))), []);
  const notify = useCallback((kind: Toast["kind"], text: string) => {
    const id = pushToast({ kind, text });
    if (kind !== "err") setTimeout(() => dismissToast(id), 8000);
  }, [pushToast, dismissToast]);

  const refresh = useCallback(() => setVersion((v) => v + 1), []);

  // Ролі читаються з ланцюга при зміні акаунта і після кожної транзакції.
  useEffect(() => {
    if (!reads || !address) { setRoles(NO_ROLES); return; }
    let alive = true;
    readRoles(reads, address).then((r) => alive && setRoles(r)).catch((e) => notify("err", friendlyError(e)));
    return () => { alive = false; };
  }, [reads, address, version, notify]);

  const connectTest = useCallback(async (index?: number) => {
    if (!provider) return;
    try {
      const i = index ?? testIndex;
      const accs = await provider.listAccounts();
      if (accs.length === 0) throw new Error("Вузол не повернув жодного акаунта (чи запущено hardhat node?)");
      setTestAccounts(accs.map((a) => a.address));
      const s: JsonRpcSigner = await provider.getSigner(Math.min(i, accs.length - 1));
      setTestIndex(i);
      localStorage.setItem("testIndex", String(i));
      setMode("test");
      setSigner(s);
      setAddress(s.address);
      setWalletChainId(Number((await provider.getNetwork()).chainId));
    } catch (e) {
      notify("err", `Тестовий гаманець: ${friendlyError(e)}`);
    }
  }, [provider, testIndex, notify]);

  const bindMetaMask = useCallback(async (request: boolean) => {
    if (!window.ethereum) { notify("err", "MetaMask не знайдено. Встановіть розширення або скористайтеся тестовим гаманцем."); return; }
    try {
      const bp = new BrowserProvider(window.ethereum);
      if (request) await bp.send("eth_requestAccounts", []);
      const s = await bp.getSigner();
      setMode("metamask");
      setSigner(s);
      setAddress(s.address);
      setWalletChainId(Number((await bp.getNetwork()).chainId));
    } catch (e) {
      notify("err", friendlyError(e));
    }
  }, [notify]);
  const connectMetaMask = useCallback(() => bindMetaMask(true), [bindMetaMask]);

  useEffect(() => {
    if (mode !== "metamask" || !window.ethereum?.on) return;
    const on = () => { void bindMetaMask(false); };
    window.ethereum.on("accountsChanged", on);
    window.ethereum.on("chainChanged", on);
    return () => {
      window.ethereum?.removeListener?.("accountsChanged", on);
      window.ethereum?.removeListener?.("chainChanged", on);
    };
  }, [mode, bindMetaMask]);

  const disconnect = useCallback(() => {
    setMode("none"); setSigner(null); setAddress(null); setWalletChainId(null); setRoles(NO_ROLES);
  }, []);

  const switchNetwork = useCallback(async () => {
    if (!cfg || !window.ethereum) return;
    const chainId = "0x" + cfg.chainId.toString(16);
    try {
      await window.ethereum.request({ method: "wallet_switchEthereumChain", params: [{ chainId }] });
    } catch (e) {
      if ((e as { code?: number }).code === 4902) {
        try {
          await window.ethereum.request({
            method: "wallet_addEthereumChain",
            params: [{ chainId, chainName: `AML (${cfg.chainId})`, rpcUrls: [cfg.rpcUrl], nativeCurrency: { name: "ETH", symbol: "ETH", decimals: 18 } }],
          });
        } catch (e2) { notify("err", friendlyError(e2)); }
      } else notify("err", friendlyError(e));
    }
  }, [cfg, notify]);

  const chainOk = !!cfg && walletChainId === cfg.chainId;

  const sendTx = useCallback(async (label: string, fn: (c: Contracts) => Promise<ContractTransactionResponse>): Promise<boolean> => {
    if (!cfg || !signer) { notify("err", "Спершу підключіть гаманець."); return false; }
    if (!chainOk) { notify("err", `Гаманець у неправильній мережі: потрібен chainId ${cfg.chainId}.`); return false; }
    const id = pushToast({ kind: "sign", text: `${label}: підпишіть транзакцію у гаманці…` });
    try {
      const tx = await fn(getContracts(cfg, signer));
      patchToast(id, { kind: "wait", text: `${label}: очікуємо підтвердження…`, hash: tx.hash, link: explorerLink(cfg, tx.hash) });
      const rc = await tx.wait();
      if (rc && rc.status === 0) throw new Error("Транзакцію відхилено мережею");
      patchToast(id, { kind: "ok", text: `${label} — підтверджено`, hash: tx.hash, link: explorerLink(cfg, tx.hash) });
      setTimeout(() => dismissToast(id), 15000);
      refresh();
      return true;
    } catch (e) {
      patchToast(id, { kind: "err", text: `${label}: ${friendlyError(e)}` });
      console.error(label, e);
      return false;
    }
  }, [cfg, signer, chainOk, notify, pushToast, patchToast, dismissToast, refresh]);

  const value: AppState = {
    cfg, cfgError, provider, reads, apiOnline, mode, address, signer, chainOk, walletChainId, roles,
    testIndex, testAccounts, version, toasts, connectTest, connectMetaMask, disconnect, switchNetwork,
    sendTx, notify, dismissToast, refresh,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** Невеликий хук завантаження даних зі станами «завантаження / помилка / дані». */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    fn()
      .then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError(friendlyError(e)); })
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  // «loading» лише поки даних ще немає: повторне читання не стирає екран (без миготіння).
  return { data, error, loading: loading && data === null, reload: () => setTick((t) => t + 1) };
}
