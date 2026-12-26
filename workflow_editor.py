#!/usr/bin/env python3
"""Visual workflow creator for Camelot Mashup Engine (Tkinter, ComfyUI-style).

Run:  python cli.py workflow editor [--file workflow.json] [--output-dir out]

Left: built-in presets filtered by category/subcategory.
Center: canvas with draggable step nodes connected in order.
Right: step parameter editor, add/remove/reorder steps. Multi-choice
parameters such as bounce_stems stems render as checkbox lists.
Bottom: input/output paths and Run or Dry run controls with log output.

The visual editor edits the same JSON workflow format that `cli.py workflow run`
executes. Built-in workflows live in workflows.BUILTIN_WORKFLOWS; custom
workflows can be saved as JSON files and loaded again.
"""
from __future__ import annotations

import copy
import json
import sys
import threading
import traceback
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - headless hosts
    tk = None

import config as cfgmod
import workflows


def new_workflow(name="Custom workflow", category="Single File Process",
                 subcategory="Analysis", input_kind="audio") -> dict:
    """Create a valid starter workflow with one sample step."""
    wf = {
        "id": workflows._safe_name(name),
        "version": workflows.WORKFLOW_VERSION,
        "name": name,
        "description": "Custom workflow created in the visual editor.",
        "category": category,
        "subcategory": subcategory,
        "input_kind": input_kind,
        "batch": category == "Batch Process",
        "steps": [],
    }
    add_step_to_workflow(wf, "full_stem_separation" if input_kind == "audio" else "analyze_stems")
    return wf


def unique_step_id(wf: dict, step_type: str) -> str:
    used = {s.get("id") for s in wf.get("steps", [])}
    base = step_type
    n = 2
    sid = base
    while sid in used:
        sid = f"{base}_{n}"
        n += 1
    return sid


def add_step_to_workflow(wf: dict, step_type: str) -> dict:
    if step_type not in workflows.STEP_TYPES:
        raise workflows.WorkflowError(f"unknown step type {step_type!r}")
    steps = wf.setdefault("steps", [])
    spec = workflows.STEP_TYPES[step_type]
    sid = unique_step_id(wf, step_type)
    params = {k: copy.deepcopy(v["default"]) for k, v in spec["params"].items()}
    steps.append({
        "id": sid, "type": step_type, "label": spec["label"], "params": params,
        "x": 40 + (len(steps) % 3) * 210, "y": 70 + (len(steps) // 3) * 120,
    })
    return steps[-1]


def remove_step_from_workflow(wf: dict, index: int):
    steps = wf.get("steps", [])
    if 0 <= index < len(steps):
        del steps[index]


def move_step_in_workflow(wf: dict, index: int, delta: int):
    steps = wf.get("steps", [])
    j = index + delta
    if 0 <= index < len(steps) and 0 <= j < len(steps):
        steps[index], steps[j] = steps[j], steps[index]


def step_summary(step: dict) -> str:
    spec = workflows.STEP_TYPES.get(step.get("type"), {})
    title = step.get("label") or spec.get("label") or step.get("type", "step")
    parts = []
    for k, v in (step.get("params") or {}).items():
        if v not in ("", None, False):
            sv = ",".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v)
            if len(sv) > 18:
                sv = sv[:16] + ".."
            parts.append(f"{k}={sv}")
    line = ", ".join(parts[:3]) + (" ..." if len(parts) > 3 else "")
    return f"{title}\n[{step.get('id')}] {step.get('type')}" + (f"\n{line}" if line else "")


def node_positions(wf: dict) -> dict:
    """Return {step_id: (x, y)} using stored positions or a sensible grid."""
    out = {}
    for i, s in enumerate(wf.get("steps", [])):
        x = s.get("x")
        y = s.get("y")
        if x is None or y is None:
            x = 40 + (i % 3) * 210
            y = 70 + (i // 3) * 120
        out[s["id"]] = (int(x), int(y))
    return out


class WorkflowEditorApp:
    NODE_W = 180
    NODE_H = 78

    def __init__(self, root, initial_file=None, output_dir="workflow_output"):
        self.root = root
        self.root.title("Camelot Mashup Engine - Workflow Builder")
        self.root.geometry("1240x820")
        self.root.minsize(1080, 720)
        self.workflow = new_workflow()
        self.selected = 0
        self._drag = None
        self._param_vars = {}
        self._param_widgets = []
        self._busy = False
        self.output_dir = str(output_dir)
        self._build_ui()
        if initial_file:
            try:
                self._load_workflow(workflows.get_workflow(str(initial_file)))
            except Exception as e:
                messagebox.showerror("Workflow", str(e))
        else:
            self._set_workflow(self.workflow)

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=8, pady=5)
        ttk.Label(top, text="Name:").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.name_var, width=34).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(top, text="Category:").grid(row=0, column=2, sticky="w", padx=(10, 0))
        self.category_var = tk.StringVar()
        ttk.Combobox(top, textvariable=self.category_var, values=workflows.CATEGORIES,
                     width=20, state="readonly").grid(row=0, column=3, padx=4)
        ttk.Label(top, text="Subcategory:").grid(row=0, column=4, sticky="w", padx=(10, 0))
        self.subcategory_var = tk.StringVar()
        ttk.Combobox(top, textvariable=self.subcategory_var, values=workflows.SUBCATEGORIES,
                     width=14, state="readonly").grid(row=0, column=5, padx=4)
        ttk.Label(top, text="Input:").grid(row=0, column=6, sticky="w", padx=(10, 0))
        self.input_kind_var = tk.StringVar()
        ttk.Combobox(top, textvariable=self.input_kind_var, values=["audio", "stems_root"],
                     width=11, state="readonly").grid(row=0, column=7, padx=4)
        ttk.Button(top, text="Load JSON", command=self._open_file).grid(row=0, column=8, padx=4)
        ttk.Button(top, text="Save JSON", command=self._save_file).grid(row=0, column=9, padx=4)

        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True, padx=8, pady=4)

        # Left: presets
        left = ttk.LabelFrame(body, text="Presets", width=230)
        left.pack(side="left", fill="y", padx=(0, 6))
        left.pack_propagate(False)
        ttk.Label(left, text="Category filter").pack(anchor="w", padx=4)
        self.filter_cat = tk.StringVar(value="All")
        ttk.Combobox(left, textvariable=self.filter_cat, state="readonly",
                     values=["All"] + workflows.CATEGORIES, width=24).pack(fill="x", padx=4)
        ttk.Label(left, text="Subcategory filter").pack(anchor="w", padx=4, pady=(4, 0))
        self.filter_sub = tk.StringVar(value="All")
        ttk.Combobox(left, textvariable=self.filter_sub, state="readonly",
                     values=["All"] + workflows.SUBCATEGORIES, width=24).pack(fill="x", padx=4)
        ttk.Button(left, text="Refresh list", command=self._refresh_presets).pack(fill="x", padx=4, pady=4)
        self.preset_list = tk.Listbox(left, height=22, exportselection=False)
        self.preset_list.pack(fill="both", expand=True, padx=4, pady=4)
        ttk.Button(left, text="Load preset", command=self._load_selected_preset).pack(fill="x", padx=4)
        ttk.Button(left, text="New workflow", command=self._new_workflow).pack(fill="x", padx=4, pady=(4, 0))

        # Center: canvas + run controls
        center = ttk.Frame(body)
        center.pack(side="left", fill="both", expand=True)
        canvas_frame = ttk.LabelFrame(center, text="Workflow graph (drag nodes to arrange)")
        canvas_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(canvas_frame, background="white", highlightthickness=1,
                                highlightbackground="#cccccc", height=430)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

        run_frame = ttk.LabelFrame(center, text="Run")
        run_frame.pack(fill="x", pady=(6, 0))
        ttk.Label(run_frame, text="Input path:").grid(row=0, column=0, sticky="w", padx=4)
        self.input_var = tk.StringVar()
        ttk.Entry(run_frame, textvariable=self.input_var, width=56).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(run_frame, text="Browse", command=self._pick_input).grid(row=0, column=2, padx=4)
        ttk.Label(run_frame, text="Output folder:").grid(row=1, column=0, sticky="w", padx=4)
        self.out_var = tk.StringVar(value=self.output_dir)
        ttk.Entry(run_frame, textvariable=self.out_var, width=56).grid(row=1, column=1, sticky="ew", padx=4)
        ttk.Button(run_frame, text="Browse", command=self._pick_output).grid(row=1, column=2, padx=4)
        btns = ttk.Frame(run_frame)
        btns.grid(row=0, column=3, rowspan=2, padx=6)
        self.run_btn = ttk.Button(btns, text="Run workflow", command=lambda: self._run(False))
        self.run_btn.pack(fill="x")
        self.dry_btn = ttk.Button(btns, text="Dry run", command=lambda: self._run(True))
        self.dry_btn.pack(fill="x", pady=(4, 0))
        run_frame.columnconfigure(1, weight=1)

        self.log = tk.Text(center, height=8, state="disabled")
        self.log.pack(fill="x", pady=(4, 0))

        # Right: step palette + selected step editor
        right = ttk.LabelFrame(body, text="Steps", width=330)
        right.pack(side="right", fill="y", padx=(6, 0))
        right.pack_propagate(False)
        pal = ttk.Frame(right)
        pal.pack(fill="x", padx=4, pady=4)
        ttk.Label(pal, text="Add step:").pack(side="left")
        self.add_type_var = tk.StringVar(value="analyze_stems")
        ttk.Combobox(pal, textvariable=self.add_type_var, values=list(workflows.STEP_TYPES),
                     state="readonly", width=20).pack(side="left", padx=4)
        ttk.Button(pal, text="Add", command=self._add_step).pack(side="left")
        self.step_list = tk.Listbox(right, height=7, exportselection=False)
        self.step_list.pack(fill="x", padx=4, pady=4)
        self.step_list.bind("<<ListboxSelect>>", self._on_step_list_select)
        order = ttk.Frame(right)
        order.pack(fill="x", padx=4)
        ttk.Button(order, text="Up", command=lambda: self._move_step(-1)).pack(side="left")
        ttk.Button(order, text="Down", command=lambda: self._move_step(1)).pack(side="left", padx=4)
        ttk.Button(order, text="Remove", command=self._remove_step).pack(side="left")
        self.editor = ttk.LabelFrame(right, text="Selected step parameters")
        self.editor.pack(fill="both", expand=True, padx=4, pady=4)
        self._refresh_presets()

    # ------------------------------------------------------------ workflow state
    def _set_workflow(self, wf):
        wf = copy.deepcopy(wf)
        wf.setdefault("id", workflows._safe_name(wf.get("name", "workflow")))
        wf.setdefault("name", wf["id"])
        wf.setdefault("description", "")
        wf.setdefault("category", "Single File Process")
        wf.setdefault("subcategory", "Analysis")
        wf.setdefault("input_kind", "audio")
        wf.setdefault("batch", wf["category"] == "Batch Process")
        wf.setdefault("steps", [])
        self.workflow = wf
        self.selected = 0 if wf["steps"] else -1
        self.name_var.set(wf["name"])
        self.category_var.set(wf["category"])
        self.subcategory_var.set(wf["subcategory"])
        self.input_kind_var.set(wf["input_kind"])
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _current_from_fields(self):
        self.workflow["name"] = self.name_var.get().strip() or "Custom workflow"
        self.workflow["id"] = workflows._safe_name(self.workflow["name"]).lower()
        self.workflow["category"] = self.category_var.get()
        self.workflow["subcategory"] = self.subcategory_var.get()
        self.workflow["input_kind"] = self.input_kind_var.get()
        self.workflow["batch"] = self.workflow["category"] == "Batch Process"
        return copy.deepcopy(self.workflow)

    def _refresh_presets(self):
        self.preset_list.delete(0, "end")
        self._preset_ids = []
        cat = self.filter_cat.get()
        sub = self.filter_sub.get()
        for wf in workflows.list_workflows(None if cat == "All" else cat,
                                           None if sub == "All" else sub):
            self._preset_ids.append(wf["id"])
            self.preset_list.insert("end", f"{wf['id']}  ({wf['category']} / {wf['subcategory']})")

    def _refresh_step_list(self):
        self.step_list.delete(0, "end")
        for i, s in enumerate(self.workflow.get("steps", [])):
            mark = "*" if i == self.selected else " "
            self.step_list.insert("end", f"{i + 1}{mark} [{s['id']}] {s['label']}")
        if 0 <= self.selected < len(self.workflow.get("steps", [])):
            self.step_list.selection_clear(0, "end")
            self.step_list.selection_set(self.selected)

    def _log(self, msg):
        def _do():
            self.log.configure(state="normal")
            self.log.insert("end", str(msg) + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    # ------------------------------------------------------------ canvas
    def _redraw(self):
        c = self.canvas
        c.delete("all")
        w = max(600, c.winfo_width() if c.winfo_width() > 10 else 760)
        h = max(400, c.winfo_height() if c.winfo_height() > 10 else 430)
        for x in range(0, w, 25):
            c.create_line(x, 0, x, h, fill="#f2f2f2")
        for y in range(0, h, 25):
            c.create_line(0, y, w, y, fill="#f2f2f2")
        steps = self.workflow.get("steps", [])
        pos = node_positions(self.workflow)
        # arrows follow step order
        for a, b in zip(steps, steps[1:]):
            x1, y1 = pos[a["id"]]
            x2, y2 = pos[b["id"]]
            c.create_line(x1 + self.NODE_W, y1 + self.NODE_H // 2,
                          x2, y2 + self.NODE_H // 2, arrow="last", width=2, fill="#557799")
        for i, s in enumerate(steps):
            x, y = pos[s["id"]]
            selected = i == self.selected
            fill = "#ffe699" if selected else "#e8f1fb"
            outline = "#1f4e79" if selected else "#7f9db9"
            c.create_rectangle(x, y, x + self.NODE_W, y + self.NODE_H,
                               fill=fill, outline=outline, width=2, tags=(f"node:{s['id']}", "node"))
            c.create_text(x + 8, y + 12, anchor="w", text=step_summary(s),
                          font=("Segoe UI", 8), width=self.NODE_W - 16,
                          tags=(f"node:{s['id']}", "node"))

    def _hit_node(self, x, y):
        steps = self.workflow.get("steps", [])
        pos = node_positions(self.workflow)
        for i in range(len(steps) - 1, -1, -1):
            sid = steps[i]["id"]
            nx, ny = pos[sid]
            if nx <= x <= nx + self.NODE_W and ny <= y <= ny + self.NODE_H:
                return i, sid, nx, ny
        return None

    def _on_canvas_press(self, event):
        hit = self._hit_node(event.x, event.y)
        if not hit:
            return
        i, sid, nx, ny = hit
        self.selected = i
        self._drag = {"idx": i, "id": sid, "dx": event.x - nx, "dy": event.y - ny}
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _on_canvas_drag(self, event):
        if not self._drag:
            return
        s = self.workflow["steps"][self._drag["idx"]]
        s["x"] = max(0, int(event.x - self._drag["dx"]))
        s["y"] = max(0, int(event.y - self._drag["dy"]))
        self._redraw()

    def _on_canvas_release(self, _event):
        self._drag = None

    # ------------------------------------------------------------ step editing
    def _on_step_list_select(self, _event=None):
        sel = self.step_list.curselection()
        if not sel:
            return
        self.selected = int(sel[0])
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _add_step(self):
        stype = self.add_type_var.get()
        try:
            s = add_step_to_workflow(self.workflow, stype)
        except Exception as e:
            messagebox.showerror("Add step", str(e))
            return
        self.selected = len(self.workflow["steps"]) - 1
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _remove_step(self):
        if not (0 <= self.selected < len(self.workflow.get("steps", []))):
            return
        remove_step_from_workflow(self.workflow, self.selected)
        self.selected = min(self.selected, len(self.workflow.get("steps", [])) - 1)
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _move_step(self, delta):
        if not (0 <= self.selected < len(self.workflow.get("steps", []))):
            return
        j = self.selected + delta
        if not (0 <= j < len(self.workflow.get("steps", []))):
            return
        move_step_in_workflow(self.workflow, self.selected, delta)
        self.selected = j
        self._refresh_step_list()
        self._build_param_editor()
        self._redraw()

    def _build_param_editor(self):
        for w in self._param_widgets:
            try:
                w.destroy()
            except Exception:
                pass
        self._param_widgets = []
        self._param_vars = {}
        steps = self.workflow.get("steps", [])
        if not (0 <= self.selected < len(steps)):
            lbl = ttk.Label(self.editor, text="Select a step to edit its parameters.\n"
                                              "Use Add step above to append one.")
            lbl.pack(anchor="w", padx=6, pady=6)
            self._param_widgets.append(lbl)
            return
        s = steps[self.selected]
        spec = workflows.STEP_TYPES.get(s["type"], {})
        top = ttk.Frame(self.editor)
        top.pack(fill="x", padx=4, pady=2)
        self._param_widgets.append(top)
        ttk.Label(top, text=f"{spec.get('label', s['type'])} ({s['type']})",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        desc = ttk.Label(top, text=spec.get("description", ""), wraplength=300, foreground="#555555")
        desc.pack(anchor="w")
        for pname, pspec in spec.get("params", {}).items():
            row = ttk.Frame(self.editor)
            row.pack(fill="x", padx=4, pady=2)
            self._param_widgets.append(row)
            ttk.Label(row, text=pname).pack(anchor="w")
            val = s.setdefault("params", {}).get(pname, pspec["default"])
            kind = pspec["type"]
            if kind == "bool":
                var = tk.BooleanVar(value=bool(val))
                ttk.Checkbutton(row, variable=var).pack(anchor="w")
            elif kind == "multichoice":
                choices = list(pspec.get("choices", []))
                current = [str(x) for x in (val if isinstance(val, (list, tuple)) else [val])]
                box = ttk.Frame(row)
                box.pack(anchor="w")
                checks = {}
                for i, choice in enumerate(choices):
                    cvar = tk.BooleanVar(value=choice in current)
                    ttk.Checkbutton(box, text=choice, variable=cvar).grid(
                        row=i // 3, column=i % 3, sticky="w", padx=(0, 8))
                    checks[choice] = cvar

                def _update_multi(*_a, _name=pname, _checks=checks, _step=s):
                    picked = [c for c, cv in _checks.items() if bool(cv.get())]
                    _step["params"][_name] = picked
                    self._redraw()

                for cvar in checks.values():
                    cvar.trace_add("write", _update_multi)
                self._param_vars[pname] = checks
                if pspec.get("help"):
                    ttk.Label(row, text=pspec["help"], wraplength=300, foreground="#666666").pack(anchor="w")
                continue
            elif kind == "choice":
                var = tk.StringVar(value=str(val))
                ttk.Combobox(row, textvariable=var, values=pspec["choices"], state="readonly",
                             width=28).pack(anchor="w")
            else:
                var = tk.StringVar(value=str(val))
                ttk.Entry(row, textvariable=var, width=30).pack(anchor="w")
            if pspec.get("help"):
                ttk.Label(row, text=pspec["help"], wraplength=300, foreground="#666666").pack(anchor="w")

            def _update(_name=pname, _spec=pspec, _var=var, _step=s):
                try:
                    _step["params"][_name] = workflows.coerce_param(_spec, _var.get())
                    self._redraw()
                except Exception:
                    pass

            var.trace_add("write", lambda *_a, _fn=_update: _fn())
            self._param_vars[pname] = var

    # ------------------------------------------------------------ files / run
    def _load_workflow(self, wf):
        self._set_workflow(wf)
        self._log(f"Loaded workflow: {wf.get('name')}")

    def _load_selected_preset(self):
        sel = self.preset_list.curselection()
        if not sel:
            messagebox.showinfo("Preset", "Select a preset first.")
            return
        wf_id = self._preset_ids[int(sel[0])]
        try:
            self._load_workflow(workflows.get_workflow(wf_id))
        except Exception as e:
            messagebox.showerror("Preset", str(e))

    def _new_workflow(self):
        self._set_workflow(new_workflow())
        self._log("New workflow created.")

    def _open_file(self):
        p = filedialog.askopenfilename(title="Open workflow JSON", filetypes=[("Workflow JSON", "*.json"), ("All", "*.*")])
        if not p:
            return
        try:
            self._load_workflow(workflows.get_workflow(p))
        except Exception as e:
            messagebox.showerror("Open workflow", str(e))

    def _save_file(self):
        try:
            wf = workflows.normalize_workflow(self._current_from_fields())
        except Exception as e:
            messagebox.showerror("Save workflow", str(e))
            return
        p = filedialog.asksaveasfilename(title="Save workflow JSON", defaultextension=".json",
                                         initialfile=f"{wf['id']}.json",
                                         filetypes=[("Workflow JSON", "*.json")])
        if not p:
            return
        try:
            Path(p).write_text(json.dumps(wf, indent=2), encoding="utf-8")
            self._log(f"Saved workflow -> {p}")
        except Exception as e:
            messagebox.showerror("Save workflow", str(e))

    def _pick_input(self):
        if self.input_kind_var.get() == "stems_root":
            p = filedialog.askdirectory(title="Select stems folder")
        elif self.category_var.get() == "Batch Process":
            p = filedialog.askdirectory(title="Select folder of audio files")
        else:
            p = filedialog.askopenfilename(title="Select audio file",
                                           filetypes=[("Audio", "*.wav *.mp3 *.flac *.m4a *.ogg *.aif *.aiff"), ("All", "*.*")])
        if p:
            self.input_var.set(p)

    def _pick_output(self):
        p = filedialog.askdirectory(title="Select output folder")
        if p:
            self.out_var.set(p)

    def _set_busy(self, busy):
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.run_btn.configure(state=state)
        self.dry_btn.configure(state=state)

    def _run(self, dry_run: bool):
        if self._busy:
            return
        inp = self.input_var.get().strip()
        out = self.out_var.get().strip()
        if not inp:
            messagebox.showinfo("Input", "Choose an input file or folder first.")
            return
        if not out:
            messagebox.showinfo("Output", "Choose an output folder first.")
            return
        try:
            wf = workflows.normalize_workflow(self._current_from_fields())
        except Exception as e:
            messagebox.showerror("Workflow", str(e))
            return
        self._set_busy(True)
        self._log(f"Running {'dry run' if dry_run else 'workflow'}: {wf['name']}")

        def worker():
            err = None
            try:
                summary = workflows.run_workflow(wf, Path(inp), Path(out), log=self._log, dry_run=dry_run)
                if summary.get("failures"):
                    err = f"{summary['failures']} run(s) failed; see log"
            except Exception as e:
                err = str(e)
                self._log("ERROR: " + err)
                self._log(traceback.format_exc())
            finally:
                def done():
                    self._set_busy(False)
                    if err:
                        self._log("Finished with errors: " + err)
                self.root.after(0, done)

        threading.Thread(target=worker, daemon=True).start()


def open_in_parent(parent, initial_file=None, output_dir="workflow_output"):
    """Open the visual editor as a Toplevel window from an existing Tk app."""
    win = tk.Toplevel(parent)
    return WorkflowEditorApp(win, initial_file=initial_file, output_dir=output_dir)


def main(file=None, output_dir="workflow_output") -> int:
    if tk is None:
        print("Tkinter is not available in this Python build.", file=sys.stderr)
        return 1
    root = tk.Tk()
    WorkflowEditorApp(root, initial_file=file, output_dir=output_dir)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
