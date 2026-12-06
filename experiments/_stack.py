"""Допоміжний модуль експериментів: піднімає ізольований локальний стенд (вузол Hardhat, контракти, API, оракул).

Стенд не чіпає інших запущених сервісів: окремі порти, окремі БД і сховище доказів у тимчасовому каталозі,
адреси контрактів передаються через змінні середовища (deployments/localhost.json після розгортання
відновлюється у вихідний стан).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.chain import load_abi  # noqa: E402

HARDHAT_MNEMONIC = "test test test test test test test test test test test junk"
GAS_LIMITS = {"flagEntity": 260_000, "openCase": 300_000, "assign": 220_000, "addEvidence": 260_000,
              "escalate": 160_000, "close": 160_000, "grantRole": 120_000}


def hardhat_account(i: int):
    from eth_account import Account
    Account.enable_unaudited_hdwallet_features()
    return Account.from_mnemonic(HARDHAT_MNEMONIC, account_path=f"m/44'/60'/0'/0/{i}")


def kill_tree(proc: subprocess.Popen | None):
    if proc is None or proc.poll() is not None:
        return
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)


def tree_cpu(pid: int) -> float:
    """Сумарний процесорний час (користувацький + системний, с) процесу й усіх нащадків."""
    try:
        p = psutil.Process(pid)
        procs = [p] + p.children(recursive=True)
    except psutil.Error:
        return 0.0
    total = 0.0
    for q in procs:
        try:
            t = q.cpu_times()
            total += t.user + t.system
        except psutil.Error:
            pass
    return total


class Rpc:
    """Мінімальний синхронний JSON-RPC клієнт."""

    def __init__(self, url: str):
        self.url = url
        self.c = httpx.Client(timeout=120)
        self._id = 0

    def __call__(self, method: str, params: list | None = None):
        self._id += 1
        r = self.c.post(self.url, json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []})
        j = r.json()
        if "error" in j:
            raise RuntimeError(f"{method}: {j['error']}")
        return j["result"]


class Stack:
    def __init__(self, tag: str, rpc_port: int, api_port: int, *, max_cases: int = 20, api_env: dict | None = None):
        self.tag, self.rpc_port, self.api_port = tag, rpc_port, api_port
        self.work = Path(tempfile.mkdtemp(prefix=f"aml_{tag}_"))
        self.rpc_url = f"http://127.0.0.1:{rpc_port}"
        self.api_url = f"http://127.0.0.1:{api_port}"
        self.node = self.api = self.oracle_watch = None
        self.rpc = Rpc(self.rpc_url)
        self.dep: dict = {}
        self.max_cases = max_cases
        self.extra_env = api_env or {}
        self.logs = {}

    # ----------------------------------------------------------------- середовище
    def env(self) -> dict:
        e = {**os.environ, "RPC_URL": self.rpc_url, "NETWORK": "exp_" + self.tag,
             "DATABASE_URL": "sqlite:///" + (self.work / "aml.db").as_posix(),
             "EVIDENCE_DIR": str(self.work / "storage"),
             "EVIDENCE_KEY": "11" * 32, "ORACLE_LOG": str(self.work / "oracle.jsonl"),
             "MAX_CASES_PER_STEP": str(self.max_cases), "PYTHONIOENCODING": "utf-8",
             "PUBLIC_RPC_URL": self.rpc_url, "PUBLIC_API_URL": self.api_url,
             "DEPLOYMENT_FILE": str(self.work / "deployment.json"), "TX_BACKOFF": "0.5"}
        e.update(self.extra_env)
        return e

    def _log(self, name: str):
        f = open(self.work / f"{name}.log", "wb")
        self.logs[name] = f
        return f

    # ----------------------------------------------------------------- вузол
    def start_node(self, mining_ms: int | None = None):
        env = {**os.environ}
        env.pop("MINING_INTERVAL_MS", None)
        if mining_ms:
            env["MINING_INTERVAL_MS"] = str(mining_ms)
        self.node = subprocess.Popen(f"npx hardhat node --port {self.rpc_port}", cwd=ROOT, env=env, shell=True,
                                     stdout=self._log("node"), stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                self.rpc("eth_chainId")
                return
            except Exception:
                time.sleep(0.5)
        raise RuntimeError("вузол Hardhat не запустився")

    def set_mining(self, mode: str, interval_ms: int = 2000):
        """mode: auto | interval | manual. Перемикання режиму майнінгу вузла."""
        if mode == "auto":
            self.rpc("evm_setIntervalMining", [0])
            self.rpc("evm_setAutomine", [True])
        elif mode == "interval":
            self.rpc("evm_setAutomine", [False])
            self.rpc("evm_setIntervalMining", [interval_ms])
        else:
            self.rpc("evm_setIntervalMining", [0])
            self.rpc("evm_setAutomine", [False])

    # ----------------------------------------------------------------- контракти
    def deploy(self):
        env = {**os.environ, "RPC_URL": self.rpc_url}
        env.pop("MINING_INTERVAL_MS", None)
        dep_file = ROOT / "deployments" / "localhost.json"
        backup = dep_file.read_bytes() if dep_file.exists() else None
        try:
            for script in ("deploy.ts", "seed.ts"):
                r = subprocess.run(f"npx hardhat run scripts/{script} --network localhost", cwd=ROOT, env=env,
                                   shell=True, capture_output=True, text=True, encoding="utf-8")
                if r.returncode != 0:
                    raise RuntimeError(f"{script}: {r.stdout[-800:]} {r.stderr[-800:]}")
                if script == "deploy.ts":
                    self.dep = json.loads(dep_file.read_text(encoding="utf-8"))
        finally:
            if backup is not None:
                dep_file.write_bytes(backup)
            elif dep_file.exists():
                dep_file.unlink()
        (self.work / "deployment.json").write_text(json.dumps(self.dep), encoding="utf-8")

    # ----------------------------------------------------------------- API / оракул
    def start_api(self):
        self.api = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.main:app", "--port", str(self.api_port),
                                     "--log-level", "warning"], cwd=ROOT, env=self.env(),
                                    stdout=self._log("api"), stderr=subprocess.STDOUT)
        self.wait_api()

    def wait_api(self, timeout: float = 90):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if httpx.get(self.api_url + "/api/health", timeout=3).status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.4)
        raise RuntimeError("API не запустився")

    def stop_api(self):
        kill_tree(self.api)
        self.api = None

    def oracle_run(self, step: int, extra_env: dict | None = None, timeout: float = 600) -> dict:
        env = {**self.env(), **(extra_env or {})}
        r = subprocess.run([sys.executable, "-m", "oracle.main", "run", "--step", str(step)], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"oracle run: {r.stdout[-600:]} {r.stderr[-1200:]}")
        out = r.stdout[r.stdout.index("{"):]
        return json.loads(out)

    def oracle_log(self) -> list[dict]:
        p = Path(self.env()["ORACLE_LOG"])
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    def start_oracle_watch(self, extra_env: dict | None = None):
        self.oracle_watch = subprocess.Popen([sys.executable, "-m", "oracle.main", "watch"], cwd=ROOT,
                                             env={**self.env(), **(extra_env or {})},
                                             stdout=self._log("oracle"), stderr=subprocess.STDOUT)

    def stop_oracle_watch(self):
        kill_tree(self.oracle_watch)
        self.oracle_watch = None

    def start_all(self, mining_ms: int | None = None):
        self.start_node(mining_ms)
        self.deploy()

    def stop(self):
        for p in (self.api, self.oracle_watch, self.node):
            kill_tree(p)
        for f in self.logs.values():
            try:
                f.close()
            except Exception:
                pass
        self.api = self.oracle_watch = self.node = None

    def cleanup(self):
        shutil.rmtree(self.work, ignore_errors=True)


# --------------------------------------------------------------------------- кодування викликів
_w3 = None


def contract(name: str):
    global _w3
    from web3 import Web3
    if _w3 is None:
        _w3 = Web3()
    return _w3.eth.contract(abi=load_abi(name))


def calldata(c, fn: str, *args) -> str:
    return c.encode_abi(fn, args=list(args))


def mine_until_empty(rpc: Rpc, hashes: list[str], max_blocks: int = 5000) -> dict[str, dict]:
    """Режим manual: майнить блоки, доки всі надіслані транзакції не потраплять у блоки."""
    want = set(hashes)
    receipts: dict[str, dict] = {}
    for _ in range(max_blocks):
        if len(receipts) >= len(want):
            break
        rpc("evm_mine")
        blk = rpc("eth_getBlockByNumber", ["latest", False])
        for h in blk["transactions"]:
            if h in want:
                receipts[h] = rpc("eth_getTransactionReceipt", [h])
    return receipts
