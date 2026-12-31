"""One command for the demo: fresh demo database, three claims, start the app."""
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).parent
os.chdir(root)
os.environ.setdefault("SAKSHI_DATA", "data_sim")
os.environ["SAKSHI_DB"] = "demo.db"  # your own sakshi.db is not touched
os.environ["PYTHONPATH"] = str(root)
Path("demo.db").unlink(missing_ok=True)
subprocess.run([sys.executable, "scripts/seed_demo.py"], check=True)
subprocess.run([sys.executable, "-m", "uvicorn", "backend.main:app"])
