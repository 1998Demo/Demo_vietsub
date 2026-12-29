"""Centralized role-based ThemeManager, 16 presets (Gruvbox Material default),
2-column theme picker popup, and full customization dialog for TunVN."""
import copy
import ctypes
import json
import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, ttk, simpledialog

DEFAULT = 'Gruvbox Material'
PATH = Path.home() / '.dm_editor' / 'theme.json'
def location():
    return PATH
DENSITIES = ('compact', 'standard', 'comfortable')
DENSITY_LABELS = {'compact': 'Gọn', 'standard': 'Tiêu chuẩn', 'comfortable': 'Thoáng'}
DENSITY_METRICS = {
    'compact': {'pad_x': 4, 'pad_y': 1, 'bar_h': 32, 'rail_w': 60, 'row_scale': 0.90},
    'standard': {'pad_x': 6, 'pad_y': 3, 'bar_h': 36, 'rail_w': 68, 'row_scale': 1.00},
    'comfortable': {'pad_x': 8, 'pad_y': 5, 'bar_h': 42, 'rail_w': 76, 'row_scale': 1.12},
}

# 16 built-in themes (13 Dark + 3 Light).
_PRESET_TUPLES = {
    'NHQTools':         ('#F43F5E', '#0F1016', '#161822', '#1C1F2B', '#252A3A', '#F1F5F9', '#94A3B8'),
    'Midnight Violet':  ('#BC98FF', '#0E1019', '#171A29', '#202338', '#25283D', '#F7F7FC', '#A7ACC1'),
    'Graphite Mint':    ('#50E3BE', '#0D1115', '#131A20', '#171E24', '#202B32', '#F1F5F7', '#A9B5C0'),
    'Default Dark':     ('#3B82F6', '#111216', '#181A20', '#20222A', '#2A2D37', '#EAECEF', '#9AA0AE'),
    'Legacy Dark':      ('#E94366', '#14151B', '#1B1D24', '#22252E', '#2D313D', '#ECEFF6', '#949BAE'),
    'Catppuccin':       ('#CBA6F7', '#181825', '#1E1E2E', '#242538', '#313244', '#CDD6F4', '#9399B2'),
    'Dracula':          ('#BD93F9', '#282A36', '#21222C', '#282A36', '#343746', '#F8F8F2', '#B6B9CE'),
    'Everforest':       ('#A7C080', '#232A2E', '#2B3339', '#323C41', '#3C474D', '#D3C6AA', '#859289'),
    'Gruvbox Material': ('#E78A4E', '#1D2021', '#242424', '#282828', '#3C3836', '#E2CCA9', '#A89984'),
    'Monokai':          ('#A6E22E', '#1D1E19', '#23241E', '#272822', '#3A3B32', '#F8F8F2', '#A6A493'),
    'Nord':             ('#88C0D0', '#242933', '#2E3440', '#353C4A', '#434C5E', '#ECEFF4', '#9AA7BC'),
    'One Dark Pro':     ('#61AFEF', '#1E2127', '#21252B', '#282C34', '#353B45', '#ABB2BF', '#7F848E'),
    'Tokyo Night':      ('#7AA2F7', '#16161E', '#1A1B26', '#212333', '#2F334D', '#C0CAF5', '#7982A9'),
    'Solarized Dark':   ('#2AA198', '#00212B', '#002B36', '#073642', '#0E4857', '#EEE8D5', '#839496'),
    'Vesper':           ('#FFC799', '#101010', '#161616', '#1C1C1C', '#282828', '#EDEDED', '#969696'),
    'Default Light':    ('#2563EB', '#E8ECF2', '#F1F4F8', '#FFFFFF', '#E2E8F0', '#111827', '#64748B'),
    'Catppuccin Latte': ('#8839EF', '#DCE0E8', '#E6E9EF', '#EFF1F5', '#CCD0DA', '#4C4F69', '#6C6F85'),
    'Solarized Light':  ('#268BD2', '#E5DEC9', '#EEE8D5', '#FDF6E3', '#DDD6C1', '#3B4D54', '#7C898C'),
}
PRESETS = {
    k: dict(zip(('RED', 'BG', 'BAR', 'PANEL', 'FIELD', 'FG', 'DIM'), v))
    for k, v in _PRESET_TUPLES.items()
}

DARK_PRESETS = [
    'NHQTools', 'Midnight Violet', 'Graphite Mint', 'Default Dark', 'Legacy Dark', 'Catppuccin', 'Dracula',
    'Everforest', 'Gruvbox Material', 'Monokai', 'Nord', 'One Dark Pro',
    'Tokyo Night', 'Solarized Dark', 'Vesper',
]
LIGHT_PRESETS = ['Default Light', 'Catppuccin Latte', 'Solarized Light']

PRESET_OVERRIDES = {
    'Midnight Violet': {
        'app_bg': '#0E1019', 'window_bg': '#0E1019', 'title_bar_bg': '#131624', 'header_bg': '#131624',
        'toolbar_bg': '#171A29', 'sidebar_bg': '#171A29', 'main_panel_bg': '#171A29',
        'secondary_panel_bg': '#1A1E2E', 'card_bg': '#202338', 'input_bg': '#25283D',
        'hover_bg': '#2A2E46', 'active_bg': '#2E264D', 'accent_bg': '#2E264D',
        'border_primary': '#393D55', 'border_secondary': '#2B2F45', 'divider': '#2B2F45',
        'focus_border': '#BC98FF', 'accent': '#BC98FF', 'accent_hover': '#CEB3FF',
        'active_button_text': '#0E1019', 'text_primary': '#F7F7FC', 'text_secondary': '#A7ACC1',
        'text_muted': '#7B819A', 'status_ok': '#4ADE80', 'status_warn': '#F8BB50', 'status_err': '#FF5C70',
    },
    'Graphite Mint': {
        'app_bg': '#0D1115', 'window_bg': '#0D1115', 'title_bar_bg': '#131A20', 'header_bg': '#131A20',
        'toolbar_bg': '#131A20', 'sidebar_bg': '#131A20', 'main_panel_bg': '#171E24',
        'secondary_panel_bg': '#131A20', 'card_bg': '#1C252C', 'input_bg': '#1F2931',
        'hover_bg': '#202B32', 'active_bg': '#173A34', 'accent_bg': '#173A34',
        'border_primary': '#29343D', 'border_secondary': '#222C34', 'divider': '#29343D',
        'focus_border': '#50E3BE', 'accent': '#50E3BE', 'accent_hover': '#72F5D3',
        'accent_pressed': '#26C9A4',
        'active_button_text': '#0B1412', 'text_primary': '#F1F5F7', 'text_secondary': '#A9B5C0',
        'text_muted': '#65717D', 'status_ok': '#50E3A4', 'status_warn': '#F1AC45', 'status_err': '#FF5268',
        'timeline_bg': '#10151A', 'timeline_toolbar': '#131A20', 'timeline_ruler': '#131A20',
        'track_bg': '#171E24', 'track_bg_alt': '#141B21', 'track_header': '#171E24',
        'track_header_active': '#1E2A32', 'track_divider': '#29343D',
        'playhead': '#4DFFD0', 'playhead_handle': '#4DFFD0',
        'clip_sub_a': '#153A36', 'clip_sub_a_edge': '#39D9C4',
        'clip_sub_b': '#2D2246', 'clip_sub_b_edge': '#AD83FF',
        'clip_video': '#182534', 'clip_video_edge': '#409BFF',
        'clip_audio': '#12362B', 'clip_audio_edge': '#50E3A4',
        'waveform_video': '#53B7EF', 'waveform': '#50E3A4',
        'clip_other': {'C1': '#3A2B14', 'T1': '#3A2B18', 'V2': '#222D38', 'F1': '#2A2238'},
    },
    'Gruvbox Material': {
        'app_bg': '#1D2021',
        'window_bg': '#202020',
        'title_bar_bg': '#202020',
        'header_bg': '#202020',
        'header_secondary': '#282828',
        'header_btn_bg': '#32302F',
        'header_btn_hover': '#3C3836',
        'header_btn_pressed': '#45403D',
        'header_icon': '#BDAE93',
        'header_icon_hover': '#E2CCA9',
        'header_divider': '#3C3836',
        'badge_bg': '#282828',
        'main_panel_bg': '#282828',
        'secondary_panel_bg': '#2B2B2B',
        'sidebar_bg': '#242424',
        'toolbar_bg': '#292929',
        'card_bg': '#32302F',
        'input_bg': '#3C3836',
        'popup_bg': '#32302F',
        'modal_bg': '#2B2B2B',
        'timeline_bg': '#252525',
        'timeline_toolbar': '#242424',
        'timeline_ruler': '#262423',
        'ruler_text': '#928374',
        'track_header': '#302D2B',
        'track_header_active': '#493326',
        'track_bg': '#2E2C2B',
        'track_bg_alt': '#302E2D',
        'track_hover': '#383432',
        'track_selected': '#493326',
        'track_divider': '#45403D',
        'playhead': '#E78A4E',
        'playhead_handle': '#E78A4E',
        'preview_bg': '#151515',
        'preview_empty_bg': '#1C1B1A',
        'footer_bg': '#242424',
        'text_primary': '#E2CCA9',
        'text_secondary': '#D4BE98',
        'text_muted': '#A89984',
        'text_disabled': '#7C6F64',
        'text_placeholder': '#928374',
        'active_button_text': '#282828',
        'accent': '#E78A4E',
        'accent_hover': '#F19A60',
        'accent_pressed': '#C97943',
        'accent_bg': '#493326',
        'active_bg': '#493326',
        'selected_bg': '#493326',
        'hover_bg': '#3A3533',
        'border_primary': '#504945',
        'border_secondary': '#45403D',
        'divider': '#484442',
        'panel_border': '#504945',
        'input_border': '#504945',
        'popup_border': '#504945',
        'status_ok': '#A9B665',
        'status_warn': '#D8A657',
        'status_err': '#EA6962',
        'status_info': '#7DAEA3',
        'clip_sub_a': '#5A6B3E',
        'clip_sub_a_edge': '#A9B665',
        'clip_sub_b': '#7D4B2A',
        'clip_sub_b_edge': '#E78A4E',
        'clip_video': '#35494A',
        'clip_video_edge': '#7DAEA3',
        'clip_audio': '#4A5536',
        'clip_audio_edge': '#A9B665',
        'waveform': '#C8D68D',
        'waveform_video': '#9FC6BC',
        'clip_label_bg': '#1D2021',
        'clip_label_fg': '#E2CCA9',
    },
    'Dracula': {
        'app_bg': '#282A36',
        'window_bg': '#21222C',
        'window_frame': '#21222C',
        'window_top_edge': '#21222C',
        'title_bar_bg': '#21222C',
        'header_bg': '#21222C',
        'header_secondary': '#303341',
        'header_btn_bg': '#303341',
        'header_btn_hover': '#44475A',
        'header_btn_pressed': '#383B4B',
        'header_icon': '#B6B9CE',
        'header_icon_hover': '#F8F8F2',
        'header_divider': '#383B4B',
        'badge_bg': '#303341',
        'main_panel_bg': '#282A36',
        'secondary_panel_bg': '#303341',
        'sidebar_bg': '#21222C',
        'toolbar_bg': '#21222C',
        'card_bg': '#303341',
        'input_bg': '#343746',
        'popup_bg': '#303341',
        'modal_bg': '#282A36',
        'timeline_bg': '#21222C',
        'timeline_toolbar': '#21222C',
        'timeline_ruler': '#242632',
        'ruler_text': '#74788F',
        'track_header': '#2A2C39',
        'track_header_active': '#3A3252',
        'track_bg': '#262834',
        'track_bg_alt': '#2A2C39',
        'track_hover': '#343746',
        'track_selected': '#3A3252',
        'track_divider': '#383B4B',
        'playhead': '#BD93F9',
        'playhead_handle': '#BD93F9',
        'preview_bg': '#191A21',
        'preview_empty_bg': '#21222C',
        'footer_bg': '#21222C',
        'text_primary': '#F8F8F2',
        'text_secondary': '#B6B9CE',
        'text_muted': '#969AB2',
        'text_disabled': '#74788F',
        'active_button_text': '#1E1F29',
        'accent': '#BD93F9',
        'accent_hover': '#CBA6FA',
        'accent_pressed': '#A174E8',
        'accent_bg': '#3A3252',
        'active_bg': '#3A3252',
        'selected_bg': '#3A3252',
        'hover_bg': '#44475A',
        'border_primary': '#44475A',
        'border_secondary': '#383B4B',
        'divider': '#383B4B',
        'panel_border': '#383B4B',
        'input_border': '#383B4B',
        'popup_border': '#44475A',
        'focus_border': '#BD93F9',
        'status_ok': '#50FA7B',
        'status_warn': '#FFB86C',
        'status_err': '#FF5555',
        'status_info': '#8BE9FD',
    },
}


def rgb(h):
    h = h.lstrip('#')
    if len(h) == 3:
        h = ''.join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def mix(a, b, t):
    ra, ga, ba = rgb(a)
    rb, gb, bb = rgb(b)
    return '#%02x%02x%02x' % (
        max(0, min(255, round(ra + (rb - ra) * t))),
        max(0, min(255, round(ga + (gb - ga) * t))),
        max(0, min(255, round(ba + (bb - ba) * t))),
    )


def luma(h):
    r, g, b = rgb(h)
    return 0.299 * r + 0.587 * g + 0.114 * b


def is_valid_hex(val):
    if not isinstance(val, str) or len(val) != 7 or not val.startswith('#'):
        return False
    try:
        int(val[1:], 16)
        return True
    except ValueError:
        return False


def palette(name=DEFAULT, custom=None, custom_themes=None):
    """Build complete role-based palette + backward-compatible legacy keys."""
    custom_themes = custom_themes or {}
    if name in custom_themes and isinstance(custom_themes[name], dict):
        base_name = custom_themes[name].get('base', DEFAULT)
        if base_name not in PRESETS:
            base_name = DEFAULT
        merged_custom = dict(custom_themes[name].get('colors', {}))
        if custom:
            merged_custom.update(custom)
        name_for_base = base_name
        custom = merged_custom
    else:
        name_for_base = name if name in PRESETS else DEFAULT

    base = dict(PRESETS[name_for_base])
    ov = copy.deepcopy(PRESET_OVERRIDES.get(name_for_base, {}))

    # Apply legacy or semantic custom overrides cleanly
    custom = custom or {}
    legacy_to_semantic = {
        'RED': 'accent', 'BG': 'app_bg', 'BAR': 'sidebar_bg',
        'PANEL': 'main_panel_bg', 'FIELD': 'input_bg',
        'FG': 'text_primary', 'DIM': 'text_muted',
    }
    for k, v in custom.items():
        if not is_valid_hex(v):
            continue
        if k in base:
            base[k] = v
            ov[legacy_to_semantic[k]] = v
        else:
            ov[k] = v
            for leg, sem in legacy_to_semantic.items():
                if sem == k:
                    base[leg] = v

    accent = ov.get('accent', base['RED'])
    app_bg = ov.get('app_bg', base['BG'])
    sidebar_bg = ov.get('sidebar_bg', base['BAR'])
    main_panel_bg = ov.get('main_panel_bg', base['PANEL'])
    input_bg = ov.get('input_bg', base['FIELD'])
    text_primary = ov.get('text_primary', base['FG'])
    text_muted = ov.get('text_muted', base['DIM'])

    dark = luma(app_bg) < 128
    ink = '#181818' if luma(accent) > 152 else '#FFFFFF'
    hover_bg = ov.get('hover_bg', mix(input_bg, text_primary, 0.08 if dark else 0.06))
    accent_bg = ov.get('accent_bg', mix(main_panel_bg, accent, 0.24 if dark else 0.16))
    border_primary = ov.get('border_primary', mix(input_bg, text_primary, 0.18 if dark else 0.22))
    border_secondary = ov.get('border_secondary', mix(main_panel_bg, text_primary, 0.12 if dark else 0.14))
    divider = ov.get('divider', mix(sidebar_bg, text_primary, 0.14 if dark else 0.16))
    accent_hover = ov.get('accent_hover', mix(accent, '#FFFFFF' if dark else '#000000', 0.14))
    accent_pressed = ov.get('accent_pressed', mix(accent, '#000000', 0.16))
    text_secondary = ov.get('text_secondary', mix(text_primary, text_muted, 0.32))
    text_disabled = ov.get('text_disabled', mix(text_muted, main_panel_bg, 0.35))

    status_ok = ov.get('status_ok', '#3FB950' if dark else '#16A34A')
    status_warn = ov.get('status_warn', '#D8A657' if dark else '#D97706')
    status_err = ov.get('status_err', '#EA6962' if dark else '#DC2626')
    status_info = ov.get('status_info', '#60A5FA' if dark else '#2563EB')

    card_bg = ov.get('card_bg', mix(main_panel_bg, input_bg, 0.52))
    popup_bg = ov.get('popup_bg', card_bg)
    modal_bg = ov.get('modal_bg', mix(main_panel_bg, sidebar_bg, 0.35))
    title_bar_bg = ov.get('title_bar_bg', sidebar_bg)
    header_bg = ov.get('header_bg', title_bar_bg)
    window_frame = ov.get('window_frame', header_bg)
    window_top_edge = ov.get('window_top_edge', header_bg)
    header_secondary = ov.get('header_secondary', main_panel_bg)
    header_btn_bg = ov.get('header_btn_bg', card_bg)
    header_btn_hover = ov.get('header_btn_hover', hover_bg)
    header_btn_pressed = ov.get('header_btn_pressed', mix(hover_bg, text_primary, 0.08 if dark else 0.10))
    header_icon = ov.get('header_icon', text_secondary)
    header_icon_hover = ov.get('header_icon_hover', text_primary)
    header_divider = ov.get('header_divider', divider)
    badge_bg = ov.get('badge_bg', header_secondary)
    secondary_panel_bg = ov.get('secondary_panel_bg', mix(main_panel_bg, sidebar_bg, 0.35))
    toolbar_bg = ov.get('toolbar_bg', mix(main_panel_bg, sidebar_bg, 0.45))
    footer_bg = ov.get('footer_bg', sidebar_bg)

    timeline_bg = ov.get('timeline_bg', mix(app_bg, main_panel_bg, 0.55))
    timeline_toolbar = ov.get('timeline_toolbar', sidebar_bg)
    timeline_ruler = ov.get('timeline_ruler', mix(timeline_bg, main_panel_bg, 0.45))
    ruler_text = ov.get('ruler_text', text_muted)
    track_bg = ov.get('track_bg', mix(timeline_bg, main_panel_bg, 0.65))
    track_bg_alt = ov.get('track_bg_alt', mix(track_bg, input_bg, 0.25))
    track_header = ov.get('track_header', mix(main_panel_bg, input_bg, 0.35))
    track_header_active = ov.get('track_header_active', accent_bg)
    track_hover = ov.get('track_hover', hover_bg)
    track_selected = ov.get('track_selected', accent_bg)
    track_divider = ov.get('track_divider', border_secondary)
    playhead = ov.get('playhead', accent)
    playhead_handle = ov.get('playhead_handle', accent)
    preview_bg = ov.get('preview_bg', '#151515' if dark else '#1E2229')
    preview_empty_bg = ov.get('preview_empty_bg', mix(preview_bg, main_panel_bg, 0.22) if dark else '#262B35')

    clip_sub_a = ov.get('clip_sub_a', mix(main_panel_bg, status_ok, 0.48 if dark else 0.38))
    clip_sub_a_edge = ov.get('clip_sub_a_edge', status_ok)
    clip_sub_b = ov.get('clip_sub_b', mix(main_panel_bg, accent, 0.50 if dark else 0.40))
    clip_sub_b_edge = ov.get('clip_sub_b_edge', accent)
    clip_video = ov.get('clip_video', mix(main_panel_bg, status_info, 0.36 if dark else 0.28))
    clip_video_edge = ov.get('clip_video_edge', status_info)
    clip_audio = ov.get('clip_audio', mix(main_panel_bg, status_ok, 0.34 if dark else 0.26))
    clip_audio_edge = ov.get('clip_audio_edge', status_ok)
    waveform = ov.get('waveform', mix(status_ok, '#FFFFFF' if dark else '#111111', 0.32))
    waveform_video = ov.get('waveform_video', mix(status_info, '#FFFFFF' if dark else '#111111', 0.35))
    clip_label_bg = ov.get('clip_label_bg', mix(app_bg, '#000000', 0.25) if dark else mix(text_primary, app_bg, 0.15))
    clip_label_fg = ov.get('clip_label_fg', '#F8F8F2' if dark else '#FFFFFF')

    clip_other = {
        'T1': mix(main_panel_bg, accent, 0.55),
        'S1': clip_video,
        'S2': clip_sub_b,
        'V1': clip_video,
        'V2': mix(main_panel_bg, status_warn, 0.48),
        'C1': mix(main_panel_bg, status_err, 0.45),
        'F1': mix(main_panel_bg, status_info, 0.45),
        'A1': clip_audio,
        'A2': clip_video,
        'A3': mix(main_panel_bg, status_warn, 0.42),
    }

    p = {
        # Legacy keys (kept 100% compatible with existing code & test_themes.py)
        'RED': accent,
        'BG': app_bg,
        'BAR': sidebar_bg,
        'PANEL': main_panel_bg,
        'FIELD': input_bg,
        'FG': text_primary,
        'DIM': text_muted,
        'INK': ink,
        'HOVER': hover_bg,
        'TINT': accent_bg,
        'EDGE': border_primary,
        'GREEN': status_ok,
        'BLUE': status_info,
        'ACC': accent if dark else mix(accent, '#000000', 0.15),
        'dark': dark,
        # 1. Backgrounds
        'app_bg': app_bg,
        'window_bg': ov.get('window_bg', header_bg),
        'window_frame': window_frame,
        'window_top_edge': window_top_edge,
        'title_bar_bg': header_bg,
        'header_bg': header_bg,
        'header_secondary': header_secondary,
        'header_btn_bg': header_btn_bg,
        'header_btn_hover': header_btn_hover,
        'header_btn_pressed': header_btn_pressed,
        'header_icon': header_icon,
        'header_icon_hover': header_icon_hover,
        'header_divider': header_divider,
        'badge_bg': badge_bg,
        'main_panel_bg': main_panel_bg,
        'secondary_panel_bg': secondary_panel_bg,
        'sidebar_bg': sidebar_bg,
        'toolbar_bg': toolbar_bg,
        'input_bg': input_bg,
        'card_bg': card_bg,
        'popup_bg': popup_bg,
        'modal_bg': modal_bg,
        'timeline_bg': timeline_bg,
        'timeline_toolbar': timeline_toolbar,
        'track_bg': track_bg,
        'track_bg_alt': track_bg_alt,
        'preview_bg': preview_bg,
        'preview_empty_bg': preview_empty_bg,
        'footer_bg': footer_bg,
        # 2. Text
        'text_primary': text_primary,
        'text_secondary': text_secondary,
        'text_muted': text_muted,
        'text_disabled': text_disabled,
        'text_selected': text_primary,
        'text_accent': accent,
        'button_text': text_primary,
        'active_button_text': ov.get('active_button_text', ink),
        'text_placeholder': ov.get('text_placeholder', text_muted),
        # 3. Interactive
        'accent': accent,
        'accent_hover': accent_hover,
        'accent_pressed': accent_pressed,
        'accent_bg': accent_bg,
        'active_bg': ov.get('active_bg', accent_bg),
        'selected_bg': ov.get('selected_bg', accent_bg),
        'hover_bg': hover_bg,
        'focus_border': ov.get('focus_border', accent),
        'selected_border': ov.get('selected_border', accent),
        # 4. Borders
        'border_primary': border_primary,
        'border_secondary': border_secondary,
        'divider': divider,
        'panel_border': ov.get('panel_border', border_primary),
        'input_border': ov.get('input_border', border_primary),
        'popup_border': ov.get('popup_border', border_primary),
        'track_divider': track_divider,
        # 5. Status
        'status_ok': status_ok,
        'status_warn': status_warn,
        'status_err': status_err,
        'status_info': status_info,
        'status_processing': accent,
        'status_pending': text_muted,
        'status_completed': status_ok,
        # 6. Timeline
        'timeline_ruler': timeline_ruler,
        'ruler_text': ruler_text,
        'track_header': track_header,
        'track_header_active': track_header_active,
        'track_hover': track_hover,
        'track_selected': track_selected,
        'playhead': playhead,
        'playhead_handle': playhead_handle,
        'waveform': waveform,
        'waveform_video': waveform_video,
        'clip_border': border_primary,
        'clip_selected': text_primary,
        'snap_indicator': accent,
        'scrollbar_bg': timeline_bg,
        'scrollbar_thumb': border_primary,
        'clip_sub_a': clip_sub_a,
        'clip_sub_a_edge': clip_sub_a_edge,
        'clip_sub_b': clip_sub_b,
        'clip_sub_b_edge': clip_sub_b_edge,
        'clip_video': clip_video,
        'clip_video_edge': clip_video_edge,
        'clip_audio': clip_audio,
        'clip_audio_edge': clip_audio_edge,
        'clip_label_bg': clip_label_bg,
        'clip_label_fg': clip_label_fg,
        'clip_other': clip_other,
        'grid_line': '#E5E7EB' if dark else '#D1D5DB',
        'tooltip_bg': popup_bg,
        'tooltip_fg': text_primary,
    }
    return p


def load_config(path=None):
    """Load full theme + appearance + layout configuration safely."""
    path = location() if path is None else Path(path)
    default_cfg = {
        'name': DEFAULT,
        'colors': {},
        'density': 'standard',
        'font_family': 'Segoe UI',
        'font_size': 12,
        'icon_size': 18,
        'icon_cfg': {
            'style': 'long_shadow',
            'color_mode': 'adaptive',
            'sidebar_size': 32,
            'shadow_pct': 22,
            'saturation_pct': 100,
            'brightness_pct': 0,
            'show_labels': True,
            'hover_effect': True,
            'show_tooltips': True,
            'sync_theme': True,
        },
        'layout': {},
        'custom_themes': {},
    }
    try:
        raw = json.loads(Path(path).read_text(encoding='utf8'))
        if not isinstance(raw, dict):
            return default_cfg
    except Exception:
        return default_cfg

    custom_themes = {}
    if isinstance(raw.get('custom_themes'), dict):
        for k, v in raw['custom_themes'].items():
            if isinstance(k, str) and isinstance(v, dict) and k not in PRESETS:
                cols = {ck: cv for ck, cv in (v.get('colors') or {}).items() if is_valid_hex(cv)}
                custom_themes[k] = {'base': v.get('base', DEFAULT), 'colors': cols}

    name = raw.get('name', DEFAULT)
    if name not in PRESETS and name not in custom_themes:
        name = DEFAULT

    colors = {}
    if isinstance(raw.get('colors'), dict):
        for k, v in raw['colors'].items():
            if is_valid_hex(v):
                colors[k] = v

    density = raw.get('density', 'standard')
    if density not in DENSITIES:
        density = 'standard'

    font_family = str(raw.get('font_family') or 'Segoe UI').strip() or 'Segoe UI'
    try:
        font_size = max(10, min(16, int(raw.get('font_size', 12))))
    except Exception:
        font_size = 12
    try:
        icon_size = max(14, min(24, int(raw.get('icon_size', 18))))
    except Exception:
        icon_size = 18

    layout = {}
    if isinstance(raw.get('layout'), dict):
        for k in ('left_w', 'right_w', 'timeline_h'):
            val = raw['layout'].get(k)
            if isinstance(val, (int, float)) and val > 40:
                layout[k] = int(val)

    icon_cfg = dict(default_cfg['icon_cfg'])
    if isinstance(raw.get('icon_cfg'), dict):
        for k in icon_cfg:
            if k in raw['icon_cfg']:
                icon_cfg[k] = raw['icon_cfg'][k]

    return {
        'name': name,
        'colors': colors,
        'density': density,
        'font_family': font_family,
        'font_size': font_size,
        'icon_size': icon_size,
        'icon_cfg': icon_cfg,
        'layout': layout,
        'custom_themes': custom_themes,
    }


def save_config(cfg, path=None):
    """Persist theme/appearance config safely (never stores API keys or secrets)."""
    path = location() if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe = {
        'name': cfg.get('name', DEFAULT),
        'colors': {k: v for k, v in (cfg.get('colors') or {}).items() if is_valid_hex(v)},
        'density': cfg.get('density', 'standard') if cfg.get('density') in DENSITIES else 'standard',
        'font_family': str(cfg.get('font_family') or 'Segoe UI').strip() or 'Segoe UI',
        'font_size': max(10, min(16, int(cfg.get('font_size', 12)))),
        'icon_size': max(14, min(24, int(cfg.get('icon_size', 18)))),
        'icon_cfg': cfg.get('icon_cfg') if isinstance(cfg.get('icon_cfg'), dict) else {},
        'layout': {k: int(v) for k, v in (cfg.get('layout') or {}).items() if k in ('left_w', 'right_w', 'timeline_h') and isinstance(v, (int, float)) and v > 40},
        'custom_themes': cfg.get('custom_themes') or {},
    }
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(path)


def load(path=None):
    """Backward-compatible loader returning (name, colors)."""
    cfg = load_config(path)
    return cfg['name'], cfg['colors']


def save(name, custom=None, path=None):
    """Backward-compatible saver preserving density/layout/custom_themes."""
    cfg = load_config(path)
    cfg['name'] = name
    cfg['colors'] = custom or {}
    save_config(cfg, path)


def _hex_to_colorref(h):
    r, g, b = rgb(h)
    return (b << 16) | (g << 8) | r


def apply_windows_titlebar(win, dark, header_hex=None):
    """Sync Windows 10/11 native DWM dark mode, border color (34), and caption color (35)
    with the active Theme's exact header_bg — eliminates dark/purple top-edge seams."""
    if sys.platform != 'win32':
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        if not hwnd:
            hwnd = win.winfo_id()
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwm(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        if header_hex and is_valid_hex(header_hex):
            cref = ctypes.c_uint32(_hex_to_colorref(header_hex))
            dwm(hwnd, 34, ctypes.byref(cref), ctypes.sizeof(cref))  # DWMWA_BORDER_COLOR
            dwm(hwnd, 35, ctypes.byref(cref), ctypes.sizeof(cref))  # DWMWA_CAPTION_COLOR
    except Exception:
        pass


class ThemeManager:
    """Centralized role-based theme registry with zero reverse-hex guessing."""

    def __init__(self, root, path=None):
        self.root = root
        self.path = location() if path is None else Path(path)
        self.cfg = load_config(self.path)
        self.name = self.cfg['name']
        self.custom = dict(self.cfg['colors'])
        self.density = self.cfg['density']
        self.font_family = self.cfg.get('font_family', 'Segoe UI')
        self.font_size = self.cfg['font_size']
        self.icon_size = self.cfg['icon_size']
        self.icon_cfg = dict(self.cfg.get('icon_cfg') or {})
        self.layout = dict(self.cfg['layout'])
        self.custom_themes = copy.deepcopy(self.cfg['custom_themes'])
        self.colors = palette(self.name, self.custom, self.custom_themes)
        # widget -> dict(option_name -> role_key)
        self._widgets = {}
        # list of (owner_widget_or_None, callback)
        self._subscribers = []
        # tracked Toplevel windows for Windows dark titlebar sync
        self._windows = [root]

    @property
    def metrics(self):
        return DENSITY_METRICS.get(self.density, DENSITY_METRICS['standard'])

    def get(self, role, fallback=None):
        return self.colors.get(role, fallback if fallback is not None else self.colors['main_panel_bg'])

    def track_window(self, win):
        if win not in self._windows:
            self._windows.append(win)
        apply_windows_titlebar(win, self.colors['dark'], self.colors.get('header_bg'))
        try:
            import version_info as _vi
            _vi.apply_win32_window_icon(win, set_default=False)
        except Exception:
            pass

    def register(self, widget, **roles):
        """Bind a Tk widget's visual options to semantic role names and apply immediately."""
        if not roles:
            return widget
        existing = self._widgets.get(widget)
        if existing is None:
            self._widgets[widget] = dict(roles)
        else:
            existing.update(roles)
        self._apply_widget(widget, self._widgets[widget])
        return widget

    def rebind(self, widget, **roles):
        """Update role bindings on an already-registered widget and apply immediately."""
        return self.register(widget, **roles)

    def unregister(self, widget):
        self._widgets.pop(widget, None)

    def subscribe(self, callback, owner=None):
        for o, cb in self._subscribers:
            if cb is callback and o is owner:
                return
        self._subscribers.append((owner, callback))

    def unsubscribe(self, callback):
        self._subscribers = [(o, cb) for o, cb in self._subscribers if cb is not callback]

    def prune(self):
        """Remove destroyed widgets and dead subscribers to prevent memory leaks."""
        dead = []
        for w in list(self._widgets.keys()):
            try:
                if not w.winfo_exists():
                    dead.append(w)
            except Exception:
                dead.append(w)
        for w in dead:
            self._widgets.pop(w, None)

        alive_subs = []
        for owner, cb in self._subscribers:
            if owner is not None:
                try:
                    if not owner.winfo_exists():
                        continue
                except Exception:
                    continue
            alive_subs.append((owner, cb))
        self._subscribers = alive_subs

        alive_wins = []
        for win in self._windows:
            try:
                if win.winfo_exists():
                    alive_wins.append(win)
            except Exception:
                continue
        self._windows = alive_wins

    def _apply_widget(self, widget, roles):
        p = self.colors
        cfg = {}
        for opt, role in roles.items():
            if role in p:
                cfg[opt] = p[role]
            elif isinstance(role, str) and role.startswith('#'):
                cfg[opt] = role
        if cfg:
            try:
                widget.configure(**cfg)
            except tk.TclError:
                for k, v in cfg.items():
                    try:
                        widget.configure(**{k: v})
                    except tk.TclError:
                        pass

    def apply_ttk(self):
        p = self.colors
        st = ttk.Style(self.root)
        try:
            if st.theme_use() != 'clam':
                st.theme_use('clam')
        except tk.TclError:
            pass
        st.configure(
            'TCombobox',
            fieldbackground=p['input_bg'],
            background=p['card_bg'],
            foreground=p['text_primary'],
            arrowcolor=p['text_muted'],
            bordercolor=p['input_border'],
            lightcolor=p['input_bg'],
            darkcolor=p['input_bg'],
            selectbackground=p['selected_bg'],
            selectforeground=p['text_primary'],
        )
        st.map(
            'TCombobox',
            fieldbackground=[('readonly', p['input_bg']), ('active', p['hover_bg'])],
            foreground=[('readonly', p['text_primary']), ('disabled', p['text_disabled'])],
            bordercolor=[('focus', p['focus_border'])],
        )
        st.configure(
            'TScrollbar',
            background=p['scrollbar_thumb'],
            troughcolor=p['scrollbar_bg'],
            bordercolor=p['scrollbar_bg'],
            arrowcolor=p['text_muted'],
            relief='flat',
        )
        st.map(
            'TScrollbar',
            background=[('active', p['accent']), ('pressed', p['accent_pressed'])],
        )
        st.configure(
            'TProgressbar',
            background=p['accent'],
            troughcolor=p['input_bg'],
            bordercolor=p['border_secondary'],
            lightcolor=p['accent'],
            darkcolor=p['accent'],
        )
        st.configure(
            'TScale',
            background=p['main_panel_bg'],
            troughcolor=p['input_bg'],
            bordercolor=p['border_secondary'],
            sliderthickness=13,
        )
        st.map('TScale', background=[('active', p['main_panel_bg'])])
        st.configure(
            'TPanedwindow',
            background=p['divider'],
        )
        # Dropdown listbox colors for Combobox
        try:
            self.root.option_add('*TCombobox*Listbox.background', p['popup_bg'])
            self.root.option_add('*TCombobox*Listbox.foreground', p['text_primary'])
            self.root.option_add('*TCombobox*Listbox.selectBackground', p['accent'])
            self.root.option_add('*TCombobox*Listbox.selectForeground', p['active_button_text'])
            self.root.option_add('*Menu.background', p['popup_bg'])
            self.root.option_add('*Menu.foreground', p['text_primary'])
            self.root.option_add('*Menu.activeBackground', p['accent'])
            self.root.option_add('*Menu.activeForeground', p['active_button_text'])
        except tk.TclError:
            pass

    def apply(self, name=None, custom=None, density=None, font_size=None, font_family=None, icon_size=None, icon_cfg=None, save_now=True):
        if name is not None:
            if name in PRESETS or name in self.custom_themes:
                self.name = name
            else:
                self.name = DEFAULT
        if custom is not None:
            self.custom = {k: v for k, v in custom.items() if is_valid_hex(v)}
        if density in DENSITIES:
            self.density = density
        if font_family is not None and str(font_family).strip():
            self.font_family = str(font_family).strip()
        if font_size is not None:
            self.font_size = max(10, min(16, int(font_size)))
        if icon_size is not None:
            self.icon_size = max(14, min(24, int(icon_size)))
        if isinstance(icon_cfg, dict):
            self.icon_cfg.update(icon_cfg)

        self.colors = palette(self.name, self.custom, self.custom_themes)
        self.prune()
        self.apply_ttk()

        for w, roles in list(self._widgets.items()):
            self._apply_widget(w, roles)

        for win in list(self._windows):
            apply_windows_titlebar(win, self.colors['dark'], self.colors.get('header_bg'))

        for _, cb in list(self._subscribers):
            try:
                cb(self.colors)
            except Exception:
                pass

        if save_now:
            self.persist()
        return self.colors

    def save_layout(self, **layout_kw):
        changed = False
        for k, v in layout_kw.items():
            if k in ('left_w', 'right_w', 'timeline_h') and isinstance(v, (int, float)) and v > 40:
                iv = int(v)
                if self.layout.get(k) != iv:
                    self.layout[k] = iv
                    changed = True
        if changed:
            self.persist()

    def save_custom_theme(self, theme_name, colors=None):
        theme_name = (theme_name or '').strip()
        if not theme_name or theme_name in PRESETS:
            return False
        cols = dict(self.custom if colors is None else colors)
        self.custom_themes[theme_name] = {
            'base': self.name if self.name in PRESETS else DEFAULT,
            'colors': cols,
        }
        self.name = theme_name
        self.custom = {}
        self.persist()
        return True

    def persist(self):
        self.cfg = {
            'name': self.name,
            'colors': dict(self.custom),
            'density': self.density,
            'font_family': self.font_family,
            'font_size': self.font_size,
            'icon_size': self.icon_size,
            'icon_cfg': dict(self.icon_cfg),
            'layout': dict(self.layout),
            'custom_themes': copy.deepcopy(self.custom_themes),
        }
        save_config(self.cfg, self.path)


def popup(ui):
    """2-column 16-theme picker popup (+ custom themes) with live active state & screen clamp."""
    old = getattr(ui, 'picker', None) or getattr(ui, 'theme_pop', None)
    if old and old.winfo_exists():
        old.destroy()
        ui.picker = ui.theme_pop = None
        return

    p = ui.palette
    w = tk.Toplevel(ui.r)
    w.overrideredirect(True)
    w.configure(bg=p['popup_border'])
    w.attributes('-topmost', True)
    ui.picker = ui.theme_pop = w

    inner = tk.Frame(w, bg=p['popup_bg'], padx=10, pady=9)
    inner.pack(fill='both', expand=True, padx=1, pady=1)

    def pick(name):
        w.destroy()
        ui.picker = ui.theme_pop = None
        ui.theme_change(name, {})

    def section(title, names):
        tk.Label(inner, text=title, bg=p['popup_bg'], fg=p['text_muted'],
                 font=('Segoe UI', -10, 'bold'), anchor='w').pack(fill='x', pady=(4, 3))
        grid = tk.Frame(inner, bg=p['popup_bg'])
        grid.pack(fill='x')
        grid.columnconfigure(0, weight=1, uniform='th')
        grid.columnconfigure(1, weight=1, uniform='th')
        for i, name in enumerate(names):
            c = palette(name, None, getattr(ui, 'tm', None).custom_themes if hasattr(ui, 'tm') else None)
            active = (name == ui.theme)
            row_bg = p['selected_bg'] if active else p['card_bg']
            border_c = p['accent'] if active else p['border_secondary']
            outer = tk.Frame(grid, bg=border_c, padx=1, pady=1)
            outer.grid(row=i // 2, column=i % 2, sticky='ew', padx=3, pady=2)
            row = tk.Frame(outer, bg=row_bg, cursor='hand2', padx=6, pady=4)
            row.pack(fill='both', expand=True)

            # Swatch dot (accent + background preview)
            sw = tk.Canvas(row, width=16, height=12, bg=row_bg, highlightthickness=0, bd=0)
            sw.pack(side='left', padx=(0, 6))
            sw.create_rectangle(1, 2, 9, 10, fill=c['app_bg'], outline=c['border_primary'])
            sw.create_oval(7, 2, 15, 10, fill=c['accent'], outline='')

            lbl_text = ('✓ ' if active else '') + name
            lbl = tk.Label(row, text=lbl_text, bg=row_bg,
                           fg=p['accent'] if active else p['text_primary'],
                           font=('Segoe UI', -11, 'bold' if active else 'normal'),
                           anchor='w')
            lbl.pack(side='left', fill='x', expand=True)

            def _bind(el, nm=name, r_w=row, sw_w=sw, lb_w=lbl, is_act=active):
                el.bind('<Button-1>', lambda e, n=nm: pick(n))
                if not is_act:
                    el.bind('<Enter>', lambda e: (r_w.configure(bg=p['hover_bg']), sw_w.configure(bg=p['hover_bg']), lb_w.configure(bg=p['hover_bg'])))
                    el.bind('<Leave>', lambda e: (r_w.configure(bg=row_bg), sw_w.configure(bg=row_bg), lb_w.configure(bg=row_bg)))

            for el in (outer, row, sw, lbl):
                _bind(el)

    section('CHẾ ĐỘ TỐI (13)', DARK_PRESETS)
    section('CHẾ ĐỘ SÁNG (3)', LIGHT_PRESETS)

    tm = getattr(ui, 'tm', None)
    if tm and tm.custom_themes:
        section('TÙY CHỈNH ĐÃ LƯU', sorted(tm.custom_themes.keys()))

    tk.Frame(inner, bg=p['divider'], height=1).pack(fill='x', pady=(8, 7))
    btn_custom = tk.Button(
        inner, text='⚙  Tùy chỉnh màu & phong cách...',
        command=lambda: (w.destroy(), setattr(ui, 'theme_pop', None), custom_dialog(ui)),
        bg=p['accent'], fg=p['active_button_text'],
        activebackground=p['accent_hover'], activeforeground=p['active_button_text'],
        bd=0, relief='flat', pady=6, cursor='hand2',
        font=('Segoe UI', -11, 'bold'),
    )
    btn_custom.pack(fill='x')

    w.update_idletasks()
    pop_w = max(325, w.winfo_reqwidth())
    pop_h = w.winfo_reqheight()
    btn_ref = ui.theme_btn
    x = btn_ref.winfo_rootx() + btn_ref.winfo_width() - pop_w
    y = btn_ref.winfo_rooty() + btn_ref.winfo_height() + 4
    sw_scr, sh_scr = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
    x = max(8, min(x, sw_scr - pop_w - 8))
    if y + pop_h > sh_scr - 8:
        y = max(8, btn_ref.winfo_rooty() - pop_h - 4)
    w.geometry(f'{pop_w}x{pop_h}+{x}+{y}')

    def close_if_outside(event=None):
        if not w.winfo_exists():
            return
        if event is not None:
            rx, ry = event.x_root, event.y_root
            wx, wy = w.winfo_rootx(), w.winfo_rooty()
            if wx <= rx <= wx + w.winfo_width() and wy <= ry <= wy + w.winfo_height():
                return
        w.destroy()
        ui.theme_pop = None

    w.bind('<Escape>', lambda e: (w.destroy(), setattr(ui, 'theme_pop', None)))
    w.bind('<FocusOut>', lambda e: w.after(80, lambda: (w.destroy(), setattr(ui, 'theme_pop', None)) if w.winfo_exists() and w.focus_get() is None else None))
    w.focus_set()


def custom_dialog(ui):
    """Full 'Tùy chỉnh màu & phong cách' dialog with 10 role pickers, density, font/icon size, live preview, save custom theme."""
    existing = getattr(ui, 'custom_win', None)
    if existing and existing.winfo_exists():
        existing.lift()
        return

    tm = getattr(ui, 'tm', None)
    orig_name = ui.theme
    orig_custom = dict(ui.custom)
    orig_density = tm.density if tm else 'standard'
    orig_font = tm.font_size if tm else 12
    orig_icon = tm.icon_size if tm else 18
    orig_icon_cfg = dict(getattr(tm, 'icon_cfg', {}) or {})

    draft_custom = dict(orig_custom)
    draft_density = tk.StringVar(value=orig_density)
    draft_font = tk.IntVar(value=orig_font)
    draft_icon = tk.IntVar(value=orig_icon)
    draft_style = tk.StringVar(value=orig_icon_cfg.get('style', 'long_shadow'))
    draft_cmode = tk.StringVar(value=orig_icon_cfg.get('color_mode', 'adaptive'))
    draft_sb_sz = tk.IntVar(value=orig_icon_cfg.get('sidebar_size', 32))
    draft_sh_pct = tk.IntVar(value=orig_icon_cfg.get('shadow_pct', 22))
    draft_sat_pct = tk.IntVar(value=orig_icon_cfg.get('saturation_pct', 100))
    live_var = tk.BooleanVar(value=True)
    applied = [False]

    p = ui.palette
    w = tk.Toplevel(ui.r)
    w.title('Tùy chỉnh màu & phong cách — TunVN')
    w.configure(bg=p['modal_bg'])
    w.resizable(False, False)
    w.transient(ui.r)
    ui.custom_win = w
    if tm:
        tm.track_window(w)

    wrap = tk.Frame(w, bg=p['modal_bg'], padx=14, pady=12)
    wrap.pack(fill='both', expand=True)

    tk.Label(wrap, text='Tùy chỉnh màu sắc theo vai trò', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI', -13, 'bold')).pack(anchor='w', pady=(0, 8))

    color_roles = [
        ('accent', 'Màu điểm nhấn (Accent)'),
        ('app_bg', 'Màu nền ứng dụng'),
        ('main_panel_bg', 'Màu bảng chính'),
        ('sidebar_bg', 'Màu thanh bên / tiêu đề'),
        ('card_bg', 'Màu thẻ (Card)'),
        ('input_bg', 'Màu ô nhập liệu'),
        ('text_primary', 'Màu chữ chính'),
        ('text_muted', 'Màu chữ phụ'),
        ('border_primary', 'Màu đường viền'),
        ('timeline_bg', 'Màu nền Timeline'),
        ('playhead', 'Màu Playhead'),
    ]

    grid = tk.Frame(wrap, bg=p['modal_bg'])
    grid.pack(fill='x')
    swatches = {}

    def _draft_icon_cfg():
        return {
            'style': draft_style.get(),
            'color_mode': draft_cmode.get(),
            'sidebar_size': int(draft_sb_sz.get()),
            'shadow_pct': int(draft_sh_pct.get()),
            'saturation_pct': int(draft_sat_pct.get()),
        }

    def refresh_preview():
        if live_var.get():
            ui.theme_change(
                orig_name, draft_custom,
                density=draft_density.get(),
                font_size=draft_font.get(),
                font_family=draft_font_family.get(),
                icon_size=draft_icon.get(),
                icon_cfg=_draft_icon_cfg(),
                save_now=False,
            )

    def refresh_swatches():
        cur = palette(orig_name, draft_custom, tm.custom_themes if tm else None)
        for rk, btn_w in swatches.items():
            val = cur[rk]
            btn_w.configure(
                bg=val,
                fg='#181818' if luma(val) > 152 else '#FFFFFF',
                text=val.upper(),
            )

    for idx, (role_key, label_txt) in enumerate(color_roles):
        col = idx % 2
        row = idx // 2
        cell = tk.Frame(grid, bg=p['modal_bg'])
        cell.grid(row=row, column=col, sticky='ew', padx=(0 if col == 0 else 12, 0), pady=3)
        tk.Label(cell, text=label_txt, bg=p['modal_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11), width=20, anchor='w').pack(side='left')
        cur_val = ui.palette[role_key]

        def pick_color(rk=role_key):
            cur_p = palette(orig_name, draft_custom, tm.custom_themes if tm else None)
            chosen = colorchooser.askcolor(cur_p[rk], parent=w, title=f'Chọn màu: {rk}')[1]
            if chosen:
                draft_custom[rk] = chosen
                refresh_swatches()
                refresh_preview()

        b = tk.Button(
            cell, text=cur_val.upper(), width=9, command=pick_color,
            bg=cur_val, fg='#181818' if luma(cur_val) > 152 else '#FFFFFF',
            bd=0, relief='flat', pady=3, cursor='hand2', font=('Consolas', -11),
        )
        b.pack(side='right')
        swatches[role_key] = b

    tk.Frame(wrap, bg=p['divider'], height=1).pack(fill='x', pady=10)

    # Density & sizing section
    tk.Label(wrap, text='Mật độ giao diện & kích thước', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI', -12, 'bold')).pack(anchor='w', pady=(0, 6))

    d_row = tk.Frame(wrap, bg=p['modal_bg'])
    d_row.pack(fill='x', pady=3)
    tk.Label(d_row, text='Mật độ:', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    for dk in DENSITIES:
        tk.Radiobutton(
            d_row, text=DENSITY_LABELS[dk], variable=draft_density, value=dk,
            command=refresh_preview,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'],
            font=('Segoe UI', -11),
        ).pack(side='left', padx=6)

    orig_font_family = getattr(tm, 'font_family', 'Segoe UI')
    draft_font_family = tk.StringVar(value=orig_font_family)
    f_row = tk.Frame(wrap, bg=p['modal_bg'])
    f_row.pack(fill='x', pady=3)
    tk.Label(f_row, text='Font chủ đề:', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    font_choices = getattr(ui, 'fonts', None) or ['Segoe UI', 'Arial', 'Tahoma', 'Calibri', 'Inter', 'Roboto']
    fcb = ttk.Combobox(f_row, textvariable=draft_font_family, values=font_choices, width=22, state='normal')
    fcb.pack(side='left', padx=(0, 8))
    fcb.bind('<<ComboboxSelected>>', lambda _e: refresh_preview())
    fcb.bind('<Return>', lambda _e: refresh_preview())
    fcb.bind('<FocusOut>', lambda _e: refresh_preview())

    s_row = tk.Frame(wrap, bg=p['modal_bg'])
    s_row.pack(fill='x', pady=3)
    tk.Label(s_row, text='Cỡ chữ (px):', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    tk.Spinbox(s_row, from_=10, to=16, textvariable=draft_font, width=5,
               command=refresh_preview, bg=p['input_bg'], fg=p['text_primary'],
               buttonbackground=p['card_bg'], bd=0).pack(side='left', padx=(0, 16))
    tk.Label(s_row, text='Cỡ icon (px):', bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    tk.Spinbox(s_row, from_=14, to=24, textvariable=draft_icon, width=5,
               command=refresh_preview, bg=p['input_bg'], fg=p['text_primary'],
               buttonbackground=p['card_bg'], bd=0).pack(side='left')

    tk.Frame(wrap, bg=p['divider'], height=1).pack(fill='x', pady=8)
    tk.Label(wrap, text='Phong cách biểu tượng (Flat Circular & Long Shadow)', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI', -12, 'bold')).pack(anchor='w', pady=(0, 5))

    ic_r1 = tk.Frame(wrap, bg=p['modal_bg'])
    ic_r1.pack(fill='x', pady=2)
    tk.Label(ic_r1, text='Chế độ màu:', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    for cm_val, cm_lbl in (('adaptive', 'Màu thích ứng'), ('accent', 'Đồng bộ Theme'), ('monochrome', 'Đơn sắc')):
        tk.Radiobutton(
            ic_r1, text=cm_lbl, variable=draft_cmode, value=cm_val, command=refresh_preview,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'], font=('Segoe UI', -10),
        ).pack(side='left', padx=4)

    ic_r2 = tk.Frame(wrap, bg=p['modal_bg'])
    ic_r2.pack(fill='x', pady=2)
    tk.Label(ic_r2, text='Kiểu icon:', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -11), width=12, anchor='w').pack(side='left')
    for st_val, st_lbl in (('long_shadow', 'Long Shadow'), ('flat_circular', 'Flat Tròn'), ('outline', 'Outline')):
        tk.Radiobutton(
            ic_r2, text=st_lbl, variable=draft_style, value=st_val, command=refresh_preview,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'], font=('Segoe UI', -10),
        ).pack(side='left', padx=4)

    ic_r3 = tk.Frame(wrap, bg=p['modal_bg'])
    ic_r3.pack(fill='x', pady=2)
    tk.Label(ic_r3, text='Sidebar (px):', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), width=11, anchor='w').pack(side='left')
    tk.Spinbox(ic_r3, values=(24, 28, 32, 36, 40), textvariable=draft_sb_sz, width=4, command=refresh_preview,
               bg=p['input_bg'], fg=p['text_primary'], buttonbackground=p['card_bg'], bd=0).pack(side='left', padx=(0, 10))
    tk.Label(ic_r3, text='Bóng %:', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
    tk.Spinbox(ic_r3, from_=0, to=35, textvariable=draft_sh_pct, width=4, command=refresh_preview,
               bg=p['input_bg'], fg=p['text_primary'], buttonbackground=p['card_bg'], bd=0).pack(side='left', padx=(3, 10))
    tk.Label(ic_r3, text='Bão hòa %:', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
    tk.Spinbox(ic_r3, from_=0, to=120, increment=10, textvariable=draft_sat_pct, width=4, command=refresh_preview,
               bg=p['input_bg'], fg=p['text_primary'], buttonbackground=p['card_bg'], bd=0).pack(side='left', padx=3)

    tk.Checkbutton(
        wrap, text='Xem trước trực tiếp (Live Preview)', variable=live_var,
        command=refresh_preview,
        bg=p['modal_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
        activebackground=p['modal_bg'], activeforeground=p['text_primary'],
        font=('Segoe UI', -11),
    ).pack(anchor='w', pady=(6, 4))

    tk.Frame(wrap, bg=p['divider'], height=1).pack(fill='x', pady=8)

    foot = tk.Frame(wrap, bg=p['modal_bg'])
    foot.pack(fill='x')

    def do_reset():
        draft_custom.clear()
        draft_density.set('standard')
        draft_font.set(12)
        draft_icon.set(18)
        draft_style.set('long_shadow')
        draft_cmode.set('adaptive')
        draft_sb_sz.set(32)
        draft_sh_pct.set(22)
        draft_sat_pct.set(100)
        refresh_swatches()
        refresh_preview()

    def do_save_preset():
        new_name = simpledialog.askstring(
            'Lưu Theme tùy chỉnh',
            'Nhập tên Theme mới (không trùng 16 Theme mặc định):',
            parent=w,
        )
        if not new_name:
            return
        new_name = new_name.strip()
        if new_name in PRESETS:
            ui.status('Không được ghi đè Theme mặc định: ' + new_name)
            return
        if tm and tm.save_custom_theme(new_name, draft_custom):
            applied[0] = True
            ui.theme_change(
                new_name, {},
                density=draft_density.get(),
                font_size=draft_font.get(),
                font_family=draft_font_family.get(),
                icon_size=draft_icon.get(),
                save_now=True,
            )
            w.destroy()
            ui.custom_win = None

    def do_cancel():
        if not applied[0]:
            ui.theme_change(
                orig_name, orig_custom,
                density=orig_density,
                font_size=orig_font,
                font_family=orig_font_family,
                icon_size=orig_icon,
                icon_cfg=orig_icon_cfg,
                save_now=False,
            )
        w.destroy()
        ui.custom_win = None

    def do_apply():
        applied[0] = True
        ui.theme_change(
            orig_name, draft_custom,
            density=draft_density.get(),
            font_size=draft_font.get(),
            font_family=draft_font_family.get(),
            icon_size=draft_icon.get(),
            icon_cfg=_draft_icon_cfg(),
            save_now=True,
        )
        w.destroy()
        ui.custom_win = None

    w.protocol('WM_DELETE_WINDOW', do_cancel)

    def mbtn(text, cmd, accent=False, side='left'):
        tk.Button(
            foot, text=text, command=cmd,
            bg=p['accent'] if accent else p['card_bg'],
            fg=p['active_button_text'] if accent else p['text_primary'],
            activebackground=p['accent_hover'] if accent else p['hover_bg'],
            activeforeground=p['active_button_text'] if accent else p['text_primary'],
            bd=0, relief='flat', padx=10, pady=5, cursor='hand2',
            font=('Segoe UI', -11, 'bold' if accent else 'normal'),
        ).pack(side=side, padx=3)

    mbtn('Khôi phục mặc định', do_reset, False, 'left')
    mbtn('Lưu thành Theme mới', do_save_preset, False, 'left')
    mbtn('Áp dụng', do_apply, True, 'right')
    mbtn('Hủy', do_cancel, False, 'right')
