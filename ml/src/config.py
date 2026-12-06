"""Paths, seed and split bounds for the ML part of the AML project."""
from pathlib import Path

ML_DIR = Path(__file__).resolve().parents[1]
ROOT = ML_DIR.parent
DATA_DIR = ROOT / "data" / "elliptic"
CACHE_DIR = ML_DIR / "cache"
MODELS_DIR = ML_DIR / "models"
RESULTS_DIR = ML_DIR / "results"
FIGURES_DIR = ML_DIR / "figures"

FEATURES_CSV = DATA_DIR / "elliptic_txs_features.csv"
CLASSES_CSV = DATA_DIR / "elliptic_txs_classes.csv"
EDGES_CSV = DATA_DIR / "elliptic_txs_edgelist.csv"

SEED = 42

# Temporal split (inclusive bounds of time steps)
TRAIN_STEPS = (1, 29)
VAL_STEPS = (30, 34)
TEST_STEPS = (35, 49)
SHUTDOWN_STEP = 43  # dark-market shutdown

# Labels: 1 = illicit (positive), 0 = licit, -1 = unknown
LABEL_ILLICIT, LABEL_LICIT, LABEL_UNKNOWN = 1, 0, -1

PRECISION_TARGET = 0.8
N_BOOTSTRAP = 1000

for _d in (CACHE_DIR, MODELS_DIR, RESULTS_DIR, FIGURES_DIR):
    _d.mkdir(parents=True, exist_ok=True)
