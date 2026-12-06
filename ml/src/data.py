"""Loading of the processed dataset, temporal split and scaling."""
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler

from . import config as C


def split_name(step: int) -> str:
    if C.TRAIN_STEPS[0] <= step <= C.TRAIN_STEPS[1]:
        return "train"
    if C.VAL_STEPS[0] <= step <= C.VAL_STEPS[1]:
        return "val"
    if C.TEST_STEPS[0] <= step <= C.TEST_STEPS[1]:
        return "test"
    raise ValueError(f"step {step} is outside the split")


def feature_columns(nodes: pd.DataFrame) -> list:
    """Model features: 165 original + in/out degree. The time step is excluded."""
    return [c for c in nodes.columns if c.startswith("f")] + ["in_deg", "out_deg"]


def load_nodes() -> pd.DataFrame:
    path = C.CACHE_DIR / "nodes.parquet"
    if not path.exists():
        from .prepare import build
        build()
    return pd.read_parquet(path)


def load_edges() -> np.ndarray:
    """Edges as an (E, 2) array of row indices into the nodes table."""
    path = C.CACHE_DIR / "edges.npz"
    if not path.exists():
        from .prepare import build
        build()
    return np.load(path)["edges"]


def split_masks(nodes: pd.DataFrame) -> dict:
    s = nodes["step"].to_numpy()
    lab = nodes["label"].to_numpy() != C.LABEL_UNKNOWN
    return {
        "train": (s >= C.TRAIN_STEPS[0]) & (s <= C.TRAIN_STEPS[1]) & lab,
        "val": (s >= C.VAL_STEPS[0]) & (s <= C.VAL_STEPS[1]) & lab,
        "test": (s >= C.TEST_STEPS[0]) & (s <= C.TEST_STEPS[1]) & lab,
    }


def fit_scaler(X: np.ndarray, train_mask: np.ndarray) -> StandardScaler:
    """The scaler sees only labelled training rows."""
    return StandardScaler().fit(X[train_mask])


def get_matrix(nodes: pd.DataFrame) -> np.ndarray:
    return nodes[feature_columns(nodes)].to_numpy(dtype=np.float32)
