PROJECT: SAKSHI, a decision-support tool that helps an officer rebuild a flood-loss
compensation claim file from satellite data, neighbour statements and parcel data.
It is a hackathon prototype. Synthetic farmers only.

HARD RULES
- The tool NEVER outputs an approval, rejection, probability of approval or a single
  "truth score". Output is: checklist (present/missing/uncertain with reasons),
  an uncertainty list, and the cheapest next evidence. The officer decides.
- All people, parcels and attestations are SYNTHETIC and must be labelled SYNTHETIC.
- Rules and statistics decide evidence. AI is used only for transcribing speech.
- Every threshold lives in config.py. No magic numbers elsewhere.
- Corrections to a packet create a NEW version; never overwrite an old one.

STYLE
- Python 3.11, FastAPI, SQLite (sqlite3 module), pandas/numpy.
- Plain HTML/JS front end (MapLibre GL via CDN, Chart.js via CDN). No React, no build step.
- Beginner-friendly code: short functions, comments explaining WHY.
- Ask before adding a new dependency. Never hardcode secrets; use environment variables.
- After changing code, run `pytest` and tell me what you ran.