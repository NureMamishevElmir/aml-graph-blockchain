import pytest
from eth_account import Account
from requests.exceptions import ConnectionError as ReqConnectionError

from api import config as C
from api.chain import Chain
from oracle import signer
from oracle.tests.conftest import FakeChain
from oracle.txsender import NetworkExhausted, TxReverted, TxSender, is_retryable


class Receipt(dict):
    pass


class FakeEth:
    def __init__(self, failures=0, status=1, exc=None):
        self.failures, self.status, self.exc, self.sent = failures, status, exc, 0

    def get_transaction_count(self, addr, block):
        return 7

    def send_raw_transaction(self, raw):
        if self.failures > 0:
            self.failures -= 1
            raise self.exc or ReqConnectionError("down")
        self.sent += 1
        return b"\x01" * 32

    def wait_for_transaction_receipt(self, h, timeout=0, poll_latency=0):
        return Receipt(status=self.status, transactionHash=h, gasUsed=5)

    def get_transaction_receipt(self, h):
        raise KeyError("not found")


class FakeFn:
    def build_transaction(self, params):
        assert params["nonce"] == 7
        return {"to": "0x" + "00" * 20, "value": 0, "gas": 21000, "gasPrice": 1, "nonce": params["nonce"],
                "chainId": 31337, "data": b""}


def sender(eth, sleeps, **kw):
    w3 = type("W", (), {"eth": eth})()
    return TxSender(w3, Account.create(), retries=3, base_delay=1.0, sleep=sleeps.append, **kw)


def test_backoff_is_exponential_and_succeeds():
    sleeps = []
    s = sender(FakeEth(failures=2), sleeps)
    assert s.send(FakeFn())["gasUsed"] == 5
    assert sleeps == [1.0, 2.0]


def test_gives_up_after_retries():
    sleeps = []
    with pytest.raises(NetworkExhausted):
        sender(FakeEth(failures=99), sleeps).send(FakeFn())
    assert sleeps == [1.0, 2.0, 4.0]


def test_done_check_prevents_double_send():
    sleeps = []
    eth = FakeEth(failures=1)
    assert sender(eth, sleeps).send(FakeFn(), done=lambda: True) is None
    assert eth.sent == 0


def test_revert_status_is_not_retried():
    sleeps = []
    with pytest.raises(TxReverted):
        sender(FakeEth(status=0), sleeps).send(FakeFn())
    assert sleeps == []


def test_nonce_errors_are_retryable_but_logic_errors_are_not():
    assert is_retryable(ValueError({"code": -32000, "message": "Nonce too low"}))
    assert not is_retryable(ValueError("execution reverted"))


def test_hardhat_oracle_key_matches_signer_one():
    assert Account.from_key(C.HARDHAT_ORACLE_KEY).address == "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
    assert Account.from_key(C.HARDHAT_ADMIN_KEY).address == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def test_key_from_env_and_no_fallback_on_public_network(monkeypatch):
    chain = FakeChain()
    monkeypatch.delenv("ORACLE_PRIVATE_KEY", raising=False)
    assert signer.oracle_address(chain) == "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
    chain.dep = {"chainId": 11155111}
    with pytest.raises(signer.MissingKey):
        signer.oracle_account(chain)
    key = Account.create().key.hex()
    monkeypatch.setenv("ORACLE_PRIVATE_KEY", key)
    assert signer.oracle_account(chain).key.hex() == key
