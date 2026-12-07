"""Detector helpers (CONTEXT.md section 6, Agent 2)."""
import numpy as np
import pandas as pd


def robust_z(s: pd.Series, n: int = 60, *, floor: float = 1.0) -> pd.Series:
    """(x - rolling median) / (1.4826 * MAD) over the previous n windows."""
    past = s.shift(1).rolling(n, min_periods=10)
    med = past.median()
    mad = past.apply(lambda x: np.nanmedian(np.abs(x - np.nanmedian(x))), raw=True)
    return (s - med) / (1.4826 * mad + floor)


def consecutive(flags: pd.Series, k: int = 2) -> pd.Series:
    """True where the last k values of a boolean series are all True."""
    return flags.astype(int).rolling(k, min_periods=k).sum().eq(k)
