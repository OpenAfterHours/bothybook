import re
import tempfile
from pathlib import Path


NOTE_ID = re.compile(r"team-note-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}")


def write_complete(path: Path, text: str) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
