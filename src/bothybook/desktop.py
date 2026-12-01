"""The local notes window uses the standard library and Tk."""
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .notes import FolderNotes
from .settings import remember_folder, remembered_folder


class BothybookNotes:
    def __init__(self, window):
        self.window = window
        self.folder = None
        window.title("bothybook Notes")
        window.geometry("660x490")
        window.minsize(440, 370)
        main = ttk.Frame(window, padding=14)
        main.pack(fill="both", expand=True)
        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 10))
        self.choose = ttk.Button(top, text="Choose team folder…", command=self.choose_folder)
        self.choose.pack(side="right")
        self.location = ttk.Label(top, text="Select your synced team folder.", wraplength=350)
        self.location.pack(side="left", fill="x", expand=True)
        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill="both", expand=True)
        write = ttk.Frame(self.tabs, padding=12)
        search = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(write, text="Write a note")
        self.tabs.add(search, text="Find a note")

        ttk.Label(write, text="Title").pack(anchor="w")
        self.title = ttk.Entry(write)
        self.title.pack(fill="x", pady=(2, 8))
        ttk.Label(write, text="Note").pack(anchor="w")
        self.body = ScrolledText(write, height=5, wrap="word")
        self.body.pack(fill="both", expand=True, pady=(2, 8))
        self.publish = ttk.Button(write, text="Save to team folder", command=self.publish_note)
        self.publish.pack(anchor="e")
        self.publish.state(["disabled"])

        bar = ttk.Frame(search)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="Search").pack(side="left", padx=(0, 6))
        self.query = ttk.Entry(bar)
        self.query.pack(side="left", fill="x", expand=True)
        self.query.bind("<Return>", lambda event: self.refresh())
        ttk.Button(bar, text="Find / refresh", command=self.refresh).pack(side="right", padx=(6, 0))
        self.results = ScrolledText(search, height=8, wrap="word", state="disabled")
        self.results.pack(fill="both", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", self.on_tab_changed)
        self.status = ttk.Label(main, wraplength=550)
        self.status.pack(fill="x", pady=(8, 0))
        self.window.after_idle(self.start)

    def start(self):
        try:
            saved = remembered_folder()
            if saved and saved.is_dir():
                self.use_folder(saved)
                return
        except (OSError, UnicodeError) as error:
            self.status.configure(text=f"Could not read the saved folder. {error}")
        self.choose_folder()

    def choose_folder(self):
        selection = filedialog.askdirectory(
            parent=self.window, title="Choose your synced team folder", mustexist=True
        )
        if not selection:
            return
        folder = Path(selection)
        self.use_folder(folder)
        try:
            remember_folder(folder)
        except OSError as error:
            self.status.configure(text=f"Folder selected for this session. Could not remember it. {error}")

    def use_folder(self, folder):
        self.folder = folder
        self.location.configure(text=str(folder))
        self.choose.configure(text="Change folder…")
        self.publish.state(["!disabled"])
        self.status.configure(text="")
        self.on_tab_changed()

    def publish_note(self):
        title = self.title.get().strip()
        body = self.body.get("1.0", "end-1c").strip()
        if not title or not body:
            self.status.configure(text="Enter a title and a note before saving.")
            return
        try:
            FolderNotes(self.folder).publish(title, body)
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not save note", str(error), parent=self.window)
            return
        self.title.delete(0, "end")
        self.body.delete("1.0", "end")
        self.status.configure(text=f"Saved “{title}” in the team folder on this device.")
        self.title.focus_set()

    def on_tab_changed(self, event=None):
        if self.tabs.index("current") == 1:
            self.refresh()

    def refresh(self):
        if self.folder is None:
            self.status.configure(text="Choose a team folder to find notes.")
            return
        self.results.configure(state="normal")
        self.results.delete("1.0", "end")
        try:
            store = FolderNotes(self.folder)
            results = store.search(self.query.get(), limit=50)
            matches = [store.read(note["id"])["markdown"] for note in results["notes"]]
            skipped = results["unreadable_files_encountered"]
        except (OSError, UnicodeError, ValueError) as error:
            self.status.configure(text=f"Could not search the team folder. {error}")
        else:
            self.results.insert("1.0", "\n\n".join(note.rstrip() for note in matches))
            count = len(matches)
            label = "note" if count == 1 else "notes"
            status = f"{count} matching {label} on this device."
            if skipped:
                status += f" Files unavailable to read: {skipped}."
            self.status.configure(text=status)
        finally:
            self.results.configure(state="disabled")


def main():
    root = tk.Tk()
    BothybookNotes(root)
    root.mainloop()


if __name__ == "__main__":
    main()
