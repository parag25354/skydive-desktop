"""Run the command using only the installed plugin and its Python environment."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from noca_bridge.skydive import main

if __name__ == "__main__":
    sys.exit(main())
