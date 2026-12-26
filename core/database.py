from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from core.models import (
    CharacterVoiceConfig,
    ConnectionStatus,
    GlossaryEntry,
    Project,
    PronounRule,
    Segment,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Lưu trữ SQLite cho dự án, câu phụ đề, nhân vật/giọng, từ điển, xưng hô và trạng thái kết nối."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 15000;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
            except sqlite3.Error:
                pass
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    source_path TEXT NOT NULL DEFAULT '',
                    source_format TEXT NOT NULL DEFAULT 'srt',
                    ass_header TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    idx INTEGER NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    speaker_id TEXT NOT NULL DEFAULT 'NV1',
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL DEFAULT '',
                    ass_meta_json TEXT NOT NULL DEFAULT '{}',
                    tts_audio_path TEXT NOT NULL DEFAULT '',
                    tts_duration_ms INTEGER NOT NULL DEFAULT 0,
                    tts_speed_applied REAL NOT NULL DEFAULT 1.0,
                    duration_warning TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS character_voices (
                    project_id INTEGER NOT NULL,
                    speaker_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    voice_id TEXT NOT NULL,
                    speed REAL NOT NULL DEFAULT 1.0,
                    pitch REAL NOT NULL DEFAULT 0.0,
                    extra_options_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (project_id, speaker_id),
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS glossary (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    source_term TEXT NOT NULL,
                    target_term TEXT NOT NULL,
                    case_sensitive INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS pronouns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    speaker TEXT NOT NULL,
                    listener TEXT NOT NULL,
                    self_pronoun TEXT NOT NULL,
                    other_pronoun TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS provider_states (
                    provider_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    message TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clone_consents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reference_hash TEXT NOT NULL,
                    speaker_label TEXT NOT NULL,
                    confirmed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS text_layers (
                    project_id INTEGER NOT NULL,
                    layer_id TEXT NOT NULL,
                    z_index INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, layer_id)
                );
                """
            )

    # --- Projects ---
    def create_project(self, project: Project) -> Project:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO projects (name, source_path, source_format, ass_header, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project.name, project.source_path, project.source_format, project.ass_header, now, now),
            )
            project.id = int(cur.lastrowid)
            project.created_at = now
            project.updated_at = now
        return project

    def list_projects(self) -> list[Project]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC, id DESC").fetchall()
        return [
            Project(
                id=row["id"],
                name=row["name"],
                source_path=row["source_path"],
                source_format=row["source_format"],
                ass_header=row["ass_header"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def delete_project(self, project_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def rename_project(self, project_id: int, new_name: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
                (new_name, _utc_now(), project_id),
            )

    def update_project_source_path(self, project_id: int, new_source_path: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET source_path = ?, updated_at = ? WHERE id = ?",
                (new_source_path, _utc_now(), project_id),
            )

    def count_segments(self, project_id: int) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(1) AS cnt FROM segments WHERE project_id = ?", (project_id,)).fetchone()
            return int(row["cnt"]) if row is not None else 0

    # --- Segments ---
    @staticmethod
    def _pack_segment_meta(seg: Segment) -> str:
        meta = dict(seg.ass_meta or {})
        if getattr(seg, "dubbing_text", ""):
            meta["_dubbing_text"] = str(seg.dubbing_text)
        elif "_dubbing_text" in meta:
            meta.pop("_dubbing_text", None)
        if getattr(seg, "listener_id", ""):
            meta["_listener_id"] = str(seg.listener_id)
        meta["_translate_status"] = str(getattr(seg, "translate_status", "pending") or "pending")
        meta["_review_status"] = str(getattr(seg, "review_status", "pending") or "pending")
        meta["_tts_status"] = str(getattr(seg, "tts_status", "pending") or "pending")
        meta["_manual_edited"] = "1" if getattr(seg, "manual_edited", False) else "0"
        if getattr(seg, "quality_flags", None):
            meta["_quality_flags"] = json.dumps(list(seg.quality_flags), ensure_ascii=False)
        else:
            meta.pop("_quality_flags", None)
        return json.dumps(meta, ensure_ascii=False)

    @staticmethod
    def _unpack_segment_row(row: sqlite3.Row) -> Segment:
        raw_meta = json.loads(row["ass_meta_json"] or "{}")
        q_flags: list[str] = []
        if raw_meta.get("_quality_flags"):
            try:
                q_flags = list(json.loads(str(raw_meta["_quality_flags"])))
            except Exception:
                q_flags = []
        return Segment(
            id=row["id"],
            index=row["idx"],
            start_ms=row["start_ms"],
            end_ms=row["end_ms"],
            speaker_id=row["speaker_id"],
            source_text=row["source_text"],
            translated_text=row["translated_text"],
            ass_meta=raw_meta,
            tts_audio_path=row["tts_audio_path"],
            tts_duration_ms=row["tts_duration_ms"],
            tts_speed_applied=row["tts_speed_applied"],
            duration_warning=row["duration_warning"],
            dubbing_text=str(raw_meta.get("_dubbing_text") or ""),
            listener_id=str(raw_meta.get("_listener_id") or ""),
            translate_status=str(raw_meta.get("_translate_status") or ("ok" if (row["translated_text"] or "").strip() else "pending")),
            review_status=str(raw_meta.get("_review_status") or "pending"),
            tts_status=str(raw_meta.get("_tts_status") or ("ok" if (row["tts_audio_path"] or "").strip() else "pending")),
            manual_edited=(str(raw_meta.get("_manual_edited") or "0") == "1"),
            quality_flags=q_flags,
        )

    def replace_segments(self, project_id: int, segments: list[Segment]) -> list[Segment]:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("DELETE FROM segments WHERE project_id = ?", (project_id,))
            for seg in segments:
                cur = conn.execute(
                    """
                    INSERT INTO segments (
                        project_id, idx, start_ms, end_ms, speaker_id,
                        source_text, translated_text, ass_meta_json,
                        tts_audio_path, tts_duration_ms, tts_speed_applied, duration_warning
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        seg.index,
                        seg.start_ms,
                        seg.end_ms,
                        seg.speaker_id,
                        seg.source_text,
                        seg.translated_text,
                        self._pack_segment_meta(seg),
                        seg.tts_audio_path,
                        seg.tts_duration_ms,
                        seg.tts_speed_applied,
                        seg.duration_warning,
                    ),
                )
                seg.id = int(cur.lastrowid)
                seg.cue_id = f"cue_{seg.id:05d}"
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return segments

    def list_segments(self, project_id: int) -> list[Segment]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE project_id = ? ORDER BY idx ASC",
                (project_id,),
            ).fetchall()
        return [self._unpack_segment_row(row) for row in rows]

    def update_segments_batch(self, segments: list[Segment]) -> None:
        rows = [
            (
                seg.speaker_id,
                seg.source_text,
                seg.translated_text,
                self._pack_segment_meta(seg),
                seg.tts_audio_path,
                seg.tts_duration_ms,
                seg.tts_speed_applied,
                seg.duration_warning,
                seg.id,
            )
            for seg in segments
            if seg.id is not None
        ]
        if not rows:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                UPDATE segments
                SET speaker_id = ?, source_text = ?, translated_text = ?, ass_meta_json = ?,
                    tts_audio_path = ?, tts_duration_ms = ?, tts_speed_applied = ?, duration_warning = ?
                WHERE id = ?
                """,
                rows,
            )

    def update_segment(self, seg: Segment) -> None:
        if seg.id is None:
            return
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE segments
                SET speaker_id = ?, source_text = ?, translated_text = ?, ass_meta_json = ?,
                    tts_audio_path = ?, tts_duration_ms = ?, tts_speed_applied = ?, duration_warning = ?
                WHERE id = ?
                """,
                (
                    seg.speaker_id,
                    seg.source_text,
                    seg.translated_text,
                    self._pack_segment_meta(seg),
                    seg.tts_audio_path,
                    seg.tts_duration_ms,
                    seg.tts_speed_applied,
                    seg.duration_warning,
                    seg.id,
                ),
            )

    # --- Character voices ---
    def save_character_voice(self, project_id: int, cfg: CharacterVoiceConfig) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO character_voices (
                    project_id, speaker_id, display_name, provider_id, voice_id, speed, pitch, extra_options_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, speaker_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    provider_id = excluded.provider_id,
                    voice_id = excluded.voice_id,
                    speed = excluded.speed,
                    pitch = excluded.pitch,
                    extra_options_json = excluded.extra_options_json
                """,
                (
                    project_id,
                    cfg.speaker_id,
                    cfg.display_name,
                    cfg.provider_id,
                    cfg.voice_id,
                    cfg.speed,
                    cfg.pitch,
                    json.dumps(cfg.extra_options, ensure_ascii=False),
                ),
            )

    def list_character_voices(self, project_id: int) -> dict[str, CharacterVoiceConfig]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM character_voices WHERE project_id = ? ORDER BY speaker_id ASC",
                (project_id,),
            ).fetchall()
        result: dict[str, CharacterVoiceConfig] = {}
        for row in rows:
            result[row["speaker_id"]] = CharacterVoiceConfig(
                speaker_id=row["speaker_id"],
                display_name=row["display_name"],
                provider_id=row["provider_id"],
                voice_id=row["voice_id"],
                speed=row["speed"],
                pitch=row["pitch"],
                extra_options=json.loads(row["extra_options_json"] or "{}"),
            )
        return result

    # --- Glossary ---
    def replace_glossary(self, project_id: int, entries: list[GlossaryEntry]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM glossary WHERE project_id = ?", (project_id,))
            for e in entries:
                conn.execute(
                    """
                    INSERT INTO glossary (project_id, source_term, target_term, case_sensitive, note)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (project_id, e.source_term, e.target_term, int(e.case_sensitive), e.note),
                )

    def list_glossary(self, project_id: int) -> list[GlossaryEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM glossary WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            ).fetchall()
        return [
            GlossaryEntry(
                id=row["id"],
                source_term=row["source_term"],
                target_term=row["target_term"],
                case_sensitive=bool(row["case_sensitive"]),
                note=row["note"],
            )
            for row in rows
        ]

    # --- Pronouns ---
    def replace_pronouns(self, project_id: int, rules: list[PronounRule]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM pronouns WHERE project_id = ?", (project_id,))
            for r in rules:
                conn.execute(
                    """
                    INSERT INTO pronouns (project_id, speaker, listener, self_pronoun, other_pronoun, note)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (project_id, r.speaker, r.listener, r.self_pronoun, r.other_pronoun, r.note),
                )

    def list_pronouns(self, project_id: int) -> list[PronounRule]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pronouns WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            ).fetchall()
        return [
            PronounRule(
                id=row["id"],
                speaker=row["speaker"],
                listener=row["listener"],
                self_pronoun=row["self_pronoun"],
                other_pronoun=row["other_pronoun"],
                note=row["note"],
            )
            for row in rows
        ]

    # --- Provider states ---
    def set_provider_state(self, provider_id: str, status: ConnectionStatus, message: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO provider_states (provider_id, status, message, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    status = excluded.status,
                    message = excluded.message,
                    updated_at = excluded.updated_at
                """,
                (provider_id, status.value, message, _utc_now()),
            )

    def get_provider_state(self, provider_id: str) -> tuple[ConnectionStatus, str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT status, message FROM provider_states WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        if not row:
            return ConnectionStatus.DISCONNECTED, ""
        try:
            return ConnectionStatus(row["status"]), row["message"]
        except ValueError:
            return ConnectionStatus.DISCONNECTED, row["message"]

    # --- Voice clone consent audit ---
    def record_clone_consent(self, reference_hash: str, speaker_label: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO clone_consents (reference_hash, speaker_label, confirmed_at)
                VALUES (?, ?, ?)
                """,
                (reference_hash, speaker_label, _utc_now()),
            )

    # --- Text Studio Layers (project_id = 0 cho bản nháp toàn cục khi chưa mở dự án) ---
    def save_text_layers(self, project_id: int, layers: list[object]) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute("DELETE FROM text_layers WHERE project_id = ?", (int(project_id),))
            for idx, layer in enumerate(layers):
                data = layer.to_dict() if hasattr(layer, "to_dict") else dict(layer)  # type: ignore[arg-type]
                layer_id = str(data.get("layer_id") or f"txt_{idx}")
                z_idx = int(data.get("z_index", idx))
                conn.execute(
                    """
                    INSERT INTO text_layers (project_id, layer_id, z_index, payload_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (int(project_id), layer_id, z_idx, json.dumps(data, ensure_ascii=False), now),
                )

    def load_text_layers(self, project_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM text_layers WHERE project_id = ? ORDER BY z_index ASC, layer_id ASC",
                (int(project_id),),
            ).fetchall()
        out: list[dict] = []
        for row in rows:
            try:
                out.append(json.loads(row["payload_json"]))
            except Exception:
                continue
        return out
