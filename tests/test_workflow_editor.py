import copy
import unittest

import workflow_editor as we
import workflows


class TestWorkflowEditorHelpers(unittest.TestCase):
    def test_new_workflow_and_step_editing(self):
        wf = we.new_workflow("My Flow", "Single File Process", "Acapella", "audio")
        self.assertEqual(wf["name"], "My Flow")
        self.assertFalse(wf["batch"])
        self.assertEqual(len(wf["steps"]), 1)
        self.assertEqual(wf["steps"][0]["type"], "full_stem_separation")
        step = we.add_step_to_workflow(wf, "restore_stem")
        self.assertEqual(step["id"], "restore_stem")
        self.assertEqual(step["params"]["preset"], "dereverb")
        step2 = we.add_step_to_workflow(wf, "restore_stem")
        self.assertEqual(step2["id"], "restore_stem_2")
        self.assertEqual([s["id"] for s in wf["steps"]],
                         ["full_stem_separation", "restore_stem", "restore_stem_2"])
        we.move_step_in_workflow(wf, 2, -1)
        self.assertEqual([s["id"] for s in wf["steps"]],
                         ["full_stem_separation", "restore_stem_2", "restore_stem"])
        we.remove_step_from_workflow(wf, 1)
        self.assertEqual([s["id"] for s in wf["steps"]], ["full_stem_separation", "restore_stem"])
        # The edited workflow is still valid for the runner.
        norm = workflows.normalize_workflow(wf)
        self.assertEqual(len(norm["steps"]), 2)

    def test_batch_starter_and_positions_and_summary(self):
        wf = we.new_workflow("Batch Flow", "Batch Process", "Analysis", "stems_root")
        self.assertTrue(wf["batch"])
        self.assertEqual(wf["steps"][0]["type"], "analyze_stems")
        we.add_step_to_workflow(wf, "detect_bpm")
        we.add_step_to_workflow(wf, "detect_key")
        pos = we.node_positions(wf)
        self.assertEqual(set(pos), {"analyze_stems", "detect_bpm", "detect_key"})
        for x, y in pos.values():
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
        text = we.step_summary(wf["steps"][0])
        self.assertIn("Analyze stems", text)
        self.assertIn("[analyze_stems] analyze_stems", text)
        with self.assertRaises(workflows.WorkflowError):
            we.add_step_to_workflow(wf, "not_a_step")

    def test_multichoice_param_editor(self):
        wf = we.new_workflow("Bounce Flow", "Single File Process", "Mashup", "audio")
        step = we.add_step_to_workflow(wf, "bounce_stems")
        self.assertEqual(step["params"]["stems"], ["all"])
        self.assertEqual(step["params"]["format"], "wav")
        # Defaults are deep-copied per step so editing one step does not leak to another.
        step2 = we.add_step_to_workflow(wf, "bounce_stems")
        step2["params"]["stems"] = ["vocals"]
        self.assertEqual(step["params"]["stems"], ["all"])
        self.assertIn("stems=vocals", we.step_summary(step2))
        if we.tk is None:
            self.skipTest("Tkinter not available")
        try:
            root = we.tk.Tk()
        except Exception as e:
            self.skipTest(f"Tk display not available: {e}")
        try:
            root.withdraw()
            editor = we.WorkflowEditorApp(root)
            editor.add_type_var.set("bounce_stems")
            editor._add_step()
            root.update_idletasks()
            self.assertEqual(editor.workflow["steps"][1]["type"], "bounce_stems")
            checks = editor._param_vars["stems"]
            self.assertEqual(set(checks), set(workflows.STEP_TYPES["bounce_stems"]["params"]["stems"]["choices"]))
            self.assertTrue(checks["all"].get())
            editor._param_vars["stems"]["all"].set(False)
            root.update_idletasks()
            editor._param_vars["stems"]["vocals"].set(True)
            editor._param_vars["stems"]["drums"].set(True)
            root.update_idletasks()
            self.assertEqual(editor.workflow["steps"][1]["params"]["stems"], ["vocals", "drums"])
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_editor_window_smoke(self):
        if we.tk is None:
            self.skipTest("Tkinter not available")
        try:
            root = we.tk.Tk()
        except Exception as e:
            self.skipTest(f"Tk display not available: {e}")
        try:
            root.withdraw()
            editor = we.WorkflowEditorApp(root)
            root.update_idletasks()
            self.assertEqual(editor.workflow["name"], "Custom workflow")
            self.assertEqual(len(editor.workflow["steps"]), 1)
            self.assertGreaterEqual(len(editor.canvas.find_all()), 1)
            # Add, select, edit and remove steps through the UI methods.
            editor.add_type_var.set("restore_stem")
            editor._add_step()
            root.update_idletasks()
            self.assertEqual(len(editor.workflow["steps"]), 2)
            self.assertEqual(editor.selected, 1)
            self.assertIn("preset", editor._param_vars)
            editor._param_vars["preset"].set("dereverb_light")
            root.update_idletasks()
            self.assertEqual(editor.workflow["steps"][1]["params"]["preset"], "dereverb_light")
            editor._move_step(-1)
            self.assertEqual(editor.selected, 0)
            editor._remove_step()
            self.assertEqual(len(editor.workflow["steps"]), 1)
            # Preset list is populated.
            self.assertGreater(editor.preset_list.size(), 0)
            # Dragging a node updates its stored coordinates.
            step = editor.workflow["steps"][0]
            step["x"], step["y"] = 40, 60
            editor._redraw()
            class Ev:
                x = 80
                y = 80
            editor._on_canvas_press(Ev)
            self.assertIsNotNone(editor._drag)
            class DragEv:
                x = 140
                y = 150
            editor._on_canvas_drag(DragEv)
            editor._on_canvas_release(None)
            self.assertEqual((step["x"], step["y"]), (100, 130))
        finally:
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
