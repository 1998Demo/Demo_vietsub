"""TunVN v5.20.0 — Global Pointer-Aware Scroll Router, Touchpad, Parameter Protection & Slim Scrollbar Tests."""
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest

import scroll_manager as SM


class TestScrollManagerV680(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry('600x400+50+50')
        SM.install_global_scroll_router(self.root)

    def tearDown(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def _make_scrollable_panel(self, parent, content_h=1200, content_w=240):
        cv = tk.Canvas(parent, width=220, height=200)
        cv.pack(side='left', fill='both', expand=True)
        inner = tk.Frame(cv, width=content_w, height=content_h)
        inner.pack_propagate(False)
        cv.create_window((0, 0), window=inner, anchor='nw')
        cv.configure(scrollregion=(0, 0, content_w, content_h))
        return cv, inner

    def test_01_child_widget_scrolls_enclosing_panel_not_player_or_timeline(self):
        cv_panel, inner = self._make_scrollable_panel(self.root, content_h=1200)
        child_lbl = tk.Label(inner, text='Nội dung trong tab')
        child_lbl.pack()
        player_cv = tk.Canvas(self.root, width=200, height=200)
        player_cv._tunvn_scroll_owner = 'player'
        player_cv.pack(side='left')
        tl_cv = tk.Canvas(self.root, width=200, height=200)
        tl_cv._tunvn_scroll_owner = 'timeline'
        tl_cv.pack(side='left')
        self.root.update()

        # Scrolling over child label inside panel scrolls cv_panel
        y0 = cv_panel.yview()[0]
        ev = SimpleNamespace(widget=child_lbl, x_root=-9999, y_root=-9999, delta=-120, state=0, num=0)
        res = SM._handle_global_wheel(self.root, ev)
        self.assertEqual(res, 'break')
        self.assertGreater(cv_panel.yview()[0], y0)

        # Scrolling over Player or Timeline yields (returns None) so they keep exclusive control
        ev_p = SimpleNamespace(widget=player_cv, x_root=-9999, y_root=-9999, delta=-120, state=0, num=0)
        self.assertIsNone(SM._handle_global_wheel(self.root, ev_p))
        ev_t = SimpleNamespace(widget=tl_cv, x_root=-9999, y_root=-9999, delta=-120, state=0, num=0)
        self.assertIsNone(SM._handle_global_wheel(self.root, ev_t))
        print('[PASS] test_01_child_widget_scrolls_enclosing_panel_not_player_or_timeline')

    def test_02_touchpad_fractional_and_shift_horizontal(self):
        cv, inner = self._make_scrollable_panel(self.root, content_h=1000, content_w=800)
        lbl = tk.Label(inner, text='Touchpad test')
        lbl.pack()
        self.root.update()

        # Precision touchpad sends small deltas (-20 x 4 = -80) -> accumulates smoothly
        for _ in range(4):
            ev = SimpleNamespace(widget=lbl, x_root=-9999, y_root=-9999, delta=-20, state=0, num=0)
            SM._handle_global_wheel(self.root, ev)
        self.assertGreater(cv.yview()[0], 0.0)

        # Shift + MouseWheel scrolls horizontally
        x0 = cv.xview()[0]
        ev_h = SimpleNamespace(widget=lbl, x_root=-9999, y_root=-9999, delta=-120, state=0x0001, num=0)
        res = SM._handle_global_wheel(self.root, ev_h, horizontal_hint=True)
        self.assertEqual(res, 'break')
        self.assertGreater(cv.xview()[0], x0)
        print('[PASS] test_02_touchpad_fractional_and_shift_horizontal')

    def test_03_parameter_protection_and_preserve_scroll_y(self):
        cv, inner = self._make_scrollable_panel(self.root, content_h=1000)
        sc = ttk.Scale(inner, from_=0, to=100, value=50)
        sc.pack()
        cb = ttk.Combobox(inner, values=['A', 'B', 'C'], state='readonly')
        cb.set('B')
        cb.pack()
        self.root.update()

        # Normal wheel over Scale/Combobox scrolls panel (does NOT mutate slider/combo)
        ev_norm = SimpleNamespace(widget=sc, x_root=-9999, y_root=-9999, delta=-120, state=0, num=0)
        self.assertEqual(SM._handle_global_wheel(self.root, ev_norm), 'break')
        self.assertGreater(cv.yview()[0], 0.0)
        self.assertEqual(round(float(sc.get())), 50)

        # Ctrl + wheel over Scale yields to parameter handler (returns None, does NOT scroll panel)
        y_before = cv.yview()[0]
        ev_ctrl = SimpleNamespace(widget=sc, x_root=-9999, y_root=-9999, delta=-120, state=0x0004, num=0)
        self.assertIsNone(SM._handle_global_wheel(self.root, ev_ctrl))
        self.assertEqual(cv.yview()[0], y_before)

        # preserve_scroll_y keeps exact scroll position across re-renders
        cv.yview_moveto(0.35)
        y_saved = cv.yview()[0]
        SM.preserve_scroll_y(cv, lambda: tk.Label(inner, text='Updated').pack())
        self.assertAlmostEqual(cv.yview()[0], y_saved, delta=0.05)

        # Slim 7px scrollbar style applies cleanly
        sty = ttk.Style(self.root)
        SM.apply_slim_scrollbar_style(sty, {'accent': '#50E3BE', 'main_panel_bg': '#14191F'})
        self.assertEqual(int(sty.lookup('Vertical.TScrollbar', 'width')), 7)
        print('[PASS] test_03_parameter_protection_and_preserve_scroll_y')


if __name__ == '__main__':
    unittest.main(verbosity=2)
