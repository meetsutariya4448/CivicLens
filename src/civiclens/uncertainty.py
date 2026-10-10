"""Paired creation-week cluster bootstrap with fixed cells and reference weights (SAP §6).

* Clusters are New York Monday-start creation weeks on the full calendar spine.
* One multiplicity matrix M (replicates × weeks) is shared by both groups, both
  primary contrasts and all metrics in a run, so contrasts are paired.
* Mature shortcut: week × group × stratum sufficient statistics (n, e7, e30,
  sum min(T,30)) multiplied by M give exact replicate cell totals. This is an
  identity for the mature cohort only and is validated against expanded rows
  (``expanded_replicate``) before use.
* Moving-block sensitivity: blocks of L consecutive *calendar* weeks (empty weeks
  stay in the spine), ceil(W/L) blocks, truncated to W weeks.
* Seed 2027 with named SeedSequence streams; draws never repeated until favorable.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from civiclens.compare import METRICS

STREAMS = ["development", "final", "block4", "append", "simulation", "fixtures"]


def rng_for(stream: str, seed: int = 2027) -> np.random.Generator:
    children = np.random.SeedSequence(seed).spawn(len(STREAMS))
    return np.random.default_rng(children[STREAMS.index(stream)])


def multiplicities_iid(rng: np.random.Generator, W: int, B: int) -> np.ndarray:
    idx = rng.integers(0, W, size=(B, W))
    M = np.zeros((B, W), dtype=np.int32)
    np.add.at(M, (np.repeat(np.arange(B), W), idx.ravel()), 1)
    return M


def multiplicities_block(rng: np.random.Generator, W: int, B: int, L: int = 4) -> np.ndarray:
    nb = math.ceil(W / L)
    starts = rng.integers(0, W - L + 1, size=(B, nb))
    seq = (starts[:, :, None] + np.arange(L)[None, None, :]).reshape(B, nb * L)[:, :W]
    M = np.zeros((B, W), dtype=np.int32)
    np.add.at(M, (np.repeat(np.arange(B), W), seq.ravel()), 1)
    return M


class SuffTensor:
    """Week-indexed sufficient statistics for a set of (group, stratum) cells."""

    def __init__(self, ss: pd.DataFrame, week_spine: list, cell_keys: list[str]):
        self.weeks = list(week_spine)
        widx = {w: i for i, w in enumerate(self.weeks)}
        cells = ss[cell_keys].drop_duplicates().sort_values(cell_keys).reset_index(drop=True)
        self.cells = cells
        cidx = {tuple(r): i for i, r in enumerate(cells.itertuples(index=False, name=None))}
        W, K = len(self.weeks), len(cells)
        self.X = np.zeros((4, W, K))
        wi = ss["created_week_start"].map(widx).to_numpy()
        if np.isnan(wi.astype(float)).any():
            raise ValueError("week outside spine")
        ci = np.array([cidx[tuple(r)] for r in ss[cell_keys].itertuples(index=False, name=None)])
        for j, col in enumerate(["n", "e7", "e30", "sum_t30_days"]):
            np.add.at(self.X[j], (wi.astype(int), ci), ss[col].to_numpy(float))

    def totals(self, M: np.ndarray) -> np.ndarray:
        """(4, B, K) replicate totals."""
        return np.einsum("bw,jwk->jbk", M.astype(float), self.X)

    def point(self) -> np.ndarray:
        return self.X.sum(axis=1)  # (4, K)


def metrics_from_totals(T: np.ndarray) -> dict[str, np.ndarray]:
    n, e7, e30, st = T
    with np.errstate(divide="ignore", invalid="ignore"):
        return {"F7": e7 / n, "F30": e30 / n, "RMST30": st / n, "n": n}


def contrast_replicates(tensor: SuffTensor, M: np.ndarray, weights: pd.DataFrame,
                        group_a: str, group_b: str) -> dict:
    """Raw and standardized replicate estimates + invalid-replicate mask."""
    cells = tensor.cells
    T = tensor.totals(M)
    out = {}
    # raw: sum over all strata of each group (all eligible requests in that group)
    for g in (group_a, group_b):
        mask = (cells["group_id"] == g).to_numpy()
        tg = T[:, :, mask].sum(axis=2)
        mg = metrics_from_totals(tg)
        for m in METRICS:
            out[("raw", g, m)] = mg[m]
    w = weights.set_index("stratum_id")["weight"]
    invalid = np.zeros(M.shape[0], dtype=bool)
    for g in (group_a, group_b):
        idx = []
        for sid in w.index:
            hit = np.nonzero(((cells["group_id"] == g) & (cells["stratum_id"] == sid)).to_numpy())[0]
            if hit.size != 1:
                raise ValueError(f"supported cell {sid} missing for {g}")
            idx.append(hit[0])
        idx = np.array(idx)
        mt = metrics_from_totals(T[:, :, idx])
        invalid |= (mt["n"] <= 0).any(axis=1)
        for m in METRICS:
            vals = mt[m] * w.to_numpy()[None, :]
            out[("std", g, m)] = vals.sum(axis=1)
    for kind in ("raw", "std"):
        for m in METRICS:
            out[(kind, "diff", m)] = out[(kind, group_a, m)] - out[(kind, group_b, m)]
    out["invalid"] = invalid
    return out


def percentile_interval(x: np.ndarray, level: float) -> tuple[float, float]:
    a = (1 - level) / 2
    return float(np.percentile(x, 100 * a)), float(np.percentile(x, 100 * (1 - a)))


def worst_case_interval(x: np.ndarray, invalid: np.ndarray, level: float) -> tuple[float, float]:
    """Invalid replicates placed alternately at -inf/+inf (frozen sensitivity)."""
    y = x.copy().astype(float)
    pos = np.nonzero(invalid)[0]
    y[pos[0::2]] = -np.inf
    y[pos[1::2]] = np.inf
    return percentile_interval(y, level)


def endpoint_mcse(x: np.ndarray, level: float, batches: int = 10) -> tuple[float, float]:
    parts = np.array_split(x, batches)
    ends = np.array([percentile_interval(p, level) for p in parts])
    return tuple(ends.std(axis=0, ddof=1) / np.sqrt(batches))


def summarize_interval(x: np.ndarray, invalid: np.ndarray, level: float, max_invalid_frac: float = 0.01) -> dict:
    B = x.size
    n_inv = int(invalid.sum())
    rec = {"draws": B, "invalid_replicates": n_inv, "invalid_fraction": n_inv / B, "level": level}
    if n_inv / B > max_invalid_frac:
        rec.update({"status": "withheld: invalid replicates > 1%", "lo": None, "hi": None})
        return rec
    lo, hi = percentile_interval(x[~invalid], level)
    rec.update({"status": "ok", "lo": lo, "hi": hi})
    if n_inv:
        wlo, whi = worst_case_interval(x, invalid, level)
        rec.update({"worst_case_lo": wlo, "worst_case_hi": whi})
    se_lo, se_hi = endpoint_mcse(x[~invalid], level)
    rec.update({"mcse_lo": se_lo, "mcse_hi": se_hi,
                "zero_within_2mcse_of_endpoint": bool(abs(lo) < 2 * se_lo or abs(hi) < 2 * se_hi)})
    return rec


def expanded_replicate(df: pd.DataFrame, weeks: list, m_row: np.ndarray) -> pd.DataFrame:
    """Materialize one bootstrap replicate as expanded request rows (validation path)."""
    mult = pd.Series(m_row, index=weeks)
    k = df["created_week_start"].map(mult).fillna(0).astype(int).to_numpy()
    return df.loc[df.index.repeat(k)].reset_index(drop=True)
