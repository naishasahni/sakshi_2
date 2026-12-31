"""Quick look: did P1/P2/P3 drop after the flood, compared with controls?
Run from the project root:  python scripts/quick_check.py data
"""
import sys, json
import numpy as np, pandas as pd

data = sys.argv[1] if len(sys.argv) > 1 else "data"
df = pd.read_csv(f"{data}/ndvi_timeseries.csv", parse_dates=["date"])
flood = pd.Timestamp(json.load(open(f"{data}/event.json"))["flood_date"])
POST = (7, 40)      # days after the flood (same as config.py)
YEARS = 3

def window_median(pid, a, b):
    m = (df.pid == pid) & (df.date >= a) & (df.date <= b)
    v = df.loc[m, "ndvi"].dropna()
    return (float(v.median()), len(v)) if len(v) else (np.nan, 0)

def delta(pid):
    a = flood + pd.Timedelta(days=POST[0]); b = flood + pd.Timedelta(days=POST[1])
    obs, n_obs = window_median(pid, a, b)
    exps = []
    for k in range(1, YEARS + 1):
        e, n = window_median(pid, a - pd.Timedelta(days=365 * k), b - pd.Timedelta(days=365 * k))
        if n:
            exps.append(e)
    exp = float(np.median(exps)) if exps else np.nan
    return obs, exp, obs - exp, n_obs, len(exps)

rows = [(pid,) + delta(pid) for pid in sorted(df.pid.unique())]
out = pd.DataFrame(rows, columns=["pid", "obs", "expected", "delta", "n_obs", "years_used"]).round(3)
print(out.to_string(index=False))
ctrl = out[out.pid.str.startswith("C")].delta.dropna()
print("\ncontrol median delta:", round(float(ctrl.median()), 3) if len(ctrl) else "n/a")
for p in ["P1", "P2", "P3"]:
    r = out[out.pid == p]
    if len(r) and len(ctrl) and not np.isnan(r.delta.iloc[0]):
        print(p, "D (rough, no confidence interval):", round(float(r.delta.iloc[0] - ctrl.median()), 3))
print("\nRule of thumb: D below about -0.10 suggests real loss; near 0 means no visible loss.")