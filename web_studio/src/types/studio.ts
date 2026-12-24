export interface HardwareTelemetry {
  gpu_name: string;
  cuda_available: boolean;
  vram_total_mb: number;
  vram_used_mb: number;
  gpu_util_pct: number;
  cpu_cores: number;
  ram_total_gb: number;
  ram_used_pct: number;
  compute_mode: string;
}

export interface ProjectSummary {
  id: number;
  name: string;
  source_path: string;
  segments_count: number;
  translated_count: number;
  dubbed_count: number;
}

export interface UnifiedSegment {
  segment_id: number;
  start_ms: number;
  end_ms: number;
  original_text: string;
  translated_text: string;
  speaker_id: string;
  voice_id: string;
  audio_path: string;
  tts_duration_ms?: number;
  status: "transcribed" | "translated" | "dubbed";
}

export interface SyncWarningItem {
  warning_id: string;
  track_id: string;
  cue_id: number | null;
  code: string;
  severity: "error" | "warning";
  message: string;
  overflow_ms: number;
  start_ms: number;
  end_ms: number;
}

export interface SyncAuditReport {
  video_duration_ms: number;
  display_extent_ms: number;
  voice_offset_ms: number;
  dubbed_audio_duration_ms: number;
  warning_count: number;
  has_overflow: boolean;
  warnings: SyncWarningItem[];
}

export interface PipelineStage {
  index: number;
  code: string;
  title: string;
  status: "pending" | "running" | "skipped" | "done" | "error";
  detail: string;
}

export interface PipelineSnapshot {
  running: boolean;
  job_id: string;
  project_id: number;
  video_name: string;
  percent: number;
  summary: string;
  stages: PipelineStage[];
  logs: string[];
  output_video: string;
  output_srt: string;
  error: string;
}

export interface CheckpointInfo {
  path: string;
  job_id: string;
  project_id: number;
  video_path: string;
  segments_count: number;
  stage_states: Record<string, string>;
  updated_at: string;
}

export interface ModelAssetInfo {
  id: string;
  name: string;
  category: string;
  size_mb: number;
  installed: boolean;
  local_path: string;
  vocab_ok: boolean | null;
  vocab_message: string;
}

export interface AICapabilityInfo {
  code: string;
  title: string;
  status: string;
  model_id: string;
  detail: string;
}

export interface AIStatusResponse {
  checked: boolean;
  has_api_key: boolean;
  capabilities: AICapabilityInfo[];
  models_count: number;
  summary: string;
}
