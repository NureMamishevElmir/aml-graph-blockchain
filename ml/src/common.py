"""Shared helpers: metrics, threshold selection, GraphSAGE, hashing."""
import hashlib
import random

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import (average_precision_score, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)

from . import config as C


def set_seed(seed: int = C.SEED):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def metrics_at(y, p, thr) -> dict:
    pred = (p >= thr).astype(int)
    out = {
        "f1": float(f1_score(y, pred, zero_division=0)),
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "pr_auc": float(average_precision_score(y, p)),
    }
    out["roc_auc"] = float(roc_auc_score(y, p)) if len(np.unique(y)) > 1 else float("nan")
    return out


def choose_threshold(y, p, precision_target: float = C.PRECISION_TARGET):
    """Threshold on validation: among thresholds with precision >= target take the
    one with the highest F1 (equivalently recall); otherwise take the max-F1 threshold.
    Returns (threshold, reached_target)."""
    prec, rec, thr = precision_recall_curve(y, p)
    prec, rec = prec[:-1], rec[:-1]
    f1 = 2 * prec * rec / np.maximum(prec + rec, 1e-12)
    ok = prec >= precision_target
    if ok.any():
        i = np.where(ok)[0][np.argmax(f1[ok])]
        return float(thr[i]), True
    return float(thr[np.argmax(f1)]), False


# ---------------- GraphSAGE (pure torch, sparse mean aggregation) ----------------

def build_mean_adj(edges: np.ndarray, n: int) -> torch.Tensor:
    """Row-normalised symmetric adjacency: row i averages over the neighbours of i."""
    src = np.concatenate([edges[:, 0], edges[:, 1]])
    dst = np.concatenate([edges[:, 1], edges[:, 0]])
    key = np.unique(src.astype(np.int64) * n + dst)
    src, dst = key // n, key % n
    deg = np.bincount(src, minlength=n).astype(np.float32)
    val = 1.0 / deg[src]
    idx = torch.from_numpy(np.stack([src, dst])).long()
    return torch.sparse_coo_tensor(idx, torch.from_numpy(val), (n, n)).coalesce()


class SAGE(nn.Module):
    """Two GraphSAGE layers: h' = ReLU(W_self h + W_neigh mean_neighbours(h))."""

    def __init__(self, in_dim: int, hidden: int, dropout: float):
        super().__init__()
        self.s1, self.n1 = nn.Linear(in_dim, hidden), nn.Linear(in_dim, hidden, bias=False)
        self.s2, self.n2 = nn.Linear(hidden, hidden), nn.Linear(hidden, hidden, bias=False)
        self.out = nn.Linear(hidden, 2)
        self.drop = nn.Dropout(dropout)
        self.cfg = {"in_dim": in_dim, "hidden": hidden, "dropout": dropout}

    def forward(self, x, adj, ax=None):
        if ax is None:
            ax = torch.sparse.mm(adj, x)
        h = torch.relu(self.s1(x) + self.n1(ax))
        h = self.drop(h)
        h = torch.relu(self.s2(h) + self.n2(torch.sparse.mm(adj, h)))
        return self.out(self.drop(h))


def sage_proba(model, x, adj, ax=None) -> np.ndarray:
    model.eval()
    with torch.no_grad():
        return torch.softmax(model(x, adj, ax), dim=1)[:, 1].numpy()


def _target_view(adj_csr, ax_full, x, targets):
    """Restrict the 2-layer computation to what the target nodes need: layer-1 states are
    computed only for the targets and their neighbours (R1). Equivalent to the full graph."""
    import scipy.sparse as sp
    rows = adj_csr[targets]
    r1 = np.unique(np.concatenate([targets, rows.indices]))
    pos = -np.ones(adj_csr.shape[0], dtype=np.int64)
    pos[r1] = np.arange(len(r1))
    rows = sp.csr_matrix((rows.data, pos[rows.indices], rows.indptr), shape=(len(targets), len(r1))).tocoo()
    adj_t = torch.sparse_coo_tensor(np.stack([rows.row, rows.col]), rows.data.astype(np.float32),
                                    rows.shape).coalesce()
    return {"x": x[torch.from_numpy(r1)], "ax": ax_full[torch.from_numpy(r1)], "adj": adj_t,
            "self_pos": torch.from_numpy(pos[targets])}


def sage_forward_targets(model, v):
    h = model.drop(torch.relu(model.s1(v["x"]) + model.n1(v["ax"])))
    h2 = torch.relu(model.s2(h[v["self_pos"]]) + model.n2(torch.sparse.mm(v["adj"], h)))
    return model.out(model.drop(h2))


def train_sage(x, adj, y, masks, hidden, lr, dropout, epochs, patience=25, seed=C.SEED):
    """Training on the (whole) graph; the loss uses only labelled training nodes, early
    stopping uses validation PR-AUC. y has -1 for unlabelled nodes. Returns (model, curve)."""
    set_seed(seed)
    model = SAGE(x.shape[1], hidden, dropout)
    opt = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=1e-5)
    ax = torch.sparse.mm(adj, x)
    ind = adj.indices().numpy()
    import scipy.sparse as sp
    csr = sp.csr_matrix((adj.values().numpy(), (ind[0], ind[1])), shape=adj.shape)
    tr_idx, va_idx = np.where(masks["train"])[0], np.where(masks["val"])[0]
    vtr, vva = _target_view(csr, ax, x, tr_idx), _target_view(csr, ax, x, va_idx)
    ytr, yva = torch.from_numpy(y[tr_idx]).long(), torch.from_numpy(y[va_idx]).long()
    n_pos = int((ytr == 1).sum())
    w = torch.tensor([1.0, (len(ytr) - n_pos) / max(n_pos, 1)], dtype=torch.float32)
    loss_fn = nn.CrossEntropyLoss(weight=w)
    best, best_state, bad, curve = -1.0, None, 0, []
    for ep in range(1, epochs + 1):
        model.train()
        opt.zero_grad()
        loss = loss_fn(sage_forward_targets(model, vtr), ytr)
        loss.backward()
        opt.step()
        model.eval()
        with torch.no_grad():
            out = sage_forward_targets(model, vva)
            vloss = float(loss_fn(out, yva))
            pv = torch.softmax(out, 1)[:, 1].numpy()
        prauc = float(average_precision_score(yva.numpy(), pv))
        f1v = float(f1_score(yva.numpy(), (pv >= 0.5).astype(int), zero_division=0))
        curve.append({"epoch": ep, "train_loss": float(loss.detach()), "val_loss": vloss,
                      "val_pr_auc": prauc, "val_f1_at_0.5": f1v})
        if prauc > best:
            best, bad = prauc, 0
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
            if bad >= patience:
                break
    model.load_state_dict(best_state)
    return model, curve
