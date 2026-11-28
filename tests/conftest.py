"""Make the scrapers importable; they live at the repo root as plain scripts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
