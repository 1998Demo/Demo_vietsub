"""TunVN Full System Audit Verification Suite (P0-P5)."""
import os
import py_compile
import sys
import tkinter as tk
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class TestFullSystemAudit(unittest.TestCase):
    def test_01_all_source_files_compile(self):
        exclude = {'.venv', 'runtime', 'third_party', 'build', 'dist', 'TunVN', '__pycache__', '.git', 'models', 'assets', 'bin', 'tools', 'logs'}
        count = 0
        for dp, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in exclude and not d.startswith('.')]
            for f in files:
                if f.endswith('.py'):
                    py_compile.compile(os.path.join(dp, f), doraise=True)
                    count += 1
        self.assertGreaterEqual(count, 75)

    def test_02_studio_audit_fixes_runtime(self):
        import studio
        import timeline
        import workspace_reset
        from studio_core import clip

        root = tk.Tk()
        root.geometry('1280x760')
        root.withdraw()
        app = studio.Studio(root)
        try:
            # 1. Tk callback exception handler is non-blocking and posts to Bell
            before_unread = app.bell.inbox.unread()
            root.report_callback_exception(RuntimeError, RuntimeError('audit_test_exc'), None)
            self.assertGreater(app.bell.inbox.unread(), before_unread)

            # 2. draw() handles A1 clip without 'file' key (no KeyError)
            app.m['dur'] = 10000
            app.m['clips'] = [
                clip('V1', 0, 10000, file='dummy.mp4', text='dummy.mp4'),
                {'id': 'a_nof', 'k': 'A1', 'a': 0, 'b': 3000, 'text': 'no file'},
            ]
            app.draw()

            # 3. reset_track_heights() uses self.r.winfo_fpixels('1c') cleanly
            app.reset_track_heights()
            self.assertGreater(app._px_per_cm, 20.0)

            # 4. Opening Xóa sub tab does NOT force-import torch in main UI process
            had_torch = 'torch' in sys.modules
            app.panel('Xóa sub')
            root.update_idletasks()
            if not had_torch:
                self.assertNotIn('torch', sys.modules, 'Xóa sub panel must not force-import torch on UI thread!')

            # 5. workspace_reset clears waveform cache & resets playback_ctrl
            timeline._WAVE_CACHE['__audit_dummy__'] = (None, None)
            ok = workspace_reset.reset_workspace(app, clear_media=False, show_toast=False)
            self.assertTrue(ok)
            self.assertEqual(len(timeline._WAVE_CACHE), 0)
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
