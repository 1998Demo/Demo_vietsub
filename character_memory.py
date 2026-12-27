"""DM Tun VN • Per-Video Character & Pronoun Memory Store (§09, §16).
- Stores characters (id, orig_name, vi_name, gender, age_rel, role, voice, confidence)
  and pairwise pronoun rules (speaker -> listener: relation, pronoun_rule).
- Sends ONLY characters/rules relevant to the current batch to avoid prompt bloat.
- Automatically cleared on Workspace Reset, while preserving user-saved personal presets."""
import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb, ttk

PRESETS_PATH = Path.home() / '.dm_editor' / 'character_presets.json'


class CharacterMemoryStore:
    """In-memory per-session Character & Pronoun Memory with optional user preset persistence."""

    def __init__(self):
        self.characters = {}   # cid -> dict
        self.relations = []    # list of dict(from_id, to_id, relation, rule, confidence)

    def reset_session(self):
        """Clear per-video character memory on Workspace Reset (§09)."""
        self.characters.clear()
        self.relations.clear()

    def upsert_character(self, cid, orig_name='', vi_name='', gender='', age_rel='', role='', voice='', confidence='user'):
        key = str(cid or vi_name or orig_name).strip()
        if not key:
            return
        self.characters[key] = {
            'id': key,
            'orig_name': str(orig_name or '').strip(),
            'vi_name': str(vi_name or key).strip(),
            'gender': str(gender or '').strip(),
            'age_rel': str(age_rel or '').strip(),
            'role': str(role or '').strip(),
            'voice': str(voice or '').strip(),
            'confidence': str(confidence or 'user').strip(),
        }

    def add_relation(self, from_id, to_id, relation='', rule='', confidence='user'):
        f_id = str(from_id or '').strip()
        t_id = str(to_id or '').strip()
        if not f_id or not t_id or not str(rule or '').strip():
            return
        self.relations = [r for r in self.relations if not (r['from_id'] == f_id and r['to_id'] == t_id)]
        self.relations.append({
            'from_id': f_id, 'to_id': t_id,
            'relation': str(relation or '').strip(),
            'rule': str(rule or '').strip(),
            'confidence': str(confidence or 'user').strip(),
        })

    def remove_character(self, cid):
        self.characters.pop(cid, None)
        self.relations = [r for r in self.relations if r['from_id'] != cid and r['to_id'] != cid]

    def fingerprint(self):
        """Stable hash for cache invalidation whenever character/pronoun rules change (§16)."""
        if not self.characters and not self.relations:
            return ''
        raw = json.dumps({'c': self.characters, 'r': self.relations}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]

    def build_batch_context(self, batch_cues):
        """Return ONLY characters and pronoun rules relevant to `batch_cues` (§09)."""
        if not self.characters and not self.relations:
            return {}
        speakers = {(c.get('role') or '').strip() for c in batch_cues if (c.get('role') or '').strip()}
        joined_txt = ' '.join((c.get('text') or '') for c in batch_cues)
        relevant_ids = set()
        for cid, ch in self.characters.items():
            if cid in speakers or ch['vi_name'] in speakers:
                relevant_ids.add(cid)
            elif ch['orig_name'] and ch['orig_name'] in joined_txt:
                relevant_ids.add(cid)
            elif ch['vi_name'] and ch['vi_name'] in joined_txt:
                relevant_ids.add(cid)
        # If no specific match found, include top 6 core user-defined characters
        if not relevant_ids:
            relevant_ids = set(list(self.characters.keys())[:6])

        chars_out = []
        for cid in sorted(relevant_ids):
            ch = self.characters.get(cid)
            if not ch:
                continue
            entry = {'id': ch['id'], 'vi': ch['vi_name']}
            if ch['orig_name']:
                entry['orig'] = ch['orig_name']
            if ch['role']:
                entry['role'] = ch['role']
            if ch['gender']:
                entry['gender'] = ch['gender']
            chars_out.append(entry)

        rels_out = []
        for r in self.relations:
            if r['from_id'] in relevant_ids or r['to_id'] in relevant_ids:
                rels_out.append(f"{r['from_id']} -> {r['to_id']} ({r['relation']}): {r['rule']}")

        out = {}
        if chars_out:
            out['characters'] = chars_out[:12]
        if rels_out:
            out['pronoun_rules'] = rels_out[:16]
        return out

    # ── Personal Preset Save / Load (survives Workspace Reset!) ──
    @staticmethod
    def load_presets():
        if PRESETS_PATH.is_file():
            try:
                data = json.loads(PRESETS_PATH.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def save_as_preset(self, name):
        nm = str(name or '').strip()
        if not nm:
            return
        all_p = self.load_presets()
        all_p[nm] = {'characters': self.characters, 'relations': self.relations}
        PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PRESETS_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(all_p, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(PRESETS_PATH)

    def apply_preset(self, name):
        all_p = self.load_presets()
        item = all_p.get(name)
        if isinstance(item, dict):
            self.characters = dict(item.get('characters') or {})
            self.relations = list(item.get('relations') or [])
            return True
        return False


def open_character_memory_dialog(parent, tm, store):
    """Compact Theme-synced modal to edit per-video characters & pronoun rules (§09)."""
    p = tm.colors
    win = tk.Toplevel(parent, bg=p['modal_bg'])
    win.title('DM | Bộ nhớ nhân vật & Xưng hô')
    win.transient(parent)
    win.grab_set()
    win.geometry('680x480')

    hdr = tk.Frame(win, bg=p['title_bar_bg'], padx=14, pady=9)
    hdr.pack(fill='x')
    tk.Label(hdr, text='👤  Bộ nhớ nhân vật & Xưng hô (Phiên hiện tại)', bg=p['title_bar_bg'],
             fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(side='left')
    tk.Button(hdr, text='✕', command=win.destroy, bg=p['title_bar_bg'], fg=p['text_secondary'],
              bd=0, padx=6, cursor='hand2').pack(side='right')

    body = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=10)
    body.pack(fill='both', expand=True)

    # Characters section
    tk.Label(body, text='Danh sách nhân vật', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
    tv_c = ttk.Treeview(body, columns=('id', 'orig', 'vi', 'role', 'gender'), show='headings', height=5)
    for col, txt, w in [('id', 'ID', 70), ('orig', 'Tên gốc', 110), ('vi', 'Tên Việt', 130), ('role', 'Vai trò', 130), ('gender', 'Giới tính', 80)]:
        tv_c.heading(col, text=txt)
        tv_c.column(col, width=w, stretch=True)
    tv_c.pack(fill='x', pady=(4, 6))

    r_add = tk.Frame(body, bg=p['modal_bg']); r_add.pack(fill='x', pady=(0, 10))
    v_cid, v_orig, v_vi, v_role, v_gen = [tk.StringVar() for _ in range(5)]
    for lbl, var, w in [('ID:', v_cid, 6), ('Gốc:', v_orig, 10), ('Việt:', v_vi, 12), ('Vai:', v_role, 12), ('GT:', v_gen, 6)]:
        tk.Label(r_add, text=lbl, bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        tk.Entry(r_add, textvariable=var, width=w, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0).pack(side='left', padx=(2, 6), ipady=3)

    def _reload():
        tv_c.delete(*tv_c.get_children())
        for cid, ch in store.characters.items():
            tv_c.insert('', 'end', iid=cid, values=(cid, ch['orig_name'], ch['vi_name'], ch['role'], ch['gender']))
        tv_r.delete(*tv_r.get_children())
        for idx, rel in enumerate(store.relations):
            tv_r.insert('', 'end', iid=str(idx), values=(rel['from_id'], rel['to_id'], rel['relation'], rel['rule']))

    def _add_char():
        cid = v_cid.get().strip() or v_vi.get().strip()
        if not cid:
            return
        store.upsert_character(cid, v_orig.get(), v_vi.get() or cid, v_gen.get(), '', v_role.get())
        for v in (v_cid, v_orig, v_vi, v_role, v_gen):
            v.set('')
        _reload()

    def _del_char():
        sel = tv_c.selection()
        if sel:
            store.remove_character(sel[0])
            _reload()

    tk.Button(r_add, text='+ Thêm', command=_add_char, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')
    tk.Button(r_add, text='Xóa', command=_del_char, bg=p['card_bg'], fg=p['status_err'],
              bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(4, 0))

    # Relations section
    tk.Label(body, text='Quy tắc xưng hô giữa nhân vật (VD: Lục Thần -> Hạ Vy: Anh – em)',
             bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
    tv_r = ttk.Treeview(body, columns=('from', 'to', 'rel', 'rule'), show='headings', height=4)
    for col, txt, w in [('from', 'Người nói', 120), ('to', 'Người nghe', 120), ('rel', 'Quan hệ', 120), ('rule', 'Xưng hô', 160)]:
        tv_r.heading(col, text=txt)
        tv_r.column(col, width=w, stretch=True)
    tv_r.pack(fill='x', pady=(4, 6))

    r_rel = tk.Frame(body, bg=p['modal_bg']); r_rel.pack(fill='x', pady=(0, 10))
    v_rf, v_rt, v_rr, v_ru = [tk.StringVar() for _ in range(4)]
    for lbl, var, w in [('Nói:', v_rf, 10), ('Nghe:', v_rt, 10), ('QH:', v_rr, 10), ('Xưng hô:', v_ru, 14)]:
        tk.Label(r_rel, text=lbl, bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        tk.Entry(r_rel, textvariable=var, width=w, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0).pack(side='left', padx=(2, 6), ipady=3)

    def _add_rel():
        if v_rf.get().strip() and v_rt.get().strip() and v_ru.get().strip():
            store.add_relation(v_rf.get(), v_rt.get(), v_rr.get(), v_ru.get())
            for v in (v_rf, v_rt, v_rr, v_ru):
                v.set('')
            _reload()

    tk.Button(r_rel, text='+ Quy tắc', command=_add_rel, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')

    foot = tk.Frame(win, bg=p['title_bar_bg'], padx=14, pady=9)
    foot.pack(fill='x', side='bottom')
    tk.Button(foot, text='Xóa sạch phiên này', command=lambda: (store.reset_session(), _reload()),
              bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='Lưu & Đóng', command=win.destroy, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=16, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right')
    _reload()
    win.bind('<Escape>', lambda _e: win.destroy())
    win.wait_window()
