"""Verification tests for Qwen3 Offline (Ollama Local) v4.5.0 upgrade."""
import json
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import ollama_manager as OM
import qwen_local as Q
from studio_core import clip


class TestQwen3OfflineV450(unittest.TestCase):
    def test_real_service_detection(self):
        st = OM.OLLAMA.check_service()
        self.assertIn('running', st)
        self.assertIn('error_kind', st)
        self.assertIn('error_msg', st)
        if not st['running']:
            self.assertIn(st['error_kind'], ('not_installed', 'not_running', 'port_occupied'))

    def test_adaptive_split_and_resume(self):
        m = dict(file='S01E023.mp4', locked=[], hidden=[], clips=[
            clip('S1', i * 2000, i * 2000 + 2000, f'今天天气真好，这是第{i + 1}句台词。', pair=str(i))
            for i in range(39)
        ])
        existing = {i: (f'Đã dịch {i}', 'An') for i in range(1, 31)}
        called_batches = []

        def fake_req(path, body=None):
            if path == '/api/tags':
                return {'models': [{'name': 'qwen3:8b'}]}
            data = json.loads(body['messages'][1]['content'])
            self.assertEqual(body['keep_alive'], '15m')
            self.assertFalse(body['think'])
            self.assertEqual(body['options']['top_p'], 0.9)
            self.assertEqual(body['options']['num_ctx'], 8192)
            self.assertEqual(body['options']['num_predict'], 3072)
            called_batches.append(list(data['targets']))
            if len(data['targets']) > 4:
                return {'message': {'content': '{"items":[]}'}}
            items = [{'id': i, 'text': f'Xin chào {i}', 'speaker': 'Minh'} for i in data['targets']]
            return {'message': {'content': json.dumps({'items': items})}}

        with patch.object(Q, 'request', side_effect=fake_req):
            res = Q.translate(m, 'qwen3:8b', '', threading.Event(), lambda *a: None, existing_done=existing)

        self.assertEqual(len(res), 39)
        self.assertEqual(called_batches[0], list(range(31, 40)))
        self.assertTrue(any(len(b) == 4 for b in called_batches))

    def test_qwen3_local_ui_and_table_placeholder(self):
        from PIL import ImageGrab
        from themes import ThemeManager
        from translator_dialog_v2 import ManualTranslatorDialog

        m = dict(file='S01E023.mp4', locked=[], hidden=[], clips=[
            clip('S1', i * 2000, i * 2000 + 2000, f'今天天气真好，这是第{i + 1}句台词。', pair=str(i))
            for i in range(12)
        ])
        root = tk.Tk()
        root.geometry('200x100+0+0')
        root.withdraw()
        tm = ThemeManager(root)

        from types import SimpleNamespace

        class DummyStudio:
            def __init__(self):
                self.r = root
                self.tm = tm
                self.m = m
                self.t = 0
                self.sel = None
                self.gemini = SimpleNamespace(
                    registry=SimpleNamespace(
                        models={},
                        models_for_task=lambda _t: [{'id': 'gemini-2.5-flash'}],
                        get_model_badges=lambda _m, _i=None: ('', '', ''),
                    ),
                    get_api_key=lambda: '',
                    has_api_key=lambda: False,
                    has_key=False,
                )

            def draw(self):
                pass

            def update_preview(self):
                pass

            def mark(self, *a, **kw):
                pass

        dlg = ManualTranslatorDialog(DummyStudio())
        dlg.geometry('1180x760+40+30')
        dlg.v_provider.set('Qwen3 Offline (Ollama Local)')
        dlg._on_provider_change()
        dlg.update_idletasks()
        dlg.update()
        time.sleep(0.3)

        self.assertFalse(bool(dlg._r_wk.winfo_ismapped()), '16-thread HTTP/2 row must be hidden')
        self.assertFalse(bool(dlg._btn_quota.winfo_ismapped()), 'Cloud quota button must be hidden')
        self.assertTrue(bool(dlg.local_card.winfo_ismapped()), 'Local AI card must be visible')

        first_item = dlg.tv.get_children()[0]
        vals = dlg.tv.item(first_item, 'values')
        self.assertIn('Chờ dịch', str(vals[2]))
        self.assertEqual(str(vals[3]), '—')

        # Capture live screenshot for visual QA
        dlg.lift()
        dlg.update()
        time.sleep(0.25)
        x, y = dlg.winfo_rootx(), dlg.winfo_rooty()
        w, h = dlg.winfo_width(), dlg.winfo_height()
        out_png = r'C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045\tunvn_qwen3_offline_v450.png'
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(out_png)
        dlg.destroy()
        root.destroy()


if __name__ == '__main__':
    unittest.main()
