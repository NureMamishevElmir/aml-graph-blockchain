"""Tests of the experiment helpers, versioning and drift detection."""
import json

import numpy as np
import pandas as pd
import pytest

from ml.src import config as C
from ml.src import experiments as E
from ml.src import versioning as V
from ml.src.common import sha256_file


def test_psi_is_zero_for_same_distribution_and_large_for_shift():
    rng = np.random.RandomState(0)
    a = rng.randn(20000)
    assert V.psi(a, rng.randn(20000)) < 0.02
    assert V.psi(a, rng.randn(20000) + 1.5) > 0.5
    assert V.psi(a, a) == pytest.approx(0.0, abs=1e-9)


def test_psi_handles_constant_feature():
    assert V.psi(np.zeros(100), np.ones(100)) == 0.0


def test_static_attack_changes_only_selected_features():
    X = np.zeros((4, 6), dtype=np.float32)
    d = np.array([1, -1, 1, -1, 1, -1], dtype=np.float32)
    Xa = E.static_attack(X, np.array([1, 3]), 0.5, d)
    assert np.allclose(Xa[:, [0, 2, 4, 5]], 0) and np.allclose(Xa[:, 1], -0.5) and np.allclose(Xa[:, 3], -0.5)


def test_adaptive_attack_never_raises_score_and_respects_budget():
    rng = np.random.RandomState(1)
    w = rng.randn(8)
    pred = lambda Z: 1 / (1 + np.exp(-(Z @ w)))
    X = rng.randn(50, 8)
    feats = [0, 3, 5]
    Xa = E.adaptive_attack(pred, X, feats, 0.7)
    assert (pred(Xa) <= pred(X) + 1e-12).all()
    assert np.abs(Xa - X).max() <= 0.7 + 1e-9
    assert np.allclose(np.delete(Xa, feats, axis=1), np.delete(X, feats, axis=1))
    assert np.allclose(E.adaptive_attack(pred, X, feats, 0.0), X)


def test_adaptive_attack_checkpoints_are_prefixes():
    rng = np.random.RandomState(2)
    w = rng.randn(6)
    pred = lambda Z: 1 / (1 + np.exp(-(Z @ w)))
    X = rng.randn(20, 6)
    snaps = E.adaptive_attack(pred, X, [0, 1, 2, 3], 0.5, checkpoints=[2, 4])
    assert np.allclose(snaps[2], E.adaptive_attack(pred, X, [0, 1], 0.5))
    assert np.allclose(snaps[4], E.adaptive_attack(pred, X, [0, 1, 2, 3], 0.5))


@pytest.mark.data
def test_retrain_returns_hashed_version(tmp_path):
    e = V.retrain(20, seed=1, tag="t", register=False, out_dir=tmp_path, n_jobs=4)
    assert sha256_file(tmp_path / "lgbm_t.txt") == e["sha256"]
    assert e["train_steps"] == [1, 20] and 0 < e["threshold"] <= 1
    assert 0 <= e["metrics"]["f1"] <= 1 and e["f1_bp"] == int(round(e["metrics"]["f1"] * 10000))
    assert not (C.MODELS_DIR / "lgbm_t.txt").exists()


@pytest.mark.data
def test_registry_versions_hashes_match_and_v1_is_untouched():
    reg = json.loads(V.VERSIONS_JSON.read_text(encoding="utf-8"))
    assert {e["version"] for e in reg} >= {"v1", "v2"}
    for e in reg:
        assert sha256_file(C.ML_DIR / e["file"]) == e["sha256"]
        assert sha256_file(C.ML_DIR / e["scaler_file"]) == e["scaler_sha256"]
    main = {e["name"]: e for e in json.loads((C.MODELS_DIR / "registry.json").read_text(encoding="utf-8"))}
    v1 = next(e for e in reg if e["version"] == "v1")
    assert v1["sha256"] == main["lightgbm"]["sha256"]
    assert (C.MODELS_DIR / "lgbm_v2.txt").exists()


@pytest.mark.data
def test_detect_drift_output_format():
    r = V.detect_drift(45)
    assert set(r) == {"step", "share_psi", "share_ks", "alert", "top_features"}
    assert 0 <= r["share_psi"] <= 1 and isinstance(r["alert"], bool)
    assert V.detect_drift(45, share_thr=1.0)["alert"] is False


@pytest.mark.data
def test_significance_results_are_consistent():
    r = json.loads((C.RESULTS_DIR / "exp_significance.json").read_text(encoding="utf-8"))
    for pair in r["pairs"].values():
        for met in ("pr_auc", "f1"):
            assert 0 < pair[met]["p_bootstrap"] <= 1 and pair[met]["ci_low"] <= pair[met]["diff"] <= pair[met]["ci_high"]
    assert set(r["nfr"]) == {"NFR-01", "NFR-02"} and len(r["lgbm_seeds"]) >= 5


@pytest.mark.data
def test_threshold_study_recall_is_monotone():
    df = pd.read_csv(C.RESULTS_DIR / "exp_threshold.csv")
    for _, d in df.groupby("model"):
        assert (np.diff(d.sort_values("threshold").recall.to_numpy()) <= 1e-12).all()
        assert (np.diff(d.sort_values("threshold").cases_per_step_mean.to_numpy()) <= 1e-9).all()


@pytest.mark.data
def test_every_experiment_has_at_least_five_repeats():
    adv = pd.read_csv(C.RESULTS_DIR / "exp_adversarial.csv")
    assert adv.seed.nunique() >= 5
    rb = pd.read_csv(C.RESULTS_DIR / "exp_robustness.csv")
    assert rb[rb.level > 0].groupby(["experiment", "model", "level"]).repeat.nunique().min() >= 5
    ls = pd.read_csv(C.RESULTS_DIR / "exp_learning_size.csv")
    assert ls.groupby(["model", "fraction"]).repeat.nunique().min() >= 5
