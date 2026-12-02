"""KPA Creator window app (tkinter - included with Python on Windows and macOS)."""
from __future__ import annotations

import base64
from pathlib import Path

from . import __version__
from .editing import icons, media_files, replace_bank_with_file, set_icon_file, strings_to_text, text_to_strings
from .images import encode_png
from .kpa import KPAError, KPAFile
from .resources import language_name

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
except ImportError:  # pragma: no cover - depends on the Python install
    tk = None

KPA_TYPES = [("KidiZoom app packages", "*.kpa *.KPA"), ("All files", "*.*")]
IMAGE_TYPES = [("Pictures", "*.png *.PNG *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")]

HOW_TO_INSTALL = """How to put a KPA on the watch

1. Back up the watch first: connect it by USB and copy the whole
   VTE_DATA folder somewhere safe.
2. Installed apps live in  VTE_DATA\\LL\\APPS  on the watch drive.
3. Replace the app's .KPA there with your edited one.
   Keep the exact same file name - the watch finds apps by it.
4. Safely eject the watch, unplug it and open the app.

To undo, copy your backed-up .KPA back over it."""


def _photo(rgba: bytes, w: int, h: int, zoom: int = 1):
    img = tk.PhotoImage(data=base64.b64encode(encode_png(rgba, w, h)).decode("ascii"))
    return img.zoom(zoom) if zoom > 1 else img


class App:
    def __init__(self, root, path=None):
        self.root = root
        self.kpa: KPAFile | None = None
        self.path: Path | None = None
        self.dirty = False
        self._images = []  # keep PhotoImage objects alive

        root.title("KPA Creator")
        root.geometry("820x600")
        root.minsize(640, 480)
        self._build_menu()
        self._build_body()
        self._show_empty()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        if path:
            self.open(Path(path))

    # ------------------------------------------------------------ layout

    def _build_menu(self):
        menu = tk.Menu(self.root)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label="Open KPA…", accelerator="Ctrl+O", command=self.ask_open)
        file_menu.add_command(label="Save As…", accelerator="Ctrl+S", command=self.ask_save)
        file_menu.add_separator()
        file_menu.add_command(label="Export icons, photos and text…", command=self.export_all)
        file_menu.add_separator()
        file_menu.add_command(label="Quit", command=self.quit)
        menu.add_cascade(label="File", menu=file_menu)
        help_menu = tk.Menu(menu, tearoff=False)
        help_menu.add_command(label="How to install on the watch", command=lambda: messagebox.showinfo(
            "Install on the watch", HOW_TO_INSTALL, parent=self.root))
        help_menu.add_command(label="About", command=lambda: messagebox.showinfo(
            "About", f"KPA Creator {__version__}\n\nEdit VTech KidiZoom Smartwatch app packages.",
            parent=self.root))
        menu.add_cascade(label="Help", menu=help_menu)
        self.root.config(menu=menu)
        self.root.bind_all("<Control-o>", lambda e: self.ask_open())
        self.root.bind_all("<Control-s>", lambda e: self.ask_save())

    def _build_body(self):
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill="x")
        self.icon_label = ttk.Label(top)
        self.icon_label.pack(side="left", padx=(0, 12))
        info = ttk.Frame(top)
        info.pack(side="left", fill="x", expand=True)
        self.title_var = tk.StringVar()
        self.detail_var = tk.StringVar()
        ttk.Label(info, textvariable=self.title_var, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(info, textvariable=self.detail_var, justify="left").pack(anchor="w")
        buttons = ttk.Frame(top)
        buttons.pack(side="right")
        ttk.Button(buttons, text="Open KPA…", command=self.ask_open).pack(fill="x", pady=2)
        self.save_button = ttk.Button(buttons, text="Save As…", command=self.ask_save)
        self.save_button.pack(fill="x", pady=2)

        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self._build_app_tab()
        self._build_text_tab()
        self._build_photos_tab()
        self._build_banks_tab()

        self.status = tk.StringVar()
        ttk.Label(self.root, textvariable=self.status, relief="sunken", anchor="w",
                  padding=(6, 2)).pack(fill="x", side="bottom")

    def _build_app_tab(self):
        tab = ttk.Frame(self.tabs, padding=12)
        self.tabs.add(tab, text="App")
        ttk.Label(tab, text="Name on the watch menu:").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar()
        ttk.Entry(tab, textvariable=self.name_var, width=40).grid(row=0, column=1, sticky="we", padx=6)
        ttk.Button(tab, text="Rename", command=self.rename).grid(row=0, column=2)
        self.all_langs = tk.BooleanVar(value=True)
        ttk.Checkbutton(tab, text="Use this name for every language", variable=self.all_langs).grid(
            row=1, column=1, sticky="w", padx=6, pady=(2, 14))

        ttk.Label(tab, text="Launcher icon:").grid(row=2, column=0, sticky="nw")
        self.icon_row = ttk.Frame(tab)
        self.icon_row.grid(row=2, column=1, sticky="w", padx=6)
        icon_buttons = ttk.Frame(tab)
        icon_buttons.grid(row=2, column=2, sticky="n")
        ttk.Button(icon_buttons, text="Change icon…", command=self.change_icon).pack(fill="x", pady=2)
        ttk.Button(icon_buttons, text="Save icon…", command=self.save_icon).pack(fill="x", pady=2)
        ttk.Label(tab, foreground="#666", wraplength=520, justify="left", text=(
            "Pick any picture - it is resized automatically. Square pictures look best. "
            "Transparent areas stay transparent.")).grid(row=3, column=1, columnspan=2, sticky="w", padx=6, pady=8)
        tab.columnconfigure(1, weight=1)

    def _build_text_tab(self):
        tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(tab, text="Text")
        bar = ttk.Frame(tab)
        bar.pack(fill="x")
        ttk.Label(bar, text="Language:").pack(side="left")
        self.lang_var = tk.StringVar()
        self.lang_box = ttk.Combobox(bar, textvariable=self.lang_var, state="readonly", width=28)
        self.lang_box.pack(side="left", padx=6)
        self.lang_box.bind("<<ComboboxSelected>>", lambda e: self._fill_strings())
        ttk.Button(bar, text="Import .txt…", command=self.import_strings).pack(side="right")
        ttk.Button(bar, text="Export .txt…", command=self.export_strings).pack(side="right", padx=4)
        frame = ttk.Frame(tab)
        frame.pack(fill="both", expand=True, pady=6)
        self.string_tree = ttk.Treeview(frame, columns=("n", "text"), show="headings")
        self.string_tree.heading("n", text="#")
        self.string_tree.heading("text", text="Text (double-click to edit)")
        self.string_tree.column("n", width=50, stretch=False, anchor="e")
        self.string_tree.column("text", width=600)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.string_tree.yview)
        self.string_tree.configure(yscrollcommand=scroll.set)
        self.string_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.string_tree.bind("<Double-1>", lambda e: self.edit_string())
        self.string_tree.bind("<Return>", lambda e: self.edit_string())

    def _build_photos_tab(self):
        tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(tab, text="Photos")
        self.media_list = tk.Listbox(tab, height=10)
        self.media_list.pack(side="left", fill="both", expand=True)
        self.media_list.bind("<<ListboxSelect>>", lambda e: self._preview_media())
        side = ttk.Frame(tab)
        side.pack(side="right", fill="y", padx=8)
        ttk.Button(side, text="Save selected…", command=self.save_media).pack(fill="x", pady=2)
        self.media_preview = ttk.Label(side)
        self.media_preview.pack(pady=8)

    def _build_banks_tab(self):
        tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(tab, text="Advanced")
        ttk.Label(tab, foreground="#666", text=(
            "Decoded data banks inside the package. Replacing banks is for advanced users "
            "- a bad bank can stop the app from starting.")).pack(anchor="w")
        self.bank_tree = ttk.Treeview(tab, columns=("id", "table", "size", "contents"), show="headings")
        for col, label, width in (("id", "Bank", 80), ("table", "Table", 90),
                                  ("size", "Bytes", 100), ("contents", "Contents", 300)):
            self.bank_tree.heading(col, text=label)
            self.bank_tree.column(col, width=width, anchor="e" if col == "size" else "w")
        self.bank_tree.pack(fill="both", expand=True, pady=6)
        bar = ttk.Frame(tab)
        bar.pack(fill="x")
        ttk.Button(bar, text="Export bank…", command=self.export_bank).pack(side="left")
        ttk.Button(bar, text="Replace bank…", command=self.replace_bank).pack(side="left", padx=6)

    # ------------------------------------------------------------ state

    def _show_empty(self):
        self.title_var.set("No package open")
        self.detail_var.set("Open a .KPA app package from the watch's VTE_DATA\\LL\\APPS folder\n"
                            "or from the Learning Lodge download folder.")
        self.status.set(f"KPA Creator {__version__}")
        self.save_button.state(["disabled"])

    def _set_dirty(self, dirty=True):
        self.dirty = dirty
        name = self.path.name if self.path else "KPA Creator"
        self.root.title(("* " if dirty else "") + f"{name} - KPA Creator")

    def refresh(self):
        kpa = self.kpa
        if kpa is None:
            return self._show_empty()
        self._images.clear()
        self.save_button.state(["!disabled"])
        self.title_var.set(kpa.title or kpa.app_id or "(untitled)")
        checks = []
        checks.append("key verified" if kpa.key_verified else "KEY NOT VERIFIED - edits may not work")
        checks.append("checksum OK" if kpa.md5_ok else "checksum mismatch")
        self.detail_var.set(f"App ID {kpa.app_id}  ·  {kpa.product_code}\n"
                            f"{kpa.name}  ·  {len(kpa.raw):,} bytes  ·  " + ", ".join(checks))
        self.name_var.set(kpa.title)

        for child in self.icon_row.winfo_children():
            child.destroy()
        found = icons(kpa)
        big = max(found, key=lambda f: f[2], default=None)
        if big:
            photo = _photo(big[1], big[2], big[2])
            self._images.append(photo)
            self.icon_label.configure(image=photo)
        else:
            self.icon_label.configure(image="")
        for icon, art, size in sorted(found, key=lambda f: -f[2]):
            zoom = 2 if size <= 40 else 1
            photo = _photo(art, size, size, zoom)
            self._images.append(photo)
            box = ttk.Frame(self.icon_row)
            box.pack(side="left", padx=6)
            ttk.Label(box, image=photo).pack()
            ttk.Label(box, text=f"{size}×{size}").pack()

        self.lang_banks = kpa.language_banks()
        names = [f"{language_name(b.id)} ({b.name})" for b in self.lang_banks]
        self.lang_box.configure(values=names)
        if names and self.lang_var.get() not in names:
            self.lang_var.set(names[0])
        self._fill_strings()

        self.media = media_files(kpa)
        self.media_list.delete(0, "end")
        for name, data in self.media:
            self.media_list.insert("end", f"{name}  ({len(data):,} bytes)")
        self.media_preview.configure(image="")

        self.bank_tree.delete(*self.bank_tree.get_children())
        for i, bank in enumerate(kpa.banks):
            self.bank_tree.insert("", "end", iid=str(i), values=(
                bank.name, bank.table, f"{len(bank.data):,}", bank.describe() + (" (edited)" if bank.changed else "")))

    def _current_lang_bank(self):
        names = list(self.lang_box.cget("values"))
        if self.lang_var.get() in names:
            return self.lang_banks[names.index(self.lang_var.get())]
        return None

    def _fill_strings(self):
        self.string_tree.delete(*self.string_tree.get_children())
        bank = self._current_lang_bank()
        if bank is None:
            return
        for i, text in enumerate(self.kpa.strings(bank)):
            self.string_tree.insert("", "end", iid=str(i), values=(i, text))

    def _guard(self, func, *args) -> bool:
        """Run an edit; show any error in a dialog. True when it worked."""
        try:
            func(*args)
            return True
        except (KPAError, ValueError, OSError) as exc:
            messagebox.showerror("KPA Creator", str(exc), parent=self.root)
            return False

    # ------------------------------------------------------------ actions

    def ask_open(self):
        if not self._confirm_discard():
            return
        name = filedialog.askopenfilename(parent=self.root, title="Open KPA", filetypes=KPA_TYPES)
        if name:
            self.open(Path(name))

    def open(self, path: Path):
        self.status.set(f"Opening {path.name}…")
        self.root.update_idletasks()
        try:
            kpa = KPAFile.open(path)
        except (KPAError, ValueError, OSError) as exc:
            messagebox.showerror("KPA Creator", f"Could not open {path.name}:\n{exc}", parent=self.root)
            self.status.set("")
            return
        self.kpa, self.path = kpa, path
        self._set_dirty(False)
        self.refresh()
        self.status.set(f"Opened {path}")
        if not kpa.key_verified:
            messagebox.showwarning("KPA Creator", "This package opened, but its contents could not be "
                                   "recognised. Editing it may produce a broken app.", parent=self.root)

    def ask_save(self):
        if self.kpa is None:
            return
        name = filedialog.asksaveasfilename(
            parent=self.root, title="Save KPA", initialfile=self.path.name,
            defaultextension=".KPA", filetypes=KPA_TYPES)
        if not name:
            return
        out = Path(name)
        if out.name.upper() != self.path.name.upper() and not messagebox.askyesno(
                "File name", f"The watch finds apps by file name. To replace this app on the watch, "
                f"the file must be called {self.path.name}.\n\nSave as {out.name} anyway?", parent=self.root):
            return
        if self._guard(self.kpa.save, out):
            self._set_dirty(False)
            self.status.set(f"Saved {out}")
            messagebox.showinfo("Saved", f"Saved {out.name}.\n\n{HOW_TO_INSTALL}", parent=self.root)

    def rename(self):
        if self.kpa is None:
            return
        name = self.name_var.get().strip()
        if not name:
            return messagebox.showerror("KPA Creator", "The name cannot be empty.", parent=self.root)
        langs = None if self.all_langs.get() else [b.id for b in self.lang_banks[:1]]
        if self._guard(self.kpa.set_title, name, langs):
            self._set_dirty()
            self.refresh()
            self.status.set(f"Renamed to {name}")

    def change_icon(self):
        if self.kpa is None:
            return
        name = filedialog.askopenfilename(parent=self.root, title="Choose a picture", filetypes=IMAGE_TYPES)
        if name and self._guard(set_icon_file, self.kpa, name):
            self._set_dirty()
            self.refresh()
            self.status.set(f"Icon replaced with {Path(name).name}")

    def save_icon(self):
        found = icons(self.kpa) if self.kpa else []
        if not found:
            return
        icon, art, size = max(found, key=lambda f: f[2])
        name = filedialog.asksaveasfilename(parent=self.root, title="Save icon", defaultextension=".png",
                                            initialfile=f"{self.kpa.title or 'icon'}.png",
                                            filetypes=[("PNG", "*.png")])
        if name:
            Path(name).write_bytes(encode_png(art, size, size))
            self.status.set(f"Saved {name}")

    def edit_string(self):
        bank = self._current_lang_bank()
        selected = self.string_tree.selection()
        if bank is None or not selected:
            return
        index = int(selected[0])
        strings = self.kpa.strings(bank)
        new = simpledialog.askstring("Edit text", f"Text #{index}:", initialvalue=strings[index], parent=self.root)
        if new is None or new == strings[index]:
            return
        strings[index] = new
        if self._guard(self.kpa.set_strings, bank, strings):
            self._set_dirty()
            self.refresh()
            self.string_tree.selection_set(str(index))
            self.string_tree.see(str(index))

    def export_strings(self):
        bank = self._current_lang_bank()
        if bank is None:
            return
        name = filedialog.asksaveasfilename(parent=self.root, defaultextension=".txt",
                                            initialfile=f"{language_name(bank.id)}.txt",
                                            filetypes=[("Text", "*.txt")])
        if name:
            Path(name).write_text(strings_to_text(self.kpa.strings(bank)), encoding="utf-8")
            self.status.set(f"Saved {name}")

    def import_strings(self):
        bank = self._current_lang_bank()
        if bank is None:
            return
        name = filedialog.askopenfilename(parent=self.root, filetypes=[("Text", "*.txt"), ("All files", "*.*")])
        if not name:
            return
        strings = text_to_strings(Path(name).read_text(encoding="utf-8-sig"))
        if self._guard(self.kpa.set_strings, bank, strings):
            self._set_dirty()
            self.refresh()

    def _preview_media(self):
        sel = self.media_list.curselection()
        if not sel:
            return
        name, data = self.media[sel[0]]
        try:
            from PIL import Image, ImageTk  # optional
            import io
            im = Image.open(io.BytesIO(data))
            im.thumbnail((220, 220))
            photo = ImageTk.PhotoImage(im)
        except Exception:
            try:
                photo = tk.PhotoImage(data=base64.b64encode(data).decode("ascii")) if name.endswith(".png") else None
            except tk.TclError:
                photo = None
        if photo is None:
            self.media_preview.configure(image="", text="(no preview - save to view)")
        else:
            self._images.append(photo)
            self.media_preview.configure(image=photo, text="")

    def save_media(self):
        sel = self.media_list.curselection()
        if not sel:
            return
        name, data = self.media[sel[0]]
        out = filedialog.asksaveasfilename(parent=self.root, initialfile=name)
        if out:
            Path(out).write_bytes(data)
            self.status.set(f"Saved {out}")

    def export_all(self):
        if self.kpa is None:
            return
        folder = filedialog.askdirectory(parent=self.root, title="Export into folder")
        if not folder:
            return
        folder = Path(folder)
        count = 0
        for icon, art, size in icons(self.kpa):
            (folder / f"icon_{size}x{size}.png").write_bytes(encode_png(art, size, size))
            count += 1
        for name, data in self.media:
            (folder / name).write_bytes(data)
            count += 1
        for bank in self.lang_banks:
            (folder / f"strings {language_name(bank.id)}.txt").write_text(
                strings_to_text(self.kpa.strings(bank)), encoding="utf-8")
            count += 1
        self.status.set(f"Exported {count} files to {folder}")

    def _selected_bank(self):
        sel = self.bank_tree.selection()
        return self.kpa.banks[int(sel[0])] if sel and self.kpa else None

    def export_bank(self):
        bank = self._selected_bank()
        if bank is None:
            return
        name = filedialog.asksaveasfilename(parent=self.root, initialfile=f"bank_{bank.name}.bin")
        if name:
            Path(name).write_bytes(bank.data)
            self.status.set(f"Saved {name}")

    def replace_bank(self):
        bank = self._selected_bank()
        if bank is None:
            return
        name = filedialog.askopenfilename(parent=self.root, title=f"Replace bank {bank.name}")
        if not name or not messagebox.askyesno(
                "Replace bank", f"Replace bank {bank.name} ({bank.describe()}) with {Path(name).name}?",
                parent=self.root):
            return
        if self._guard(replace_bank_with_file, self.kpa, bank.id, Path(name).read_bytes()):
            self._set_dirty()
            self.refresh()

    def _confirm_discard(self) -> bool:
        return not self.dirty or messagebox.askyesno(
            "Unsaved changes", "You have unsaved changes. Discard them?", parent=self.root)

    def quit(self):
        if self._confirm_discard():
            self.root.destroy()


def run(path=None) -> int:
    if tk is None:
        print("The window app needs tkinter, which this Python does not include.\n"
              "Use the command line instead (python main.py --help), or install Python from python.org.")
        return 1
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except tk.TclError:
        pass
    App(root, path)
    root.mainloop()
    return 0
