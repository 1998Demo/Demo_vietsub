"""TunVN • Live Windows Taskbar Icon, AppUserModelID & Frameless HWND Verification Suite (v7.70)."""
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

from PIL import Image

import version_info


class TestTunVNTaskbarIcon(unittest.TestCase):
    def test_01_icon_assets_and_10_ico_layers(self):
        ico = version_info.resource_path('assets/icons/TunVN.ico')
        png = version_info.resource_path('assets/icons/TunVN.png')
        svg = version_info.resource_path('assets/icons/TunVN.svg')
        self.assertTrue(ico.is_file(), f'Missing {ico}')
        self.assertTrue(png.is_file(), f'Missing {png}')
        self.assertTrue(svg.is_file(), f'Missing {svg}')

        expected_sizes = {(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (96, 96), (128, 128), (256, 256)}
        im_ico = Image.open(ico)
        self.assertEqual(set(im_ico.info.get('sizes', [])), expected_sizes)

        im_png = Image.open(png)
        self.assertEqual(im_png.size, (256, 256))
        self.assertEqual(im_png.mode, 'RGBA')

    def test_02_resource_path_independent_of_cwd(self):
        orig = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            try:
                os.chdir(td)
                self.assertTrue(version_info.resource_path('assets/icons/TunVN.ico').is_file())
                self.assertTrue(version_info.resource_path('assets/icons/TunVN.png').is_file())
            finally:
                os.chdir(orig)

    def test_03_windows_app_user_model_id(self):
        if sys.platform != 'win32':
            self.skipTest('Windows-only')
        rc = version_info.set_windows_app_user_model_id('TunVN.VideoEditor.Desktop')
        self.assertEqual(rc, 0, f'SetCurrentProcessExplicitAppUserModelID returned {rc}')
        out_ptr = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(out_ptr))
        self.assertEqual(hr, 0)
        self.assertEqual(out_ptr.value, 'TunVN.VideoEditor.Desktop')
        ctypes.windll.ole32.CoTaskMemFree(out_ptr)

    def test_04_build_windows_cmd_uses_tunvn(self):
        txt = Path(r'D:\Demo98_Vietsub\Build_Windows.cmd').read_text(encoding='utf-8')
        self.assertNotIn('DMStudio', txt)
        self.assertIn('--name TunVN', txt)
        self.assertIn('assets\\icons\\TunVN.ico', txt)
        self.assertIn('dist\\TunVN\\TunVN.exe', txt)

    def test_05_live_win32_hwnd_icon_after_frameless_and_splash(self):
        if sys.platform != 'win32':
            self.skipTest('Windows-only')
        import digital_startup
        import studio

        version_info.set_windows_app_user_model_id()
        root = tk.Tk()
        root.title('TunVN')
        version_info.apply_win32_window_icon(root, set_default=True)
        root.attributes('-alpha', 0.0)

        splash = digital_startup.TunVNDigitalSplash(root, no_splash=True)
        ed = studio.Studio(root)
        root.attributes('-alpha', 1.0)
        root.deiconify()
        version_info.apply_win32_window_icon(root, set_default=True)
        splash.close_safe(fade_out=False)
        root.update()

        try:
            u32 = ctypes.windll.user32
            u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
            u32.SendMessageW.restype = ctypes.c_ssize_t
            wid = int(root.winfo_id())
            hwnd = int(u32.GetParent(wid) or u32.GetAncestor(wid, 2) or wid)

            # Verify WS_EX_APPWINDOW is set and WS_EX_TOOLWINDOW is NOT set
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            self.assertTrue(bool(ex & WS_EX_APPWINDOW), f'Expected WS_EX_APPWINDOW on main HWND, ex={hex(ex)}')
            self.assertFalse(bool(ex & WS_EX_TOOLWINDOW), f'Main HWND must NOT have WS_EX_TOOLWINDOW, ex={hex(ex)}')

            # Verify Win32 WM_GETICON returns valid HICON for both ICON_SMALL (0) and ICON_BIG (1)
            WM_GETICON = 0x007F
            h_sm = u32.SendMessageW(hwnd, WM_GETICON, 0, 0) or u32.SendMessageW(wid, WM_GETICON, 0, 0)
            h_big = u32.SendMessageW(hwnd, WM_GETICON, 1, 0) or u32.SendMessageW(wid, WM_GETICON, 1, 0)
            self.assertTrue(h_sm != 0, 'WM_GETICON(ICON_SMALL) returned 0 on main frameless HWND!')
            self.assertTrue(h_big != 0, 'WM_GETICON(ICON_BIG) returned 0 on main frameless HWND!')
            self.assertIsNotNone(getattr(root, '_tunvn_app_icon', None))

            # Open STT, Translator, and Voice Studio simultaneously -> verify transient(root) + icon set
            import stt_studio, translator_studio, voice_studio
            d_stt = stt_studio.open_manual_stt(ed)
            d_tr = translator_studio.open_manual_translator(ed)
            d_tts = voice_studio.open_voice_studio(ed)
            root.update()
            for dlg in (d_stt, d_tr, d_tts):
                self.assertTrue(bool(dlg.transient()), f'{dlg} must be transient to root (no duplicate taskbar icon)')
                self.assertIsNotNone(getattr(dlg, '_tunvn_app_icon', None))
        finally:
            try:
                ed.close()
            except Exception:
                try:
                    root.destroy()
                except Exception:
                    pass


if __name__ == '__main__':
    unittest.main()
