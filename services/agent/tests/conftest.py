import sys
from pathlib import Path

# services/agent/tests/conftest.py -> repo root
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
