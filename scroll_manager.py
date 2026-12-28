"""TunVN • Universal Pointer-Aware Mouse-Wheel & Touchpad Scroll Manager.

Features:
  1. Works uniformly across ALL tabs, side panels, dialogs, lists, and settings windows
     (Media, Text, Subtitle, Effects, Sticker, LUT/Color, Blur, Sub Remover, Audio, STT, Translate, Voice, AI, Settings).
  2. Strict region isolation: scrolls ONLY the scrollable container under the mouse cursor.
     Never scrolls Player or Timeline when cursor is inside a side panel or dialog, and vice versa.
  3. Fractional delta accumulator for smooth notched mouse (delta=±120) AND precision touchpad scrolling.
  4. Shift + MouseWheel horizontal scrolling on horizontally scrollable regions.
  5. Parameter safety: normal MouseWheel over Scale/Combobox/Spinbox scrolls the enclosing panel instead of
     accidentally mutating values. Ctrl + MouseWheel adjusts parameters explicitly.
  6. Scroll position preservation across panel re-renders (never jumps back to top when editing parameters).
  7. Sleek 7px Theme-Synced scrollbar styling.
"""
import tkinter as tk
from tkinter import ttk
import weakref


_SCROLL_ACCUM = weakref.WeakKeyDictionary()
_INSTALLED_ROOTS = set()


def _is_scrollable_vertical(w) -> bool:
    if isinstance(w, tk.Canvas):
        try:
            sr = w.cget('scrollregion')
            if not sr:
                return False
            parts = [float(x) for x in str(sr).split()]
            if len(parts) == 4:
                content_h = parts[3] - parts[1]
                view_h = max(1.0, float(w.winfo_height()))
                return content_h > view_h + 2.0
        except Exception:
            return False
        return False
    if isinstance(w, (tk.Text, tk.Listbox, ttk.Treeview)):
        try:
            y0, y1 = w.yview()
            return (y1 - y0) < 0.999
        except Exception:
            return False
    return False


def _is_scrollable_horizontal(w) -> bool:
    if isinstance(w, tk.Canvas):
        try:
            sr = w.cget('scrollregion')
            if not sr:
                return False
            parts = [float(x) for x in str(sr).split()]
            if len(parts) == 4:
                content_w = parts[2] - parts[0]
                view_w = max(1.0, float(w.winfo_width()))
                return content_w > view_w + 2.0
        except Exception:
            return False
        return False
    if isinstance(w, (tk.Text, tk.Listbox, ttk.Treeview)):
        try:
            x0, x1 = w.xview()
            return (x1 - x0) < 0.999
        except Exception:
            return False
    return False


def _find_scroll_target(start_widget, horizontal: bool = False):
    """Walk up from hovered widget to find the nearest scrollable container within the same Toplevel."""
    w = start_widget
    while w is not None:
        owner = getattr(w, '_tunvn_scroll_owner', '')
        if owner in ('player', 'timeline'):
            return None, owner
        if horizontal:
            if _is_scrollable_horizontal(w):
                return w, 'container'
        else:
            if _is_scrollable_vertical(w):
                return w, 'container'
        if isinstance(w, (tk.Tk, tk.Toplevel)):
            break
        w = getattr(w, 'master', None)
    return None, ''


def _scroll_widget(target, delta_px: float, horizontal: bool = False) -> bool:
    """Apply smooth accumulated scroll delta to target (handles notched mouse & precision touchpad)."""
    if target is None:
        return False
    key = target
    prev = float(_SCROLL_ACCUM.get(key, 0.0))
    # Standard mouse notch = 120 -> 3 scroll units; touchpad sends smaller deltas -> accumulate cleanly!
    total = prev + (-float(delta_px) / 40.0)
    steps = int(total)
    if steps == 0 and abs(delta_px) >= 120:
        steps = -1 if delta_px > 0 else 1
        total = 0.0
    else:
        total -= steps
    _SCROLL_ACCUM[key] = total
    if steps == 0:
        return True

    try:
        if horizontal:
            target.xview_scroll(steps, 'units')
        else:
            if isinstance(target, tk.Canvas):
                # Ensure crisp 16px scroll increment for smooth panel motion
                try:
                    inc = int(float(target.cget('yscrollincrement') or 0))
                except Exception:
                    inc = 0
                if inc <= 0 or inc > 28:
                    target.configure(yscrollincrement=16)
            target.yview_scroll(steps, 'units')
        return True
    except Exception:
        return False


def _handle_global_wheel(root, ev, horizontal_hint: bool = False):
    """Global <MouseWheel> router: strict cursor-region isolation + parameter safety."""
    try:
        hovered = root.winfo_containing(ev.x_root, ev.y_root)
    except Exception:
        hovered = None
    w = hovered or getattr(ev, 'widget', None)
    if w is None:
        return None

    ev_state = int(getattr(ev, 'state', 0) or 0)
    ctrl_down = bool(ev_state & 0x0004)
    shift_down = bool(ev_state & 0x0001) or horizontal_hint

    # Resolve delta across Windows (ev.delta) and Linux (Button-4 / Button-5)
    delta = getattr(ev, 'delta', 0)
    if delta == 0:
        num = getattr(ev, 'num', 0)
        if num == 4:
            delta = 120
        elif num == 5:
            delta = -120
    if delta == 0:
        return None

    # 1. If cursor is on Player or Timeline, yield to their dedicated handlers
    target, kind = _find_scroll_target(w, horizontal=shift_down)
    if kind in ('player', 'timeline'):
        return None

    # 2. Parameter protection (§7):
    #    - Ctrl + Wheel on Scale/Spinbox/Combobox: allow parameter change (do NOT scroll panel)
    #    - Normal Wheel (no Ctrl) on Combobox/Scale/Spinbox: block accidental value mutation & scroll enclosing panel!
    is_param_widget = isinstance(w, (ttk.Combobox, ttk.Scale, tk.Scale, ttk.Spinbox, tk.Spinbox))
    if is_param_widget and ctrl_down:
        return None

    if target is not None:
        _scroll_widget(target, delta, horizontal=shift_down)
        return 'break'

    # Even if panel isn't overflowing, prevent normal wheel from accidentally changing a Combobox/Scale value
    if is_param_widget and not ctrl_down:
        return 'break'
    return None


def install_global_scroll_router(root):
    """Install the universal pointer-aware MouseWheel router once on the Tk root window."""
    rid = id(root)
    if rid in _INSTALLED_ROOTS:
        return
    _INSTALLED_ROOTS.add(rid)
    root.bind_all('<MouseWheel>', lambda e: _handle_global_wheel(root, e, False), add='+')
    root.bind_all('<Shift-MouseWheel>', lambda e: _handle_global_wheel(root, e, True), add='+')
    root.bind_all('<Button-4>', lambda e: _handle_global_wheel(root, e, False), add='+')
    root.bind_all('<Button-5>', lambda e: _handle_global_wheel(root, e, False), add='+')
    # Disable Tk's default class binding that changes ttk.Combobox selection on un-modified MouseWheel
    try:
        root.unbind_class('TCombobox', '<MouseWheel>')
    except Exception:
        pass


def preserve_scroll_y(canvas: tk.Canvas, render_fn):
    """Run render_fn() while preserving the vertical scroll fraction of canvas (never jumps to top!)."""
    try:
        y0 = canvas.yview()[0] if canvas.winfo_exists() else 0.0
    except Exception:
        y0 = 0.0
    result = render_fn()
    try:
        if canvas.winfo_exists():
            canvas.update_idletasks()
            bbox = canvas.bbox('all')
            if bbox:
                canvas.configure(scrollregion=bbox)
            if y0 > 0.0:
                canvas.yview_moveto(y0)
    except Exception:
        pass
    return result


def apply_slim_scrollbar_style(style: ttk.Style, colors: dict):
    """Configure sleek 7px theme-synced scrollbars (no clunky arrows, subtle thumb, accent hover)."""
    for key in ('Vertical.TScrollbar', 'Horizontal.TScrollbar'):
        style.configure(
            key,
            background=colors.get('scrollbar_thumb', '#3A4552'),
            troughcolor=colors.get('scrollbar_bg', colors.get('main_panel_bg', '#14191F')),
            bordercolor=colors.get('main_panel_bg', '#14191F'),
            lightcolor=colors.get('main_panel_bg', '#14191F'),
            darkcolor=colors.get('main_panel_bg', '#14191F'),
            arrowcolor=colors.get('text_muted', '#7D8794'),
            width=7,
            arrowsize=0,
        )
        style.map(
            key,
            background=[
                ('disabled', colors.get('main_panel_bg', '#14191F')),
                ('pressed', colors.get('accent', '#50E3BE')),
                ('active', colors.get('accent', '#50E3BE')),
            ],
            troughcolor=[('disabled', colors.get('main_panel_bg', '#14191F'))],
        )
