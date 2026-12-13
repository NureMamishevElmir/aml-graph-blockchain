"""Tests of the data pipeline, models and scoring API. Run: python -m pytest ml/tests (repo root)."""
import numpy as np
import pytest
import torch

from ml.src import config as C
from ml.src import data as D
from ml.src import scoring as S
from ml.src.common import (build_mean_adj, choose_threshold, sha256_file, train_sage)


@pytest.fixture(scope="module")
def nodes():
    return D.load_nodes()


@pytest.fixture(scope="module")
def masks(nodes):
    return D.split_masks(nodes)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_split_has_no_temporal_leakage(nodes, masks):
    s = nodes["step"].to_numpy()
    assert s[masks["train"]].max() < s[masks["val"]].min()
    assert s[masks["val"]].max() < s[masks["test"]].min()
    assert s[masks["train"]].max() == C.TRAIN_STEPS[1] and s[masks["test"]].max() == C.TEST_STEPS[1]


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_splits_are_disjoint_and_labelled_only(nodes, masks):
    assert not (masks["train"] & masks["val"]).any() and not (masks["val"] & masks["test"]).any()
    for m in masks.values():
        assert (nodes["label"].to_numpy()[m] != C.LABEL_UNKNOWN).all()


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_features_exclude_time_step_and_include_degrees(nodes):
    cols = D.feature_columns(nodes)
    assert "step" not in cols and "txId" not in cols and "label" not in cols
    assert cols[-2:] == ["in_deg", "out_deg"] and len(cols) == 167


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_edges_stay_inside_one_time_step(nodes):
    e = D.load_edges()
    s = nodes["step"].to_numpy()
    assert (s[e[:, 0]] == s[e[:, 1]]).all()
    assert len(e) == 234355


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_scaler_is_fit_on_train_labelled_rows_only(nodes, masks):
    X = D.get_matrix(nodes)
    sc = D.fit_scaler(X, masks["train"])
    np.testing.assert_allclose(sc.mean_, X[masks["train"]].astype(np.float64).mean(0), rtol=1e-6, atol=1e-8)
    assert not np.allclose(sc.mean_, X.astype(np.float64).mean(0), rtol=1e-6, atol=1e-8)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_saved_scaler_matches_train_statistics(nodes, masks):
    import joblib
    sc = joblib.load(C.MODELS_DIR / "scaler.joblib")
    X = D.get_matrix(nodes)
    np.testing.assert_allclose(sc.mean_, X[masks["train"]].astype(np.float64).mean(0), rtol=1e-5, atol=1e-6)


def test_threshold_selection_respects_precision_target():
    rng = np.random.RandomState(0)
    y = np.r_[np.zeros(900), np.ones(100)].astype(int)
    p = np.r_[rng.beta(2, 6, 900), rng.beta(6, 2, 100)]
    thr, ok = choose_threshold(y, p, 0.8)
    pred = p >= thr
    assert ok and (pred & (y == 1)).sum() / pred.sum() >= 0.8
    thr2, ok2 = choose_threshold(y, rng.rand(1000), 0.99)
    assert not ok2


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_training_is_deterministic_for_same_seed(nodes, masks):
    import lightgbm as lgb
    from sklearn.linear_model import LogisticRegression
    X = D.get_matrix(nodes)
    Xs = D.fit_scaler(X, masks["train"]).transform(X).astype(np.float32)
    y = nodes["label"].to_numpy()
    tr = np.where(masks["train"])[0][:4000]
    a = LogisticRegression(C=1, class_weight="balanced", max_iter=500, random_state=C.SEED).fit(Xs[tr], y[tr])
    b = LogisticRegression(C=1, class_weight="balanced", max_iter=500, random_state=C.SEED).fit(Xs[tr], y[tr])
    np.testing.assert_array_equal(a.coef_, b.coef_)
    kw = dict(n_estimators=30, random_state=C.SEED, deterministic=True, force_row_wise=True, n_jobs=2, verbose=-1, colsample_bytree=0.8)
    p1 = lgb.LGBMClassifier(**kw).fit(Xs[tr], y[tr]).predict_proba(Xs[tr])
    p2 = lgb.LGBMClassifier(**kw).fit(Xs[tr], y[tr]).predict_proba(Xs[tr])
    np.testing.assert_array_equal(p1, p2)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_graphsage_training_is_deterministic(nodes, masks):
    sub = np.where(nodes["step"].to_numpy() <= 34)[0]
    X = D.get_matrix(nodes)[sub]
    Xs = torch.from_numpy(D.fit_scaler(X, masks["train"][sub]).transform(X).astype(np.float32))
    pos = -np.ones(len(nodes), dtype=np.int64); pos[sub] = np.arange(len(sub))
    e = D.load_edges(); keep = (pos[e[:, 0]] >= 0) & (pos[e[:, 1]] >= 0)
    adj = build_mean_adj(np.stack([pos[e[keep, 0]], pos[e[keep, 1]]], 1), len(sub))
    y = nodes["label"].to_numpy()[sub]
    m = {k: v[sub] for k, v in masks.items()}
    outs = []
    for _ in range(2):
        model, _ = train_sage(Xs, adj, y, m, 16, 0.01, 0.2, 4)
        model.eval()
        outs.append(model(Xs, adj).detach().numpy())
    np.testing.assert_allclose(outs[0], outs[1], rtol=0, atol=1e-6)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_registry_hashes_match_files():
    reg = S.load_registry()
    assert {e["name"] for e in reg} == {"lr", "lightgbm", "graphsage"}
    for e in reg:
        assert sha256_file(C.ML_DIR / e["file"]) == e["sha256"]
        assert sha256_file(C.ML_DIR / e["scaler_file"]) == e["scaler_sha256"]
        assert e["f1_bp"] == int(round(e["f1_test"] * 10000)) and e["seed"] == 42


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_tampered_hash_is_rejected():
    e = S.load_registry()[0]
    with pytest.raises(S.IntegrityError):
        S._verify(e["file"], "0" * 64)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_best_model_has_highest_test_f1():
    best = S.load_best_model()
    assert best["f1_test"] == max(e["f1_test"] for e in S.load_registry())
    assert best["model"] is not None


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_score_step_shape_and_probability_range(nodes):
    step = 40
    df = S.score_step(step)
    ids = nodes.loc[nodes["step"] == step, "txId"].to_numpy()
    assert list(df.columns) == ["txId", "prob"] and len(df) == len(ids)
    assert set(df["txId"]) == set(ids)
    assert df["prob"].between(0, 1).all() and df["prob"].notna().all()


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_graphsage_step_scores_equal_full_graph_scores(nodes):
    full = S.predict_all("graphsage")
    step = 36
    df = S.score_step(step, "graphsage").set_index("txId")["prob"]
    rows = np.where(nodes["step"].to_numpy() == step)[0]
    ref = full[rows]
    np.testing.assert_allclose(df.loc[nodes["txId"].to_numpy()[rows]].to_numpy(), ref, atol=1e-5)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_input_hash_is_stable_and_step_specific():
    h1, h2 = S.input_hash(40), S.input_hash(40)
    assert h1 == h2 and len(h1) == 64 and int(h1, 16) >= 0
    assert S.input_hash(41) != h1


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_explain_returns_sorted_top_k(nodes):
    tx = int(nodes.loc[nodes["step"] == 40, "txId"].iloc[0])
    ex = S.explain(tx, k=5)
    assert len(ex) == 5 and all({"feature", "value", "contribution"} <= set(r) for r in ex)
    mags = [abs(r["contribution"]) for r in ex]
    assert mags == sorted(mags, reverse=True)


@pytest.mark.data  # потрібні набір Elliptic і навчені моделі, яких немає в репозиторії
def test_neighbors_orders_are_nested(nodes):
    e = D.load_edges()
    deg = np.bincount(e.ravel(), minlength=len(nodes))
    row = int(np.where((deg >= 2) & (nodes["step"].to_numpy() == 40))[0][0])
    tx = int(nodes["txId"].iloc[row])
    n1, n2 = S.neighbors(tx, 1), S.neighbors(tx, 2)
    assert len(n1) >= 2 and set(n1["txId"]) <= set(n2["txId"]) and tx not in set(n2["txId"])
    assert n1["hop"].eq(1).all() and n2["prob"].between(0, 1).all()
