"""Start the local Codex tool process without opening a screen or device."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from noca_bridge.skydive import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "mcp"]
    sys.exit(main())
