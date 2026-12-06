"""Надсилання транзакцій оракула: нонси, повтори з експоненційною затримкою, очікування квитанції."""
from __future__ import annotations

import time
from typing import Callable

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import ProviderConnectionError, TimeExhausted

NONCE_HINTS = ("nonce", "already known", "replacement transaction underpriced", "known transaction")


class TxReverted(RuntimeError):
    """Транзакцію змайнено зі статусом 0 або контракт відхилив виклик (повтор не допоможе)."""


class NetworkExhausted(RuntimeError):
    """Мережеві повтори вичерпано."""


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (RequestException, ConnectionError, TimeoutError, TimeExhausted, ProviderConnectionError)):
        return True
    msg = str(exc).lower()
    return any(h in msg for h in NONCE_HINTS)


class TxSender:
    def __init__(self, w3: Web3, account, retries: int = 5, base_delay: float = 1.0,
                 receipt_timeout: float = 120.0, sleep: Callable[[float], None] = time.sleep, on_retry=None):
        self.w3, self.account = w3, account
        self.retries, self.base_delay, self.receipt_timeout = retries, base_delay, receipt_timeout
        self.sleep, self.on_retry = sleep, on_retry

    def send(self, fn, done: Callable[[], bool] | None = None):
        """Підписує й надсилає виклик контракту `fn`, чекає квитанцію.

        `done` — перевірка стану ланцюга перед кожним повтором: якщо дію вже виконано (наприклад,
        попередня спроба встигла змайнитись, а відповідь загубилась), повторно не надсилаємо.
        Повертає квитанцію або None, якщо done() = True.
        """
        last_hash = None
        for attempt in range(self.retries + 1):
            try:
                if attempt > 0 and last_hash is not None:  # спершу з'ясовуємо долю попередньої транзакції
                    try:
                        r = self.w3.eth.get_transaction_receipt(last_hash)
                        return self._check(r)
                    except Exception:
                        pass
                if attempt > 0 and done is not None and done():
                    return None
                nonce = self.w3.eth.get_transaction_count(self.account.address, "pending")
                tx = fn.build_transaction({"from": self.account.address, "nonce": nonce})
                signed = self.account.sign_transaction(tx)
                last_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
                r = self.w3.eth.wait_for_transaction_receipt(last_hash, timeout=self.receipt_timeout, poll_latency=0.1)
                return self._check(r)
            except TxReverted:
                raise
            except Exception as exc:
                if not is_retryable(exc):
                    raise
                if attempt == self.retries:
                    raise NetworkExhausted(f"Мережеві повтори вичерпано: {exc}") from exc
                delay = self.base_delay * (2 ** attempt)
                if self.on_retry:
                    self.on_retry(attempt + 1, delay, exc)
                self.sleep(delay)
        raise NetworkExhausted("unreachable")

    @staticmethod
    def _check(receipt):
        if receipt["status"] != 1:
            raise TxReverted(f"Транзакцію відхилено: {receipt['transactionHash'].hex()}")
        return receipt
