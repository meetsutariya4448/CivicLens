"""Compare a reproduced tree with the original: order-insensitive, tolerance-aware (doc 07: 1e-8 abs / 1e-6 rel)."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ABS_TOL, REL_TOL = 1e-8, 1e-6


def compare_csv(a: Path, b: Path) -> dict:
    if a.read_bytes() == b.read_bytes():
        return {"status": "byte-identical", "max_abs_diff": 0.0}
    x, y = pd.read_csv(a), pd.read_csv(b)
    if list(x.columns) != list(y.columns) or len(x) != len(y):
        return {"status": "FAIL: shape/columns differ"}
    keys = [c for c in x.columns if not pd.api.types.is_float_dtype(x[c])]
    x = x.sort_values(keys).reset_index(drop=True) if keys else x
    y = y.sort_values(keys).reset_index(drop=True) if keys else y
    worst = 0.0
    for c in x.columns:
        if pd.api.types.is_float_dtype(x[c]):
            u, v = x[c].to_numpy(float), y[c].to_numpy(float)
            if not np.array_equal(np.isnan(u), np.isnan(v)):
                return {"status": f"FAIL: NaN pattern differs in {c}"}
            m = ~np.isnan(u)
            if m.any():
                d = np.abs(u[m] - v[m])
                worst = max(worst, float(d.max()))
                if not np.all(d <= ABS_TOL + REL_TOL * np.abs(u[m])):
                    return {"status": f"FAIL: {c} beyond tolerance", "max_abs_diff": float(d.max())}
        elif not x[c].astype(str).equals(y[c].astype(str)):
            return {"status": f"FAIL: values differ in {c}"}
    return {"status": "equal within tolerance (row order normalized)" if worst else "equal (row order normalized)",
            "max_abs_diff": worst}


def compare_trees(orig: Path, repro: Path) -> pd.DataFrame:
    rows = []
    for sub in ("reports/tables", "dashboard/data"):
        for f in sorted((orig / sub).glob("*.csv")):
            if f.name == "reproduction_diff.csv":
                continue
            g = repro / sub / f.name
            rows.append({"file": f"{sub}/{f.name}", **(compare_csv(f, g) if g.exists() else {"status": "FAIL: missing"})})
    for f in sorted((orig / "reports/figures").glob("*.png")):
        g = repro / "reports/figures" / f.name
        same = g.exists() and hashlib.sha256(f.read_bytes()).digest() == hashlib.sha256(g.read_bytes()).digest()
        rows.append({"file": f"reports/figures/{f.name}", "status": "byte-identical" if same else "FAIL: figure differs"})
    ta = (orig / "dashboard/CivicLens.twb").read_text().replace(str(orig), "<ROOT>")
    tb = (repro / "dashboard/CivicLens.twb").read_text().replace(str(repro), "<ROOT>")
    rows.append({"file": "dashboard/CivicLens.twb", "status": "identical (path-normalized)" if ta == tb else "FAIL: differs"})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    df = compare_trees(Path(sys.argv[1]), Path(sys.argv[2]))
    print(df["status"].value_counts().to_string())
    print(df[~df["status"].str.startswith(("byte", "identical", "equal"))].to_string())
    df.to_csv(Path(sys.argv[1]) / "reports" / "tables" / "reproduction_diff.csv", index=False)
