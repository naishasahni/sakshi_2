
"""Build data_sim/ : a SIMULATED loss scenario on top of the real data.
data/ is never modified.  Run from the project root:  python scripts/make_sim.py
"""
import json, shutil, os
import numpy as np, pandas as pd

SRC, DST = "data", "data_sim"
DROP = 0.35            # size of the injected NDVI drop right after the flood
DECAY_DAYS = 90        # the drop fades with this time constant
DAMAGED = {"P1": 0.85, "P3": 0.80}      # parcel -> scenario flooded_fraction

if os.path.exists(DST):
    shutil.rmtree(DST)
shutil.copytree(SRC, DST)

event = json.load(open(f"{DST}/event.json"))
flood = pd.Timestamp(event["flood_date"])

# 1) NDVI: subtract a decaying drop on/after the flood date, only for damaged parcels
df = pd.read_csv(f"{DST}/ndvi_timeseries.csv", parse_dates=["date"])
days = (df.date - flood).dt.days
hit = df.pid.isin(DAMAGED) & (days >= 0)
df.loc[hit, "ndvi"] = (df.loc[hit, "ndvi"] - DROP * np.exp(-days[hit] / DECAY_DAYS)).clip(lower=-0.2)
df.to_csv(f"{DST}/ndvi_timeseries.csv", index=False)

# 2) Flood stats: scenario values for the damaged parcels only (same columns as the contract)
fs = pd.read_csv(f"{DST}/flood_stats.csv")
for pid, frac in DAMAGED.items():
    m = fs.pid == pid
    fs.loc[m, "flooded_fraction"] = frac
    fs.loc[m, "vv_post"] = fs.loc[m, "vv_pre"] - 7.0
fs.to_csv(f"{DST}/flood_stats.csv", index=False)

# 3) Label everything SIMULATED
gj = json.load(open(f"{DST}/parcels.geojson"))
for f in gj["features"]:
    if f["properties"]["id"] in DAMAGED and "SIMULATED" not in f["properties"]["label"]:
        f["properties"]["label"] = f["properties"]["label"].replace("(SYNTHETIC)", "(SYNTHETIC, SIMULATED LOSS)")
json.dump(gj, open(f"{DST}/parcels.geojson", "w"), indent=1)

event["name"] = event["name"] + " (SIMULATED LOSS SCENARIO)"
event["synthetic_note"] = ("Parcels and farmers are SYNTHETIC. P1 and P3 NDVI drop and flood "
                           "fractions are SIMULATED; controls and P2 are real satellite data.")
json.dump(event, open(f"{DST}/event.json", "w"), indent=1)

open(f"{DST}/SIMULATED.md", "w").write(
    "# SIMULATED scenario\n\nThis folder is a copy of data/ where P1 and P3 have an injected NDVI "
    f"drop (size {DROP}, fading over {DECAY_DAYS} days after the flood date) and scenario flood "
    "fractions. Radar measured no flooding in data/. Everything else is real satellite data.\n"
    "Always show the word SIMULATED wherever this data is used.\n")
print("data_sim/ created. Damaged parcels:", ", ".join(DAMAGED))