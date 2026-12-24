# CHANGELOG.md — Demo98 VietSub

## [2.5.0] - 2026-12-24 (Full System Audit, Refactor & Optimization)
### Added
- **Unified Auto Pipeline (`core/auto_pipeline.py`)**: 5-stage / 10-step orchestrator (`ensure_source_video` → `validate_output`), automatic stage skipping, unified Project State checkpointing.
- **Timeline Sync Engine (`core/timeline_sync.py` & `web_studio/src/core/syncCore.ts`)**: `geometry`, `target_ms`, `bounds`, `retime`, `shift`, `voice_range`, `audio_position`, `audit_timeline_sync`, and video end boundary indicator.
- **Demo98 Web Studio (`core/web_studio_server.py` + `web_studio/`)**: React 18 + TypeScript + Zustand + Framer Motion + Lucide React + 9-track synchronized timeline + WebSocket `/ws/studio`.
- **Auto Source Manager (`core/auto_source_manager.py` & `ui/widgets/smart_model_source_panel.py`)**: Direct Ollama API, Hugging Face HfApi/manifest, GitHub Releases, 6-level hardware compatibility, 9-column UI table.
- **Centralized Settings & Presets (`core/config_manager.py` & `config/defaults.json`)**: 3 performance modes (`fast`, `balanced`, `high_quality`), `reset_to_defaults`, `export_preset`, `import_preset`, `save_user_preset`.
- **Upgraded 5-Stage Progress Controller (`ui/widgets/pipeline_progress_dialog.py`)**: Elapsed/ETA timer, Copy Log, Pause/Resume, Cancel, Auto-Shutdown toggle.

### Fixed
- Eliminated blocking `"Chưa có dữ liệu. Vui lòng nhập tệp phụ đề hoặc lấy bản dịch trước."` when starting AI processing on a new video without SRT.
- Fixed native Qt crash during background model source checking/downloading via `QueuedConnection` on GUI Main Thread.
- Fixed Timeline Zoom desynchronization across tracks and Playhead reset on Zoom.
- Migrated FastAPI startup hook to `lifespan` (0 deprecation warnings).
