import os
from pathlib import Path

from .files import write_complete


def settings_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".config"
    return Path(base) / "TeamMemory"


def remembered_folder() -> Path | None:
    try:
        value = (settings_dir() / "folder.txt").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return Path(value) if value else None


def remember_folder(folder: Path) -> None:
    settings_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    write_complete(settings_dir() / "folder.txt", str(folder))


def choose_folder() -> Path:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        selection = filedialog.askdirectory(
            parent=root, title="Choose the team folder for bothybook", mustexist=True
        )
    finally:
        root.destroy()
    if not selection:
        raise SystemExit("Folder selection cancelled.")
    folder = Path(selection)
    remember_folder(folder)
    return folder
