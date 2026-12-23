#!/usr/bin/env python3
"""Camelot Mashup Engine - portable desktop app (Tkinter).

Run with:  python app.py
Build a Windows exe with:  build_portable.ps1
"""
from __future__ import annotations

import json
import sys
import threading
import traceback
from pathlib import Path

import numpy as np

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - only on headless hosts
    tk = None

import camelot_mashup as cm
import config as cfgmod
import post_paths
from zero_export import export_for_zero, write_zero_wav

APP_NAME = "Camelot Mashup Engine"
VERSION = "1.0"
TAPE_CHOICES = ["clean"] + sorted(cm.TAPE_VARIANTS.keys())


class MashupApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"{APP_NAME} {VERSION}")
        self.root.geometry("900x700")
        self.songs = []
        self.last_mix = None
        self.last_inst = None
        self.last_plan = None
        self.busy = False
        self._build_ui()

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        pad = {"padx": 6, "pady": 4}
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)

        ttk.Label(top, text="Stems folder:").grid(row=0, column=0, sticky="w")
        self.root_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.root_var, width=70).grid(row=0, column=1, sticky="ew")
        ttk.Button(top, text="Browse…", command=self._pick_root).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Analyze", command=self._on_analyze).grid(row=0, column=3)

        ttk.Label(top, text="Output folder:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.out_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.out_var, width=70).grid(row=1, column=1, sticky="ew", pady=(4, 0))
        ttk.Button(top, text="Browse…", command=self._pick_out).grid(row=1, column=2, padx=4, pady=(4, 0))
        top.columnconfigure(1, weight=1)

        mid = ttk.Frame(self.root)
        mid.pack(fill="both", expand=True, **pad)
        cols = ("name", "bpm", "key", "source")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=6, selectmode="browse")
        for c, w in zip(cols, (340, 70, 70, 220)):
            self.tree.heading(c, text=c.title())
            self.tree.column(c, width=w)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        sel = ttk.Frame(self.root)
        sel.pack(fill="x", **pad)
        ttk.Label(sel, text="Vocal song:").grid(row=0, column=0, sticky="w")
        self.vocal_var = tk.StringVar()
        self.vocal_cb = ttk.Combobox(sel, textvariable=self.vocal_var, width=40, state="readonly")
        self.vocal_cb.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(sel, text="Instrumental song:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.inst_var = tk.StringVar()
        self.inst_cb = ttk.Combobox(sel, textvariable=self.inst_var, width=40, state="readonly")
        self.inst_cb.grid(row=0, column=3, sticky="w", padx=4)

        opts = ttk.LabelFrame(self.root, text="Options")
        opts.pack(fill="x", **pad)
        try:
            cfg = cfgmod.load_config()
        except cfgmod.ConfigError:
            cfg = dict(cfgmod.DEFAULTS)
        variant = cfg.get("default_variant", "warm_cassette")
        if variant not in TAPE_CHOICES:
            variant = "clean"
        self.stretch_var = tk.StringVar(value=str(cfg.get("max_stretch_pct", 25)))
        self.duck_var = tk.StringVar(value=str(cfg.get("duck_db", 2.8)))
        self.stem_mode_var = tk.StringVar(value="vocal_on_inst")
        self.nowarp_var = tk.BooleanVar(value=True)
        self.variant_var = tk.StringVar(value=variant)
        self.zero_var = tk.BooleanVar(value=True)
        self.zero_dir_var = tk.StringVar(value=str(cfg.get("zero_device_music_dir", "/media/usb0/ZeroMashups")))
        self.zero_playlist_var = tk.StringVar(value=str(cfg.get("zero_playlist", "Zero Mashups")))

        ttk.Label(opts, text="Max stretch %:").grid(row=0, column=0, sticky="w", padx=4)
        ttk.Entry(opts, textvariable=self.stretch_var, width=6).grid(row=0, column=1, sticky="w")
        ttk.Label(opts, text="Duck dB:").grid(row=0, column=2, sticky="w", padx=4)
        ttk.Entry(opts, textvariable=self.duck_var, width=6).grid(row=0, column=3, sticky="w")
        ttk.Label(opts, text="Stem mode:").grid(row=0, column=4, sticky="w", padx=4)
        ttk.Combobox(opts, textvariable=self.stem_mode_var, width=16, state="readonly",
                     values=list(cm.STEM_MODES)).grid(row=0, column=5, sticky="w")
        ttk.Checkbutton(opts, text="No bar warp", variable=self.nowarp_var).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(opts, text="Saturation variant:").grid(row=1, column=2, sticky="w", padx=4)
        ttk.Combobox(opts, textvariable=self.variant_var, width=16, state="readonly",
                     values=TAPE_CHOICES).grid(row=1, column=3, columnspan=2, sticky="w")
        ttk.Checkbutton(opts, text="Export Drift DJ Zero package", variable=self.zero_var).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(opts, text="Zero device music dir:").grid(row=2, column=2, sticky="w", padx=4)
        ttk.Entry(opts, textvariable=self.zero_dir_var, width=30).grid(row=2, column=3, columnspan=3, sticky="w")
        ttk.Label(opts, text="Zero playlist:").grid(row=3, column=0, sticky="w", padx=4)
        ttk.Entry(opts, textvariable=self.zero_playlist_var, width=30).grid(row=3, column=1, columnspan=2, sticky="w")

        btns = ttk.Frame(self.root)
        btns.pack(fill="x", **pad)
        self.render_btn = ttk.Button(btns, text="Render mashup", command=self._on_render)
        self.render_btn.pack(side="left")
        ttk.Button(btns, text="Open output folder", command=self._open_out).pack(side="left", padx=6)

        self.log = tk.Text(self.root, height=10, state="disabled")
        self.log.pack(fill="both", expand=True, **pad)

    # ------------------------------------------------------------ helpers
    def _log(self, msg: str):
        def _do():
            self.log.configure(state="normal")
            self.log.insert("end", str(msg) + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        self.root.after(0, _do)

    def _pick_root(self):
        d = filedialog.askdirectory(title="Select stems folder (one subfolder per song)")
        if d:
            self.root_var.set(d)

    def _pick_out(self):
        d = filedialog.askdirectory(title="Select output folder")
        if d:
            self.out_var.set(d)

    def _open_out(self):
        p = self.out_var.get().strip()
        if p:
            try:
                import os
                os.startfile(p)  # Windows
            except Exception:
                try:
                    import subprocess
                    subprocess.Popen(["xdg-open", p])
                except Exception:
                    pass

    def _on_select(self, _evt=None):
        sel = self.tree.selection()
        if not sel:
            return
        name = self.tree.item(sel[0], "values")[0]
        self.vocal_var.set(name)

    def _run_bg(self, fn, *args):
        if self.busy:
            return
        self.busy = True
        self.render_btn.configure(state="disabled")

        def wrapper():
            try:
                fn(*args)
            except Exception as e:
                self._log("ERROR: " + str(e))
                self._log(traceback.format_exc())
                self.root.after(0, lambda: messagebox.showerror("Error", str(e)))
            finally:
                self.busy = False
                self.root.after(0, lambda: self.render_btn.configure(state="normal"))

        threading.Thread(target=wrapper, daemon=True).start()

    # ------------------------------------------------------------ actions
    def _on_analyze(self):
        root = self.root_var.get().strip()
        if not root:
            messagebox.showinfo("Stems folder", "Choose a stems folder first.")
            return
        self._run_bg(self._analyze_worker, Path(root))

    def _analyze_worker(self, root: Path):
        self._log(f"Analyzing songs in {root} …")
        songs = cm.find_songs(root)
        if not songs:
            self._log("No song folders found (need vocals + no_vocals/other stems, or 4-stem Demucs).")
            return
        names = []
        for s in songs:
            try:
                a = cm.ensure_analysis(s, use_db=False)
            except Exception as e:
                self._log(f"  {s['name']}: analysis failed: {e}")
                continue
            names.append(s["name"])
            self._log(f"  {s['name']}: bpm={a.get('bpm')} ({a.get('bpm_source')}) "
                      f"key={a.get('key')} ({a.get('key_source')}) "
                      f"segments={len(a.get('vocal_segments') or [])} "
                      f"downbeats={len(a.get('downbeats') or [])}")
        self.songs = songs

        def update_ui():
            self.tree.delete(*self.tree.get_children())
            for s in songs:
                a = s.get("analysis") or {}
                self.tree.insert("", "end", values=(
                    s["name"], a.get("bpm"), a.get("key"),
                    f"{a.get('bpm_source')}/{a.get('key_source')}"))
            self.vocal_cb["values"] = names
            self.inst_cb["values"] = names
            if names:
                self.vocal_cb.set(names[0])
                self.inst_cb.set(names[1] if len(names) > 1 else names[0])
        self.root.after(0, update_ui)

    def _on_render(self):
        if not self.songs:
            messagebox.showinfo("Analyze first", "Click Analyze to load the stems folder first.")
            return
        out = self.out_var.get().strip()
        if not out:
            messagebox.showinfo("Output folder", "Choose an output folder first.")
            return
        vname, iname = self.vocal_var.get(), self.inst_var.get()
        if not vname or not iname:
            messagebox.showinfo("Songs", "Select a vocal song and an instrumental song.")
            return
        self._run_bg(self._render_worker, out, vname, iname)

    def _render_worker(self, out_dir: str, vname: str, iname: str):
        outdir = Path(out_dir)
        outdir.mkdir(parents=True, exist_ok=True)
        v = next(s for s in self.songs if s["name"] == vname)
        i = next(s for s in self.songs if s["name"] == iname)
        try:
            max_stretch = float(self.stretch_var.get())
            duck_db = float(self.duck_var.get())
        except ValueError:
            max_stretch, duck_db = 25.0, 2.8
        plan = cm.pair_plan(v["analysis"]["bpm"], v["analysis"]["key"],
                            i["analysis"]["bpm"], i["analysis"]["key"], max_stretch)
        if not plan:
            self._log("pair_plan rejected this pair (key/tempo incompatibility). "
                      "Increase max stretch % or pick another pair.")
            return
        self._log(f"Rendering {vname} x {iname}; plan={plan}")
        sc = cm.score_pair(v, i, plan, stem_mode=self.stem_mode_var.get(),
                           duck_db=duck_db, use_bar_warp=not self.nowarp_var.get())
        self._log(f"score total={sc['total']} vocab/inst={sc['voc_minus_inst_dB']} dB "
                  f"chordsim={sc['chord_prog_sim']} mode={sc['placement_mode']}")
        mix = np.asarray(sc["_mix"], dtype=np.float32)
        base = cm.sanitize(f"{v['title']}_x_{i['title']}")

        variant = self.variant_var.get()
        if variant != "clean":
            mix = cm.render_tape(mix, cm.SR, variant)
        post_file = (post_paths.clean_filename(base) if variant == "clean"
                     else post_paths.saturation_filename(base, variant))
        pk = float(np.max(np.abs(mix))) if len(mix) else 0.0
        if pk > 0:
            mix = (mix * (0.98 / pk)).astype(np.float32)
        title = f"{v['artist']} - {v['title']} x {i['artist']} - {i['title']}"

        if self.zero_var.get():
            zout = outdir / "zero_export"
            entry = export_for_zero(
                mix, cm.SR, i["analysis"], zout,
                title=title, artist=f"{v['artist']} x {i['artist']}",
                album="Zero Mashups", genre="Mashup", year=0,
                camelot=i["analysis"].get("key"), filename=post_file,
                device_music_dir=self.zero_dir_var.get().strip() or "/media/usb0/ZeroMashups",
                playlist_name=self.zero_playlist_var.get().strip() or "Zero Mashups",
            )
            self._log(f"Zero export -> {zout} (bpm={entry['bpm']} key={entry['camelot']} "
                      f"grid_start={entry['beat_grid_start_sample']}, "
                      f"resid_med={entry['grid_residual_median_ms']} ms)")
        else:
            import soundfile as sf
            dest = outdir / post_file
            sf.write(str(dest), mix, cm.SR)
            self._log(f"wrote {dest} "
                      f"[{post_paths.POST_PATH_CLEAN if variant == 'clean' else post_paths.POST_PATH_SATURATION}]")
        self._log("Done.")


def main():
    if tk is None:
        print("Tkinter is not available in this Python build.", file=sys.stderr)
        return 1
    root = tk.Tk()
    MashupApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
