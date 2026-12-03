"""Fraud ML (FRD-01, BO-13): IsolationForest per company on payment features + a global gradient-boosting classifier trained on synthetic labelled data.
Models are trained on synthetic data at seed time and can be retrained from Back Office. Stored with joblib under backend/data/models/."""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, IsolationForest

from app.core.config import settings

log = logging.getLogger("etreasury.ml")
MODEL_DIR = settings.data_dir / "models"
FEATURES = ["log_amount", "amount_z", "hour", "weekday", "rail_idx", "payee_age_days", "intl", "device_age_days", "is_round", "new_payee", "session_risk"]
RAILS = ["book", "ach_credit", "ach_debit", "wire_domestic", "wire_intl", "instant", "check", "card"]
_cache: dict[str, Any] = {}


def feature_vector(amount: float, mean: float, std: float, hour: int, weekday: int, rail: str, payee_age_days: float, intl: bool, device_age_days: float, new_payee: bool,
                   session_risk: float = 0) -> list[float]:
    z = (math.log1p(amount) - mean) / (std or 1.0)
    return [math.log1p(amount), z, hour, weekday, RAILS.index(rail) if rail in RAILS else 0, min(payee_age_days, 3650), 1.0 if intl else 0.0, min(device_age_days, 3650),
            1.0 if amount >= 5000 and amount % 1000 == 0 else 0.0, 1.0 if new_payee else 0.0, session_risk]


def _path(name: str):  # noqa: ANN202
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    return MODEL_DIR / f"{name}.joblib"


def train_company(company_id: str, rows: list[list[float]], seed: int = 7) -> dict:
    """IsolationForest on this company's (synthetic or historical) payment features."""
    X = np.array(rows, dtype=float)
    if len(X) < 30:  # not enough history: pad with synthetic baseline
        rng = np.random.default_rng(seed)
        pad = np.column_stack([rng.normal(8, 1.2, 60), rng.normal(0, 1, 60), rng.integers(8, 18, 60), rng.integers(0, 5, 60), rng.integers(0, 5, 60), rng.uniform(30, 900, 60),
                               rng.binomial(1, 0.1, 60), rng.uniform(30, 800, 60), rng.binomial(1, 0.2, 60), rng.binomial(1, 0.05, 60), np.zeros(60)])
        X = np.vstack([X, pad]) if len(X) else pad
    model = IsolationForest(n_estimators=120, contamination=0.04, random_state=seed).fit(X)
    scores = -model.score_samples(X)  # higher = more anomalous
    meta = {"version": datetime.now(timezone.utc).strftime("%Y%m%d%H%M"), "trained_at": datetime.now(timezone.utc).isoformat(), "rows": int(len(X)),
            "score_mean": float(scores.mean()), "score_std": float(scores.std() or 1.0), "score_p95": float(np.percentile(scores, 95)), "score_p99": float(np.percentile(scores, 99))}
    joblib.dump({"model": model, "meta": meta}, _path(f"iso_{company_id}"))
    _cache[f"iso_{company_id}"] = {"model": model, "meta": meta}
    return meta


def train_global(seed: int = 11) -> dict:
    """Gradient boosting on synthetic labelled data (normal vs fraud-like patterns). New payees occur in normal data too,
    so a new payee alone is not a fraud signal; amount, timing, session risk and rail combinations are."""
    rng = np.random.default_rng(seed)
    n = 5000
    new_n = rng.binomial(1, 0.12, n)
    normal = np.column_stack([rng.normal(8.2, 1.4, n), rng.normal(0, 1.1, n), rng.integers(7, 19, n), rng.integers(0, 5, n), rng.integers(0, 5, n), np.where(new_n == 1, rng.uniform(0, 10, n), rng.uniform(20, 1500, n)),
                              rng.binomial(1, 0.08, n), rng.uniform(20, 1000, n), rng.binomial(1, 0.15, n), new_n, rng.uniform(0, 120, n)])
    m = 700
    new_f = rng.binomial(1, 0.8, m)
    fraud = np.column_stack([rng.normal(11.6, 1.2, m), rng.normal(2.6, 0.9, m), rng.choice([0, 1, 2, 3, 4, 22, 23, 10, 14], m), rng.integers(0, 7, m), rng.choice([3, 4, 5, 2], m), np.where(new_f == 1, rng.uniform(0, 6, m), rng.uniform(20, 800, m)),
                             rng.binomial(1, 0.6, m), rng.uniform(0, 400, m), rng.binomial(1, 0.7, m), new_f, rng.uniform(180, 900, m)])
    mix = rng.random(fraud.shape) < 0.35  # real fraud is only partly unusual: blend some features with normal behaviour so one odd feature never decides alone
    fraud = np.where(mix, normal[rng.integers(0, n, m)], fraud)
    X, y = np.vstack([normal, fraud]), np.array([0] * n + [1] * m)
    clf = GradientBoostingClassifier(n_estimators=80, max_depth=3, random_state=seed).fit(X, y)
    meta = {"version": datetime.now(timezone.utc).strftime("%Y%m%d%H%M"), "trained_at": datetime.now(timezone.utc).isoformat(), "rows": int(len(X)), "train_accuracy": float(clf.score(X, y)),
            "feature_importance": dict(zip(FEATURES, [round(float(v), 4) for v in clf.feature_importances_], strict=False))}
    joblib.dump({"model": clf, "meta": meta}, _path("gb_global"))
    _cache["gb_global"] = {"model": clf, "meta": meta}
    return meta


def _load(name: str) -> dict | None:
    if name in _cache:
        return _cache[name]
    p = _path(name)
    if p.exists():
        _cache[name] = joblib.load(p)
        return _cache[name]
    return None


def meta(name: str) -> dict | None:
    m = _load(name)
    return m["meta"] if m else None


def score(company_id: str, vec: list[float]) -> dict:
    """Returns {points 0-300, iso, gb, version}. Zero points if no model exists yet."""
    iso = _load(f"iso_{company_id}")
    gb = _load("gb_global")
    x = np.array([vec], dtype=float)
    iso_pts, gb_p = 0.0, 0.0
    ver = None
    if iso:
        raw = float(-iso["model"].score_samples(x)[0])
        m = iso["meta"]
        z = (raw - m["score_mean"]) / (m["score_std"] or 1.0)
        iso_pts = max(0.0, min(1.0, (z - 1.0) / 4.0)) * 300  # beyond ~1 sd above the training mean starts to count
        ver = m["version"]
    if gb:
        gb_p = float(gb["model"].predict_proba(x)[0][1])
    gb_pts = max(0.0, (gb_p - 0.5) / 0.5) * 300  # below 50% probability the classifier adds nothing
    points = int(max(iso_pts * 0.6, gb_pts))
    return {"points": points, "iso_points": int(iso_pts), "gb_probability": round(gb_p, 4), "version": ver or (gb["meta"]["version"] if gb else None)}


def drift(company_id: str, recent_vectors: list[list[float]]) -> dict:
    """Population stability style drift indicator on the model score distribution (BO-13)."""
    iso = _load(f"iso_{company_id}")
    if not iso or len(recent_vectors) < 20:
        return {"psi": None, "status": "insufficient data"}
    X = np.array(recent_vectors, dtype=float)
    raw = -iso["model"].score_samples(X)
    m = iso["meta"]
    edges = np.linspace(m["score_mean"] - 2 * m["score_std"], m["score_mean"] + 4 * m["score_std"], 7)
    exp_share = np.array([0.16, 0.34, 0.30, 0.12, 0.05, 0.03])
    exp_share = exp_share / exp_share.sum()
    act, _ = np.histogram(np.clip(raw, edges[0], edges[-1] - 1e-9), bins=edges)
    act_share = np.clip(act / max(len(raw), 1), 1e-4, None)
    psi = float(np.sum((act_share - exp_share) * np.log(act_share / exp_share)))
    return {"psi": round(psi, 4), "status": "stable" if psi < 0.1 else "watch" if psi < 0.25 else "drift"}


_ = timedelta, log
