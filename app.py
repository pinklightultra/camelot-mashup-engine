#!/usr/bin/env python3
"""Camelot Mashup Engine - portable desktop app (Tkinter).

Run with:  python app.py
Build a Windows exe with:  build_portable.ps1

Simple single-window layout:
  1. Stems folder + output folder + Analyze
  2. Vocal and instrumental song pickers
  3. Mix options: sliders for stretch and ducking, checkboxes for warp,
     sidecars and Zero export, clean vs saturation post-mix path
  4. Buttons: Render mashup (selected pair), Render top pairs (batch),
     Open output folder, Reset options
"""
from __future__ import annotations

import io
import json
import sys
import threading
import traceback
from contextlib import redirect_stdout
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


def load_gui_config() -> dict:
    try:
        return cfgmod.load_config()
    except cfgmod.ConfigError:
        return dict(cfgmod.DEFAULTS)


def gui_defaults(cfg: dict | None = None) -> dict:
    """Return the GUI option defaults derived from config."""
    if cfg is None:
        cfg = load_gui_config()
    variant = cfg.get("default_variant", "clean")
    if variant not in TAPE_CHOICES:
        variant = "clean"
    try:
        max_stretch = float(cfg.get("max_stretch_pct", 6.0))
    except (TypeError, ValueError):
        max_stretch = 6.0
    try:
        duck = float(cfg.get("duck_db", 2.8))
    except (TypeError, ValueError):
        duck = 2.8
    return {
        "max_stretch_pct": max_stretch,
        "duck_db": duck,
        "stem_mode": "vocal_on_inst",
        "bar_warp": False,
        "variant": variant,
        "zero_export": True,
        "write_sidecars": True,
        "top_pairs": 5,
        "zero_device_music_dir": str(cfg.get("zero_device_music_dir", "/media/usb0/ZeroMashups")),
        "zero_playlist": str(cfg.get("zero_playlist", "Zero Mashups")),
    }


def describe_post_path(variant: str) -> str:
    if not variant or variant == "clean":
        return "clean (no tape distortion)"
    return f"saturation: {variant}"


def batch_argv(root, out_dir, *, max_stretch_pct, duck_db, stem_mode, variant="clean",
               warp=False, top=5, write_sidecars=True, zero_export=True,
               device_dir="/media/usb0/ZeroMashups", playlist="Zero Mashups") -> list[str]:
    """Build the engine score command used by the GUI batch button."""
    outdir = Path(out_dir)
    args = ["score", str(root), "--no-db",
            "--max-stretch-pct", f"{float(max_stretch_pct):g}",
            "--duck-db", f"{float(duck_db):g}",
            "--stem-mode", str(stem_mode),
            "--top", str(max(1, int(top))),
            "--render-dir", str(outdir),
            "--variant", str(variant or "clean")]
    if write_sidecars:
        args.append("--write-sidecars")
    if not warp:
        args.append("--no-warp")
    args += ["--out", str(outdir / "scores.csv")]
    if zero_export:
        args += ["--zero-export-dir", str(outdir / "zero_export"),
                 "--zero-device-music-dir", device_dir,
                 "--zero-playlist", playlist]
    return args


class _LogStream(io.TextIOBase):
    """Redirect engine prints into the GUI log line by line."""

    def __init__(self, log):
        self.log = log
        self._buf = ""

    def write(self, s):
        s = str(s)
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                self.log(line)
        return len(s)

    def flush(self):
        if self._buf.strip():
            self.log(self._buf.strip())
            self._buf = ""


class MashupApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"{APP_NAME} {VERSION}")
        self.root.geometry("1020x820")
        self.root.minsize(900, 720)
        self.songs = []
        self.last_mix = None
        self.last_inst = None
        self.last_plan = None
        self.busy = False
        self._slider_labels = []
        self.cfg = load_gui_config()
        self._build_ui()
        self._apply_defaults(self.cfg)

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        pad = {"padx": 8, "pady": 5}

        header = ttk.Frame(self.root)
        header.pack(fill="x", **pad)
        ttk.Label(header, text=APP_NAME, font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(header, text="Combine a vocal stem with an instrumental by Camelot key and tempo. "
                               "Tape saturation is off by default; restoration runs separately on stems.",
                  foreground="#555555").pack(anchor="w")

        # 1. Stems and output
        files = ttk.LabelFrame(self.root, text="1. Stems and output folders")
        files.pack(fill="x", **pad)
        ttk.Label(files, text="Stems folder:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        self.root_var = tk.StringVar()
        ttk.Entry(files, textvariable=self.root_var, width=68).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(files, text="Browse", command=self._pick_root).grid(row=0, column=2, padx=4)
        self.analyze_btn = ttk.Button(files, text="Analyze", command=self._on_analyze)
        self.analyze_btn.grid(row=0, column=3, padx=4)
        ttk.Label(files, text="Output folder:").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        self.out_var = tk.StringVar()
        ttk.Entry(files, textvariable=self.out_var, width=68).grid(row=1, column=1, sticky="ew", padx=4)
        ttk.Button(files, text="Browse", command=self._pick_out).grid(row=1, column=2, padx=4)
        files.columnconfigure(1, weight=1)

        # 2. Songs
        sel = ttk.LabelFrame(self.root, text="2. Choose songs (one folder per song in the stems root)")
        sel.pack(fill="x", **pad)
        ttk.Label(sel, text="Vocal song:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        self.vocal_var = tk.StringVar()
        self.vocal_cb = ttk.Combobox(sel, textvariable=self.vocal_var, width=36, state="readonly")
        self.vocal_cb.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(sel, text="Instrumental song:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.inst_var = tk.StringVar()
        self.inst_cb = ttk.Combobox(sel, textvariable=self.inst_var, width=36, state="readonly")
        self.inst_cb.grid(row=0, column=3, sticky="w", padx=4)
        ttk.Button(sel, text="Swap", command=self._on_swap).grid(row=0, column=4, padx=6)

        # 3. Options: sliders + checkboxes
        opts = ttk.LabelFrame(self.root, text="3. Mix and export options")
        opts.pack(fill="x", **pad)
        opts.columnconfigure(0, weight=1)
        opts.columnconfigure(1, weight=1)

        left = ttk.Frame(opts)
        left.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        right = ttk.Frame(opts)
        right.grid(row=0, column=1, sticky="nsew", padx=4, pady=4)

        self.stretch_var = tk.DoubleVar(value=6.0)
        self._slider(left, "Max tempo stretch %", self.stretch_var, 0, 50,
                     lambda v: f"{round(float(v))}%",
                     "Pairs whose BPM differs by more than this are rejected. 6% is strict, 25% is loose.")
        self.duck_var = tk.DoubleVar(value=2.8)
        self._slider(left, "Vocal ducking depth (dB)", self.duck_var, 0, 12,
                     lambda v: f"{float(v):.1f} dB",
                     "Reduces the melodic 'other' stem while the vocal is active. 2.8 dB default; 0 disables.")
        self.top_var = tk.DoubleVar(value=5)
        self._slider(left, "Batch top pairs", self.top_var, 1, 20,
                     lambda v: f"{int(round(float(v)))} pair(s)",
                     "Used by Render top pairs. Single Render mashup uses only the selected pair.")

        ttk.Label(right, text="Stem mode").pack(anchor="w")
        self.stem_mode_var = tk.StringVar(value="vocal_on_inst")
        ttk.Combobox(right, textvariable=self.stem_mode_var, width=30, state="readonly",
                     values=list(cm.STEM_MODES)).pack(anchor="w", pady=(0, 6))

        ttk.Label(right, text="Post-mix path (clean = no tape distortion; saturation is opt-in)").pack(anchor="w")
        self.variant_var = tk.StringVar(value="clean")
        ttk.Combobox(right, textvariable=self.variant_var, width=30, state="readonly",
                     values=TAPE_CHOICES).pack(anchor="w", pady=(0, 6))

        self.warp_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(right, text="Bar-by-bar time warp for tempo mismatches",
                        variable=self.warp_var).pack(anchor="w")
        ttk.Label(right, text="Off avoids stretch artefacts; on can align drifting tempos.",
                  foreground="#555555").pack(anchor="w", padx=22, pady=(0, 4))

        self.sidecar_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(right, text="Write .analysis.json sidecars when analyzing",
                        variable=self.sidecar_var).pack(anchor="w")
        ttk.Label(right, text="Sidecars store BPM, key, triad rankings and drift warnings for reuse.",
                  foreground="#555555").pack(anchor="w", padx=22, pady=(0, 4))

        self.zero_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(right, text="Export Drift DJ Zero package",
                        variable=self.zero_var).pack(anchor="w")
        ttk.Label(right, text="Writes 44.1 kHz stereo WAV with ID3 tags, zero.db, rekordbox.xml and manifest.json.",
                  foreground="#555555").pack(anchor="w", padx=22, pady=(0, 4))

        zero_row = ttk.Frame(right)
        zero_row.pack(fill="x", pady=(2, 0))
        ttk.Label(zero_row, text="Zero folder:").grid(row=0, column=0, sticky="w")
        self.zero_dir_var = tk.StringVar(value="/media/usb0/ZeroMashups")
        ttk.Entry(zero_row, textvariable=self.zero_dir_var, width=28).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(zero_row, text="Playlist:").grid(row=1, column=0, sticky="w")
        self.zero_playlist_var = tk.StringVar(value="Zero Mashups")
        ttk.Entry(zero_row, textvariable=self.zero_playlist_var, width=28).grid(row=1, column=1, sticky="w", padx=4)

        # Actions and progress
        actions = ttk.Frame(self.root)
        actions.pack(fill="x", **pad)
        self.render_btn = ttk.Button(actions, text="Render mashup", command=self._on_render)
        self.render_btn.pack(side="left")
        self.batch_btn = ttk.Button(actions, text="Render top pairs (batch)", command=self._on_batch)
        self.batch_btn.pack(side="left", padx=6)
        ttk.Button(actions, text="Open output folder", command=self._open_out).pack(side="left", padx=6)
        ttk.Button(actions, text="Workflow builder", command=self._open_workflow_builder).pack(side="left", padx=6)
        ttk.Button(actions, text="Reset options", command=self._reset_options).pack(side="left", padx=6)
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=160)
        self.progress.pack(side="right", padx=4)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(actions, textvariable=self.status_var).pack(side="right", padx=6)

        log_frame = ttk.Frame(self.root)
        log_frame.pack(fill="both", expand=True, **pad)
        self.log = tk.Text(log_frame, height=12, state="disabled", wrap="word")
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.tree = None  # song table is optional; selection uses the two comboboxes

    def _slider(self, parent, title, var, frm, to, fmt, explain):
        box = ttk.Frame(parent)
        box.pack(fill="x", pady=4)
        top = ttk.Frame(box)
        top.pack(fill="x")
        ttk.Label(top, text=title).pack(side="left")
        val_lbl = ttk.Label(top, text=fmt(float(var.get())), foreground="#1f4e79")
        val_lbl.pack(side="right")

        def _changed(s):
            try:
                val_lbl.configure(text=fmt(float(s)))
            except Exception:
                pass

        scale = ttk.Scale(box, from_=frm, to=to, variable=var, command=_changed)
        scale.pack(fill="x")
        ttk.Label(box, text=explain, foreground="#555555", wraplength=440).pack(anchor="w")
        self._slider_labels.append((var, val_lbl, fmt))
        return scale

    def _apply_defaults(self, cfg: dict):
        d = gui_defaults(cfg)
        self.stretch_var.set(d["max_stretch_pct"])
        self.duck_var.set(d["duck_db"])
        self.stem_mode_var.set(d["stem_mode"])
        self.warp_var.set(d["bar_warp"])
        self.variant_var.set(d["variant"])
        self.zero_var.set(d["zero_export"])
        self.sidecar_var.set(d["write_sidecars"])
        self.top_var.set(d["top_pairs"])
        self.zero_dir_var.set(d["zero_device_music_dir"])
        self.zero_playlist_var.set(d["zero_playlist"])
        for var, lbl, fmt in self._slider_labels:
            try:
                lbl.configure(text=fmt(float(var.get())))
            except Exception:
                pass
        self.status_var.set("Ready.")

    def _reset_options(self):
        self._apply_defaults(load_gui_config())
        self._log("Options reset to defaults.")

    def _open_workflow_builder(self):
        try:
            import workflow_editor
            workflow_editor.open_in_parent(
                self.root, output_dir=self.out_var.get().strip() or "workflow_output")
        except Exception as e:
            messagebox.showerror("Workflow builder", str(e))

    # ------------------------------------------------------------ helpers
    def _log(self, msg: str):
        def _do():
            self.log.configure(state="normal")
            self.log.insert("end", str(msg) + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    def _pick_root(self):
        d = filedialog.askdirectory(title="Select stems folder (one subfolder per song)")
        if d:
            self.root_var.set(d)

    def _pick_out(self):
        d = filedialog.askdirectory(title="Select output folder")
        if d:
            self.out_var.set(d)
            if not self.root_var.get().strip():
                pass

    def _on_swap(self):
        v, i = self.vocal_var.get(), self.inst_var.get()
        self.vocal_var.set(i)
        self.inst_var.set(v)

    def _open_out(self):
        p = self.out_var.get().strip()
        if not p:
            messagebox.showinfo("Output folder", "Choose an output folder first.")
            return
        try:
            import os
            os.startfile(p)  # Windows
            return
        except Exception:
            pass
        try:
            import subprocess
            cmd = ["open", p] if sys.platform == "darwin" else ["xdg-open", p]
            subprocess.Popen(cmd)
        except Exception as e:
            messagebox.showinfo("Open output folder", f"Could not open {p}: {e}")

    def _run_bg(self, fn, *args):
        if self.busy:
            return
        self.busy = True
        for b in (self.render_btn, self.batch_btn, self.analyze_btn):
            b.configure(state="disabled")
        self.progress.start(12)
        self.status_var.set("Working...")

        def wrapper():
            err = None
            try:
                fn(*args)
            except Exception as e:
                err = e
                self._log("ERROR: " + str(e))
                self._log(traceback.format_exc())
            finally:
                self.busy = False
                def done():
                    self.progress.stop()
                    for b in (self.render_btn, self.batch_btn, self.analyze_btn):
                        b.configure(state="normal")
                    if err is not None:
                        self.status_var.set("Error")
                        messagebox.showerror("Error", str(err))
                    else:
                        self.status_var.set("Ready.")
                self.root.after(0, done)

        threading.Thread(target=wrapper, daemon=True).start()

    # ------------------------------------------------------------ actions
    def _on_analyze(self):
        root = self.root_var.get().strip()
        if not root:
            messagebox.showinfo("Stems folder", "Choose a stems folder first.")
            return
        if not Path(root).exists():
            messagebox.showerror("Stems folder", f"Folder not found: {root}")
            return
        self._run_bg(self._analyze_worker, Path(root), bool(self.sidecar_var.get()))

    def _analyze_worker(self, root: Path, write_sidecars: bool):
        self._log(f"Analyzing songs in {root} ...")
        songs = cm.find_songs(root)
        if not songs:
            self._log("No song folders found. Each song folder needs vocals plus drums/bass/other or no_vocals.")
            return
        names = []
        failed = 0
        for s in songs:
            try:
                a = cm.ensure_analysis(s, use_db=False, write_sidecar=write_sidecars)
            except Exception as e:
                failed += 1
                self._log(f"  {s['name']}: analysis failed: {e}")
                continue
            names.append(s["name"])
            self._log(f"  {s['name']}: bpm={a.get('bpm')} ({a.get('bpm_source')}) "
                      f"key={a.get('key')} ({a.get('key_source')}) "
                      f"segments={len(a.get('vocal_segments') or [])} "
                      f"downbeats={len(a.get('downbeats') or [])}"
                      f"{' DRIFT' if a.get('grid_drift_warning') else ''}")
        self.songs = [s for s in songs if s["name"] in names]

        def update_ui():
            self.vocal_cb["values"] = names
            self.inst_cb["values"] = names
            if names:
                self.vocal_cb.set(names[0])
                self.inst_cb.set(names[1] if len(names) > 1 else names[0])
            self._log(f"Analyzed {len(names)} song(s)." + (f" {failed} failed." if failed else ""))
        self.root.after(0, update_ui)

    def _selected_pair(self):
        if not self.songs:
            messagebox.showinfo("Analyze first", "Click Analyze to load the stems folder first.")
            return None
        vname, iname = self.vocal_var.get(), self.inst_var.get()
        if not vname or not iname:
            messagebox.showinfo("Songs", "Select a vocal song and an instrumental song.")
            return None
        if vname == iname:
            messagebox.showinfo("Songs", "Select two different songs, one vocal and one instrumental.")
            return None
        v = next((s for s in self.songs if s["name"] == vname), None)
        i = next((s for s in self.songs if s["name"] == iname), None)
        if v is None or i is None:
            messagebox.showinfo("Analyze first", "Click Analyze again after changing the stems folder.")
            return None
        return v, i

    def _on_render(self):
        pair = self._selected_pair()
        if not pair:
            return
        out = self.out_var.get().strip()
        if not out:
            messagebox.showinfo("Output folder", "Choose an output folder first.")
            return
        self._run_bg(self._render_worker, out, pair[0]["name"], pair[1]["name"])

    def _render_worker(self, out_dir: str, vname: str, iname: str):
        outdir = Path(out_dir)
        outdir.mkdir(parents=True, exist_ok=True)
        v = next(s for s in self.songs if s["name"] == vname)
        i = next(s for s in self.songs if s["name"] == iname)
        max_stretch = round(float(self.stretch_var.get()), 1)
        duck_db = round(float(self.duck_var.get()), 1)
        warp = bool(self.warp_var.get())
        stem_mode = self.stem_mode_var.get()
        variant = self.variant_var.get()
        self._log(f"Options: stretch<={max_stretch}% duck={duck_db} dB stem_mode={stem_mode} "
                  f"warp={warp} post_path={describe_post_path(variant)}")
        plan = cm.pair_plan(v["analysis"]["bpm"], v["analysis"]["key"],
                            i["analysis"]["bpm"], i["analysis"]["key"], max_stretch)
        if not plan:
            self._log("Pair rejected by key/tempo compatibility. Increase max stretch % or pick another pair.")
            return
        self._log(f"Rendering {vname} x {iname}; plan={plan}")
        sc = cm.score_pair(v, i, plan, stem_mode=stem_mode, duck_db=duck_db, use_bar_warp=warp)
        self._log(f"score total={sc['total']} voc_minus_inst={sc['voc_minus_inst_dB']} dB "
                  f"chordsim={sc['chord_prog_sim']} mode={sc['placement_mode']}")
        clean_mix = np.asarray(sc["_mix"], dtype=np.float32)
        mix = clean_mix.copy()
        base = cm.sanitize(f"{v['title']}_x_{i['title']}")
        if variant != "clean":
            mix = cm.render_tape(mix, cm.SR, variant)
        post_file = (post_paths.clean_filename(base) if variant == "clean"
                     else post_paths.saturation_filename(base, variant))
        pk = float(np.max(np.abs(mix))) if len(mix) else 0.0
        if pk > 0:
            mix = (mix * (0.98 / pk)).astype(np.float32)
        import soundfile as sf
        dest = outdir / post_file
        sf.write(str(dest), mix, cm.SR)
        post_label = post_paths.POST_PATH_CLEAN if variant == "clean" else post_paths.POST_PATH_SATURATION
        self._log(f"wrote {dest} [{post_label}]")

        if self.zero_var.get():
            zout = outdir / "zero_export"
            title = f"{v['artist']} - {v['title']} x {i['artist']} - {i['title']}"
            entry = export_for_zero(
                clean_mix, cm.SR, i["analysis"], zout,
                title=title, artist=f"{v['artist']} x {i['artist']}",
                album="Zero Mashups", genre="Mashup", year=0,
                camelot=i["analysis"].get("key"), filename=post_paths.clean_filename(base),
                device_music_dir=self.zero_dir_var.get().strip() or "/media/usb0/ZeroMashups",
                playlist_name=self.zero_playlist_var.get().strip() or "Zero Mashups",
            )
            self._log(f"Zero export (clean mix) -> {zout} (bpm={entry['bpm']} key={entry['camelot']} "
                      f"grid_start={entry['beat_grid_start_sample']}, "
                      f"resid_med={entry['grid_residual_median_ms']} ms)")
        self._log("Done.")

    def _on_batch(self):
        root = self.root_var.get().strip()
        if not root:
            messagebox.showinfo("Stems folder", "Choose a stems folder first.")
            return
        if not Path(root).exists():
            messagebox.showerror("Stems folder", f"Folder not found: {root}")
            return
        out = self.out_var.get().strip()
        if not out:
            messagebox.showinfo("Output folder", "Choose an output folder first.")
            return
        top = max(1, int(round(float(self.top_var.get()))))
        self._run_bg(self._batch_worker, root, out, top)

    def _batch_worker(self, root: str, out_dir: str, top: int):
        outdir = Path(out_dir)
        outdir.mkdir(parents=True, exist_ok=True)
        max_stretch = round(float(self.stretch_var.get()), 1)
        duck_db = round(float(self.duck_var.get()), 1)
        args = batch_argv(
            root, outdir,
            max_stretch_pct=max_stretch, duck_db=duck_db,
            stem_mode=self.stem_mode_var.get(), variant=self.variant_var.get(),
            warp=bool(self.warp_var.get()), top=top,
            write_sidecars=bool(self.sidecar_var.get()), zero_export=bool(self.zero_var.get()),
            device_dir=self.zero_dir_var.get().strip() or "/media/usb0/ZeroMashups",
            playlist=self.zero_playlist_var.get().strip() or "Zero Mashups")
        self._log("Batch: python cli.py " + " ".join(args))
        stream = _LogStream(self._log)
        with redirect_stdout(stream):
            rc = cm.main(args)
        stream.flush()
        if rc != 0:
            self._log(f"Batch finished with exit code {rc}.")
            return
        self._log(f"Batch done. Renders and manifest are in {outdir}.")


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
