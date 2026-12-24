import { create } from "zustand";
import type {
  AIStatusResponse,
  CheckpointInfo,
  HardwareTelemetry,
  ModelAssetInfo,
  PipelineSnapshot,
  ProjectSummary,
  SyncAuditReport,
  UnifiedSegment,
} from "../types/studio";

export type StudioTab = "studio" | "pipeline" | "models" | "ai";

interface StudioState {
  // Navigation & connection
  activeTab: StudioTab;
  wsConnected: boolean;
  brandName: string;
  appVersion: string;
  hardware: HardwareTelemetry | null;

  // Projects & active media
  projects: ProjectSummary[];
  activeProjectId: number | null;
  videoPathInput: string;
  segments: UnifiedSegment[];

  // Unified 9-layer Timeline State (Single Source of Truth -> đồng bộ 100% khi thu phóng)
  basePixelsPerSecond: number;
  zoomFactor: number; // 0.25 .. 5.0
  videoDurationMs: number;
  durationMs: number;
  voiceOffsetMs: number;
  syncAudit: SyncAuditReport | null;
  playheadMs: number;
  scrollOffsetX: number;
  isPlaying: boolean;
  previewSpeed: number; // Preview-only (0.25 .. 4.0)
  origVolume: number; // 0 .. 200
  dubVolume: number; // 0 .. 200
  bgmVolume: number; // 0 .. 200

  // Real 5-stage pipeline + checkpoints
  pipeline: PipelineSnapshot;
  checkpoints: CheckpointInfo[];

  // Real AI Models + Gemini API status (NO API keys stored in frontend)
  models: ModelAssetInfo[];
  aiStatus: AIStatusResponse | null;
  checkingAI: boolean;
  toastMessage: string;

  // Actions
  setActiveTab: (tab: StudioTab) => void;
  setVideoPathInput: (path: string) => void;
  setPlayheadMs: (ms: number) => void;
  setScrollOffsetX: (px: number) => void;
  setZoomFactor: (nextZoom: number, anchorViewportX?: number, viewportWidth?: number) => void;
  fitTimelineToViewport: (viewportWidth: number) => void;
  togglePlay: () => void;
  setPreviewSpeed: (spd: number) => void;
  setVolumes: (patch: Partial<{ origVolume: number; dubVolume: number; bgmVolume: number }>) => void;
  setVoiceOffsetMs: (ms: number) => void;
  commitVoiceOffsetToRender: () => Promise<void>;
  shiftProjectCues: (deltaMs: number) => Promise<void>;
  setToast: (msg: string) => void;

  // Backend API & WebSocket sync
  bootstrap: () => Promise<void>;
  connectWebSocket: () => void;
  selectProject: (projectId: number) => Promise<void>;
  startAutoPipeline: (renderVideo?: boolean) => Promise<void>;
  cancelAutoPipeline: () => Promise<void>;
  refreshModels: () => Promise<void>;
  validateModelVocab: (modelId: string) => Promise<void>;
  checkAIConnection: () => Promise<void>;
}

const DEFAULT_PIPELINE: PipelineSnapshot = {
  running: false,
  job_id: "",
  project_id: 0,
  video_name: "",
  percent: 0,
  summary: "Sẵn sàng xử lý video tự động",
  stages: [
    { index: 0, code: "extract_sub", title: "01. Tách Sub", status: "pending", detail: "Tự động trích xuất phụ đề/ASR khi chưa có" },
    { index: 1, code: "translate", title: "02. Dịch", status: "pending", detail: "Tự động dịch tiếng Việt theo ngữ cảnh" },
    { index: 2, code: "dubbing", title: "03. Lồng tiếng", status: "pending", detail: "Tạo giọng AI, đồng bộ & phối âm" },
    { index: 3, code: "save_project", title: "04. Lưu dự án", status: "pending", detail: "Lưu SRT & Checkpoint tự động" },
    { index: 4, code: "render", title: "05. Render", status: "pending", detail: "Xuất MP4 HardSub & kiểm định đầu ra" },
  ],
  logs: [],
  output_video: "",
  output_srt: "",
  error: "",
};

let wsInstance: WebSocket | null = null;
let wsReconnectTimer: number | null = null;

export const useStudioStore = create<StudioState>((set, get) => ({
  activeTab: "studio",
  wsConnected: false,
  brandName: "Demo98 VietSub",
  appVersion: "2.4.0",
  hardware: null,

  projects: [],
  activeProjectId: null,
  videoPathInput: "",
  segments: [],

  basePixelsPerSecond: 40,
  zoomFactor: 1.0,
  videoDurationMs: 0,
  durationMs: 30000,
  voiceOffsetMs: 0,
  syncAudit: null,
  playheadMs: 0,
  scrollOffsetX: 0,
  isPlaying: false,
  previewSpeed: 1.0,
  origVolume: 115,
  dubVolume: 120,
  bgmVolume: 25,

  pipeline: DEFAULT_PIPELINE,
  checkpoints: [],
  models: [],
  aiStatus: null,
  checkingAI: false,
  toastMessage: "",

  setActiveTab: (activeTab) => set({ activeTab }),
  setVideoPathInput: (videoPathInput) => set({ videoPathInput }),
  setPlayheadMs: (ms) =>
    set((s) => ({ playheadMs: Math.max(0, Math.min(s.durationMs, Math.round(ms))) })),
  setScrollOffsetX: (px) => set({ scrollOffsetX: Math.max(0, px) }),

  setZoomFactor: (nextZoom, anchorViewportX, viewportWidth = 900) =>
    set((s) => {
      const clamped = Math.max(0.25, Math.min(5.0, nextZoom));
      const oldPps = s.basePixelsPerSecond * s.zoomFactor;
      const newPps = s.basePixelsPerSecond * clamped;
      const phX = (s.playheadMs / 1000) * oldPps - s.scrollOffsetX;
      const anchorX =
        anchorViewportX !== undefined
          ? anchorViewportX
          : phX >= 0 && phX <= viewportWidth
          ? phX
          : viewportWidth * 0.5;
      const anchorTimeSec = Math.max(0, (anchorX + s.scrollOffsetX) / oldPps);
      const nextScroll = Math.max(0, anchorTimeSec * newPps - anchorX);
      return { zoomFactor: clamped, scrollOffsetX: nextScroll };
    }),

  fitTimelineToViewport: (viewportWidth) =>
    set((s) => {
      const avail = Math.max(200, viewportWidth - 36);
      const durSec = Math.max(1, s.durationMs / 1000);
      const fitPps = avail / durSec;
      const nextZoom = Math.max(0.25, Math.min(5.0, fitPps / s.basePixelsPerSecond));
      return { zoomFactor: nextZoom, scrollOffsetX: 0 };
    }),

  togglePlay: () => set((s) => ({ isPlaying: !s.isPlaying })),
  setPreviewSpeed: (spd) => set({ previewSpeed: Math.max(0.25, Math.min(4.0, Number(spd.toFixed(2)))) }),
  setVolumes: (patch) => set((s) => ({ ...s, ...patch })),
  setVoiceOffsetMs: (ms) => set({ voiceOffsetMs: Math.round(ms) }),
  commitVoiceOffsetToRender: async () => {
    const { activeProjectId, voiceOffsetMs } = get();
    if (activeProjectId === null) {
      set({ toastMessage: "Chưa chọn dự án để lưu độ lệch giọng." });
      return;
    }
    const res = await fetch(`/api/projects/${activeProjectId}/sync/voice-offset`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_offset_ms: voiceOffsetMs }),
    });
    const data = await res.json();
    if (!res.ok) {
      set({ toastMessage: data.detail || "Không thể áp dụng độ lệch giọng." });
      return;
    }
    set({
      syncAudit: data.sync_audit || null,
      durationMs: Math.max(10000, data.duration_ms || get().durationMs),
      toastMessage: `Đã xác nhận Dời giọng ${voiceOffsetMs >= 0 ? "+" : ""}${voiceOffsetMs}ms cho cả Preview & Render.`,
    });
  },
  shiftProjectCues: async (deltaMs) => {
    const { activeProjectId } = get();
    if (activeProjectId === null) return;
    const res = await fetch(`/api/projects/${activeProjectId}/sync/shift`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ delta_ms: Math.round(deltaMs) }),
    });
    const data = await res.json();
    if (!res.ok) {
      set({ toastMessage: data.detail || "Không thể dịch mốc phụ đề." });
      return;
    }
    set({
      segments: data.segments || [],
      syncAudit: data.sync_audit || null,
      durationMs: Math.max(10000, data.duration_ms || get().durationMs),
      toastMessage: `Đã dịch toàn bộ mốc ${deltaMs >= 0 ? "+" : ""}${deltaMs}ms và lưu vào dự án.`,
    });
  },
  setToast: (toastMessage) => set({ toastMessage }),

  bootstrap: async () => {
    try {
      const [hRes, pRes, cpRes, mRes, aiRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/projects"),
        fetch("/api/pipeline/checkpoints"),
        fetch("/api/models"),
        fetch("/api/ai/status"),
      ]);
      if (hRes.ok) {
        const h = await hRes.json();
        set({
          brandName: h.brand || "Demo98 VietSub",
          appVersion: h.version || "2.4.0",
          hardware: h.hardware || null,
          pipeline: h.pipeline || DEFAULT_PIPELINE,
        });
      }
      if (pRes.ok) {
        const pData = await pRes.json();
        const projects: ProjectSummary[] = pData.projects || [];
        set({ projects });
        if (projects.length > 0 && get().activeProjectId === null) {
          await get().selectProject(projects[0].id);
        }
      }
      if (cpRes.ok) {
        const cData = await cpRes.json();
        set({ checkpoints: cData.checkpoints || [] });
      }
      if (mRes.ok) {
        const mData = await mRes.json();
        set({ models: mData.models || [] });
      }
      if (aiRes.ok) {
        set({ aiStatus: await aiRes.json() });
      }
    } catch {
      set({ toastMessage: "Không kết nối được backend Python cục bộ." });
    }
  },

  connectWebSocket: () => {
    if (wsInstance && wsInstance.readyState <= 1) return;
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/studio`;
    try {
      const ws = new WebSocket(wsUrl);
      wsInstance = ws;
      ws.onopen = () => set({ wsConnected: true });
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "pipeline_update" && msg.data) {
            set({ pipeline: msg.data });
          } else if (msg.type === "segments_updated" && msg.data) {
            const segs: UnifiedSegment[] = msg.data.segments || [];
            const maxEnd = segs.reduce((acc, s) => Math.max(acc, s.end_ms + 2000), 30000);
            set({ segments: segs, durationMs: maxEnd });
          } else if (msg.type === "pong" && msg.data) {
            set({ hardware: msg.data });
          }
        } catch {
          // ignore malformed event
        }
      };
      ws.onclose = () => {
        set({ wsConnected: false });
        wsInstance = null;
        if (wsReconnectTimer !== null) window.clearTimeout(wsReconnectTimer);
        wsReconnectTimer = window.setTimeout(() => get().connectWebSocket(), 3000);
      };
    } catch {
      set({ wsConnected: false });
    }
  },

  selectProject: async (projectId) => {
    const res = await fetch(`/api/projects/${projectId}/state`);
    if (!res.ok) return;
    const data = await res.json();
    set({
      activeProjectId: projectId,
      videoPathInput: data.project?.source_path || "",
      segments: data.segments || [],
      videoDurationMs: data.video_duration_ms || 0,
      durationMs: Math.max(10000, data.duration_ms || 30000),
      voiceOffsetMs: data.voice_offset_ms || 0,
      syncAudit: data.sync_audit || null,
      playheadMs: 0,
      scrollOffsetX: 0,
    });
  },

  startAutoPipeline: async (renderVideo = true) => {
    const { videoPathInput, activeProjectId, voiceOffsetMs } = get();
    set({ toastMessage: "" });
    const res = await fetch("/api/pipeline/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video_path: videoPathInput,
        project_id: activeProjectId,
        render_video: renderVideo,
        hardsub_enabled: true,
        voice_offset_ms: voiceOffsetMs,
      }),
    });
    const body = await res.json();
    if (!res.ok) {
      set({ toastMessage: body.detail || "Không thể khởi chạy Auto Pipeline." });
      return;
    }
    set({ pipeline: body, activeTab: "pipeline" });
  },

  cancelAutoPipeline: async () => {
    const res = await fetch("/api/pipeline/cancel", { method: "POST" });
    if (res.ok) {
      set({ pipeline: await res.json(), toastMessage: "Đã gửi yêu cầu hủy tác vụ." });
    }
  },

  refreshModels: async () => {
    const res = await fetch("/api/models");
    if (res.ok) {
      const data = await res.json();
      set({ models: data.models || [] });
    }
  },

  validateModelVocab: async (modelId) => {
    const res = await fetch(`/api/models/${encodeURIComponent(modelId)}/validate`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      set({ toastMessage: data.detail || "Không thể kiểm tra Vocabulary." });
      return;
    }
    set({ toastMessage: `${modelId}: ${data.summary}` });
    await get().refreshModels();
  },

  checkAIConnection: async () => {
    set({ checkingAI: true });
    try {
      const res = await fetch("/api/ai/check", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        set({ aiStatus: data, toastMessage: data.summary || "Đã kiểm tra quyền & Model Gemini." });
      }
    } finally {
      set({ checkingAI: false });
    }
  },
}));
