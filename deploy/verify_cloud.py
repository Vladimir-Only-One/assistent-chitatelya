"""Run the read-only cloud check from a project checkout."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.cloud_verify import main

if __name__ == "__main__":
    main()
