"""Automated Callback Audit & End-to-End Verification for LiveSubtitleStylePanel & Text Effects (v5.6.1)."""
import ast
import os
from pathlib import Path
import py_compile
import sys
import time
import tkinter as tk
from types import SimpleNamespace

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import lettering
import studio_core as C
import subtitle_style_panel as SSP
import text_effects_engine as TE
import themes


def test_1_ast_zero_missing_callbacks():
    p = ROOT / 'subtitle_style_panel.py'
    py_compile.compile(str(p), doraise=True)
    tree = ast.parse(p.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == 'LiveSubtitleStylePanel':
            defs = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            attrs = set()
            for n in ast.walk(node):
                if isinstance(n, ast.Assign):
                    for t in n.targets:
                        if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == 'self':
                            attrs.add(t.attr)
            missing = []
            for n in ast.walk(node):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == 'self':
                    if n.attr not in defs and n.attr not in attrs and not hasattr(tk.Frame, n.attr):
                        missing.append((n.lineno, n.attr))
            assert not missing, f'Missing self attributes/callbacks in LiveSubtitleStylePanel: {missing}'
    print('[PASS] Test 1: AST audit verified 0 missing callbacks in LiveSubtitleStylePanel')


def test_2_panel_init_add_t1_s2_and_30x_effect_switches():
    root = tk.Tk()
    root.withdraw()
    try:
        tm = themes.ThemeManager(root)
        m = {'file': '', 'dur': 12000, 'fps': 25.0, 'w': 1080, 'h': 1920, 'hidden': [], 'locked': [], 'clips': []}
        stops_called = [0]

        def _add(k):
            c = C.clip(k, ui.at, min(m['dur'], ui.at + 3000), 'Văn bản mẫu' if k == 'T1' else 'Phụ đề mẫu', style=lettering.default('title' if k == 'T1' else 'subtitle'))
            m['clips'].append(c)
            ui.sel = c['id']
            ui.ids = {c['id']}
            return c

        ui = SimpleNamespace(
            r=root, tm=tm, m=m, at=2000, sel=None, ids=set(),
            style_sync_scope='from_current', default_sub_style={},
            add=_add,
            current=lambda: next((x for x in m['clips'] if x['id'] == ui.sel), None),
            mark=lambda *a: None, draw=lambda: None,
            stop=lambda: stops_called.__setitem__(0, stops_called[0] + 1),
            _draw_overlays=lambda **kw: None,
            _render_subtitle_overlay_live=lambda **kw: None,
            status=lambda *a: None,
            tl_actions=SimpleNamespace(open_stt_dialog=lambda *a: None),
            import_sub=lambda *a: None,
        )
        panel = SSP.LiveSubtitleStylePanel(root, ui)
        panel.update_idletasks()

        # 1. Open Effects tab with NO clip selected -> no AttributeError, friendly prompt
        panel._active_tab = 'fx'
        panel.render()
        panel.update_idletasks()

        # 2. Add free Text on T1 at Playhead (3s duration, no S1/S2 created)
        c_t1 = panel._add_text_at_playhead()
        assert c_t1 is not None and c_t1['k'] == 'T1' and c_t1['a'] == 2000 and c_t1['b'] == 5000
        assert not [x for x in m['clips'] if x['k'] in ('S1', 'S2')]

        # 3. Add subtitle on S2 at Playhead
        c_s2 = panel._add_sub_at_playhead()
        assert c_s2 is not None and c_s2['k'] == 'S2'
        n_before = len(m['clips'])
        orig_text, orig_a, orig_b = c_s2['text'], c_s2['a'], c_s2['b']

        # 4. Render Effects tab across all 3 groups & switch 30 effects rapidly
        eids = [e['id'] for e in TE.EFFECT_CATALOG]
        t_lat = []
        for i in range(30):
            eid = eids[i % len(eids)]
            t0 = time.perf_counter()
            panel._apply_style(c_s2, {'effect': eid}, mark_undo=False, redraw_panel=False)
            t_lat.append((time.perf_counter() - t0) * 1000.0)
        for grp in ('Xuất hiện', 'Nhấn chữ', 'Biến mất'):
            panel._fx_group = grp
            panel.render()
            panel.update_idletasks()

        assert len(m['clips']) == n_before, 'Applying effects must NEVER duplicate or add clips!'
        assert (c_s2['text'], c_s2['a'], c_s2['b']) == (orig_text, orig_a, orig_b), 'Effect altered text or timing!'
        assert stops_called[0] == 0, 'Applying effects must NEVER call stop() on Video Player!'
        p95 = sorted(t_lat)[int(len(t_lat) * 0.95)]
        assert p95 < 50.0, f'Effect apply P95 too slow: {p95:.2f}ms'
        panel.destroy()
        print(f'[PASS] Test 2: Panel init, T1/S2 separation, 3 FX groups & 30x effect switches (P95={p95:.3f}ms, 0 stop(), 0 dupes)')
    finally:
        root.destroy()


if __name__ == '__main__':
    test_1_ast_zero_missing_callbacks()
    test_2_panel_init_add_t1_s2_and_30x_effect_switches()
    print('\nALL 2/2 TEXT EFFECT FIX & CALLBACK AUDIT TESTS PASSED!')
