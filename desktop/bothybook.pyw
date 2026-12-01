"""Double-click in the source checkout to open the notes window with standard Python."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bothybook.desktop import main

if __name__ == "__main__":
    main()
