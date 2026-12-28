"""TunVN • Crash-Safe Temporary Session Recovery (§11).
- Atomically persists active session state (Timeline, subtitles, translations, Text, Sticker, LUT, Blur, audio mixer)
- Cleared cleanly on normal app exit AND on user-initiated workspace reset / media delete
- Never auto-reopens a deleted video."""
import json
import os
from pathlib import Path
import time

RECOVERY_PATH = Path.home() / '.dm_editor' / 'recovery_session.json'


def save_recovery_snapshot(model_dict, path=None):
    """Atomically write current session snapshot if a real project/video is loaded."""
    if not isinstance(model_dict, dict):
        return False
    if not model_dict.get('file') and not model_dict.get('clips'):
        clear_recovery_snapshot(path=path)
        return False
    p = Path(path or RECOVERY_PATH)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            'saved_at': time.time(),
            'file': model_dict.get('file', ''),
            'model': model_dict,
        }
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        os.replace(str(tmp), str(p))
        return True
    except Exception:
        return False


def clear_recovery_snapshot(path=None):
    """Remove temporary recovery snapshot (on clean close or explicit media/timeline delete)."""
    p = Path(path or RECOVERY_PATH)
    try:
        if p.is_file():
            p.unlink()
    except Exception:
        pass


def load_recovery_snapshot(path=None):
    """Return saved model dict if a valid crash recovery snapshot exists, else None."""
    p = Path(path or RECOVERY_PATH)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        m = data.get('model')
        if not isinstance(m, dict):
            return None
        vid = m.get('file') or ''
        if vid and not Path(vid).is_file():
            return None
        if not vid and not m.get('clips'):
            return None
        return m
    except Exception:
        return None
