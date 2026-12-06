"""Builds the cached processed dataset: python -m ml.src.prepare (from the repo root)."""
import json
import time

import numpy as np
import pandas as pd

from . import config as C


def build() -> pd.DataFrame:
    feats = pd.read_csv(C.FEATURES_CSV, header=None)
    n_feat = feats.shape[1] - 2
    feats.columns = ["txId", "step"] + [f"f{i}" for i in range(n_feat)]
    cls = pd.read_csv(C.CLASSES_CSV, dtype={"class": str})
    edges = pd.read_csv(C.EDGES_CSV)

    lab_map = {"1": C.LABEL_ILLICIT, "2": C.LABEL_LICIT, "unknown": C.LABEL_UNKNOWN}
    cls["label"] = cls["class"].map(lab_map).astype("int8")
    nodes = feats.merge(cls[["txId", "label"]], on="txId", how="left", validate="1:1")
    assert nodes["label"].notna().all()
    nodes = nodes.sort_values(["step", "txId"]).reset_index(drop=True)
    nodes["label"] = nodes["label"].astype("int8")
    nodes["step"] = nodes["step"].astype("int16")

    idx = pd.Series(np.arange(len(nodes)), index=nodes["txId"].to_numpy())
    src = idx.reindex(edges["txId1"]).to_numpy()
    dst = idx.reindex(edges["txId2"]).to_numpy()
    ok = ~(np.isnan(src.astype(float)) | np.isnan(dst.astype(float)))
    src, dst = src[ok].astype(np.int64), dst[ok].astype(np.int64)
    nodes["in_deg"] = np.bincount(dst, minlength=len(nodes)).astype(np.float32)
    nodes["out_deg"] = np.bincount(src, minlength=len(nodes)).astype(np.float32)
    fcols = [c for c in nodes.columns if c.startswith("f")]
    nodes[fcols] = nodes[fcols].astype(np.float32)

    nodes.to_parquet(C.CACHE_DIR / "nodes.parquet", index=False)
    np.savez_compressed(C.CACHE_DIR / "edges.npz", edges=np.stack([src, dst], axis=1))
    return nodes


def main():
    t0 = time.time()
    nodes = build()
    edges = np.load(C.CACHE_DIR / "edges.npz")["edges"]
    from .data import split_masks
    masks = split_masks(nodes)
    summary = {
        "n_nodes": int(len(nodes)),
        "n_edges": int(len(edges)),
        "n_features_model": int(len([c for c in nodes.columns if c.startswith("f")]) + 2),
        "label_counts": {k: int(v) for k, v in
                         nodes["label"].map({1: "illicit", 0: "licit", -1: "unknown"}).value_counts().items()},
        "splits": {},
        "seed": C.SEED,
        "steps": {"train": C.TRAIN_STEPS, "val": C.VAL_STEPS, "test": C.TEST_STEPS},
    }
    for name, m in masks.items():
        y = nodes.loc[m, "label"]
        summary["splits"][name] = {
            "labelled": int(m.sum()), "illicit": int((y == 1).sum()), "licit": int((y == 0).sum()),
            "illicit_share": round(float((y == 1).mean()), 4),
            "step_min": int(nodes.loc[m, "step"].min()), "step_max": int(nodes.loc[m, "step"].max()),
        }
    (C.RESULTS_DIR / "data_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
