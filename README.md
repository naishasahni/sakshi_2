# SAKSHI

**Flood-loss claim evidence review: a decision-support tool for officers.**
Incursion 2027, FH-3 "Final Hour: Space": *Disaster Compensation Claim Reconstruction Using Geospatial Evidence.*

> **SAKSHI never approves, rejects or scores a claim.** It shows what evidence is present, missing or uncertain, and what to collect next. **The authorised officer decides.**
> All farmers, parcels and statements are **SYNTHETIC**. No real personal or land-ownership data is used.

---

## The problem

When a flood destroys a crop, a farmer without papers (tenants, sharecroppers, lost records) often cannot show a claim. The officer has no quick way to tell a real loss from a normal harvest.

## What SAKSHI does

1. **Reads satellite evidence.** Sentinel-2 crop greenness (NDVI) and Sentinel-1 radar for the September 2025 floods near Majalgaon, Beed district, Maharashtra.
2. **Tests the damage.** For each claim parcel it compares post-flood greenness with (a) the same parcel's previous three seasons and (b) nearby parcels the radar shows were not flooded (a difference-in-differences design). A bootstrap confidence range comes with every result.
3. **Collects statements.** Neighbours and a village official answer a short phone-friendly form through a one-time link. Statements are signed.
4. **Builds a checklist.** Ten items, each *present*, *missing* or *uncertain*, with a plain reason, plus the **cheapest next evidence** to collect.
5. **Seals a packet.** A one-page PDF with a QR code. The verify page recomputes the hashes and signature, so any edit is caught. Corrections create a new linked version.

### The four signals
`supports_flood_loss` | `seasonal_pattern` | `inconclusive` | `low_confidence`

These describe the *evidence*. They are not decisions.

---

## SIMULATED data: read this

- **`data/` is real satellite data.** On it, the radar did **not** confirm flooding on the claim parcels, and SAKSHI says so (P1 is `seasonal_pattern`, P3 is `low_confidence` because it has only about 5 pure pixels).
- **`data_sim/` is a scenario.** It is a copy of `data/` where P1 and P3 have an **injected NDVI drop and scenario flood fractions**. Controls and P2 stay real. Use it to show how SAKSHI behaves when the evidence is strong. **Everything shown from `data_sim` is SIMULATED and must be presented that way.**
- **`data_fixture/`** is an entirely made-up dataset for tests.

| Data | Parcel | Signal |
|---|---|---|
| Real | P1 | `seasonal_pattern` (radar flooded fraction 0.00) |
| Real | P2 | `seasonal_pattern` |
| Real | P3 | `low_confidence` (about 5 pure pixels) |
| Simulated | P1 | `supports_flood_loss` (NDVI difference about -0.28, scenario flooded fraction 0.85) |

---

## Run locally

Needs **Python 3.11** (3.10 or newer).

```bash
git clone https://github.com/Sadhak-cmd/SAKSHI.git
cd SAKSHI
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
```

Start the app, then open **http://127.0.0.1:8000**:

```bash
SAKSHI_DATA=data_sim python -m uvicorn backend.main:app --reload   # simulated scenario
SAKSHI_DATA=data     python -m uvicorn backend.main:app --reload   # real data
```

(Windows PowerShell: `$env:SAKSHI_DATA="data_sim"; python -m uvicorn backend.main:app --reload`.)
Without `SAKSHI_DATA`, the app uses `data_fixture`. For QR codes that work on a phone, also set `BASE_URL` to your computer's address, for example `BASE_URL=http://192.168.1.10:8000`.

Run the tests:

```bash
pytest -q
```

Signing keys are created automatically in `keys/` on first use. They are demo keys for synthetic data and are git-ignored. **Never commit `keys/`, `.env` or `*.db` files.**

---

## Using the officer screen

1. **Pick a claim** (P1, P2, P3) at the top.
2. **Map:** use *Before*, *After* and *Flood extent* to switch satellite pictures. Claim parcels are coloured by signal. Blue outlines are control parcels.
3. **Chart:** shows the parcel's NDVI against its expected curve and the controls, with a line at the flood date. The box under it gives the signal, the difference, the confidence range and the reasons.
4. **Checklist:** ten rows, each present, missing or uncertain, with a reason.
5. **Next cheapest evidence:** what to collect next.
6. **Attestation:** create a one-time link (API: `POST /api/claims/{id}/attest-links`, or `/docs`), open `attest.html?token=...` on a phone, and submit the form.
7. **Generate packet:** seals a signed, versioned packet. **Open PDF** shows the one-page file with its QR code. **Verify** recomputes the hashes and signature. **(dev) Tamper** edits a stored packet so you can watch the verify page fail.

Interactive API docs: **http://127.0.0.1:8000/docs**.

---

## How it works

```
Earth Engine (Sentinel-2 NDVI, Sentinel-1 radar)  ->  pipeline/  ->  data/*.csv + images
data/ + parcels  ->  damage test (backend/analysis/damage.py)  ->  signal + confidence range
signal + statements  ->  10-item checklist + gap planner (backend/scoring.py)
checklist + evidence  ->  Merkle tree + Ed25519 signature  ->  packet PDF + QR  ->  verify page
```

### The damage test
`D = (NDVI observed on the parcel - NDVI expected on the parcel) - median over controls of (observed - expected)`

- *Expected* values come from the parcel's own previous three seasons for the same days.
- *Controls* are parcels the radar shows were not flooded.
- The confidence range comes from resampling dates and controls (not pixels).
- Extra checks: pre-flood difference must be near zero (timing), at least 10 pure pixels (after shrinking the polygon by 10 m), and a harvest-window flag.

### Trust layer
Canonical JSON, SHA-256, a Merkle tree (leaf prefix `0x00`, node prefix `0x01`), and Ed25519 signatures. Verify recomputes everything from the stored items.

### Settings
Every threshold lives in `config.py`:

```python
PRE_WINDOW_DAYS = (-30, -1)    POST_WINDOW_DAYS = (7, 40)    YEARS_BACK = 3
N_BOOT = 1000                  PRESENT_NDVI = 0.35           FLOOD_FRAC = 0.30
D_STRONG = -0.10               TIMING_TOL = 0.10             MIN_PURE_PIXELS = 10
```
They are starting values, not tuned for accuracy.

---

## Rebuilding the data (optional)

The cached data is already in the repo. To fetch it again you need a Google Earth Engine project:

```bash
export EE_PROJECT=your-cloud-project-id
python -c "import ee; ee.Authenticate()"
python pipeline/fetch_ndvi.py
PRE_START=2025-08-15 PRE_END=2025-09-14 POST_START=2025-09-23 POST_END=2025-10-12 ORBIT_PASS=DESCENDING python pipeline/fetch_flood.py
python pipeline/fetch_images.py
python scripts/make_sim.py              # rebuilds data_sim/
python scripts/check_data.py data       # data checker
```

---

## Honest limits

1. **Radar did not confirm the flood on our parcels.** The river flood receded between satellite passes, and only two Sentinel-1 passes cover the area in the window. Radar is also weak over standing crop. The real-data run reports this instead of hiding it.
2. **The loss shown for P1 and P3 in `data_sim` is simulated.**
3. **Monsoon cloud leaves few clear Sentinel-2 images** (2 to 5 per window), so only large drops (roughly 0.15 NDVI or more) can be detected.
4. **10 m pixels versus small plots.** P3 has about 5 pure pixels, so it is flagged low-confidence.
5. **NDVI cannot tell the cause of a drop.** Controls and past seasons reduce this but do not remove it.
6. **One flood event only.** Beed flooded in more than one wave (about 15 Sep and 19 to 22 Sep 2025), so the pre-flood window may be affected.
7. **Statements corroborate, they do not prove.** Collusion checks are basic.
8. **Checklist items 5 (parcel identity) and 8 (official countersignature) are not complete in this prototype.**
9. **No real labelled claim outcomes exist**, so there is no accuracy figure. We do not claim one.
10. **Demo keys and synthetic people only.**

---

## Project layout

```
backend/       FastAPI app, database, checklist, damage test (analysis/), trust layer (trust/), PDF packet
frontend/      officer screen (index.html), attestation form (attest.html), verify page (verify.html)
pipeline/      Earth Engine fetch scripts and the simulated-loss injector
scripts/       data checker, fixture and simulation builders, quick checks
data/          real satellite data (cached)
data_sim/      simulated-loss scenario (SIMULATED)
data_fixture/  made-up test data
tests/         pytest suite
config.py      all thresholds
```

## Data sources

Copernicus Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`) and Sentinel-1 (`COPERNICUS/S1_GRD`), JRC Global Surface Water, all through Google Earth Engine. Flood event context from published news reports (Down To Earth, The Wire, PTI/Deccan Chronicle), not verified against official records.

## Team

Team **dot**, Vishwakarma Institute of Technology, Pune.

## Demo numbers

Data: simulated scenario, synthetic claims.

| Claim | Parcel | Present | Uncertain | Missing |
|---|---|---|---|---|
| CLM-0001 | P1 | 9 | 1 | 0 |
| CLM-0002 | P2 | 4 | 2 | 4 |
| CLM-0003 | P3 | 5 | 3 | 2 |

| Claim preparation (one parcel, P1) | Average time |
|---|---|
| Manual, by hand | 1.7 hours (about 102 min) |
| With SAKSHI (2 tries) | 2 min 5 s |

Timed by our team. Satellite data was downloaded beforehand and is not part of the SAKSHI time.

## Quick demo

Run `python run_demo.py` and open http://127.0.0.1:8000
