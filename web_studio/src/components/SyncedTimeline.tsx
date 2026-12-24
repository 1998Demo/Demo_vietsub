import React, { useEffect, useMemo, useRef } from "react";
import {
  AlertTriangle,
  AudioWaveform,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Film,
  Mic,
  Music,
  Pause,
  Play,
  Scan,
  Subtitles,
  Volume2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { audioPosition, bounds, geometry, targetMs } from "../core/syncCore";
import { useStudioStore } from "../store/studioStore";

const RULER_STEPS_SEC = [0.5, 1, 2, 5, 10, 15, 30, 60, 300, 600];

function fmtTime(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function fmtRuler(sec: number): string {
  if (sec < 1 && sec > 0) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export const SyncedTimeline: React.FC = () => {
  const {
    basePixelsPerSecond,
    zoomFactor,
    videoDurationMs,
    durationMs,
    voiceOffsetMs,
    syncAudit,
    playheadMs,
    scrollOffsetX,
    isPlaying,
    previewSpeed,
    origVolume,
    dubVolume,
    bgmVolume,
    segments,
    setPlayheadMs,
    setScrollOffsetX,
    setZoomFactor,
    fitTimelineToViewport,
    togglePlay,
    setPreviewSpeed,
    setVolumes,
    setVoiceOffsetMs,
    commitVoiceOffsetToRender,
  } = useStudioStore();

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const pps = basePixelsPerSecond * zoomFactor;
  const durationSec = Math.max(10, durationMs / 1000);
  const contentWidthPx = Math.max(920, Math.ceil(durationSec * pps + 80));

  // Đồng bộ scroll DOM với scrollOffsetX của Zustand sau khi Zoom
  useEffect(() => {
    if (viewportRef.current && Math.abs(viewportRef.current.scrollLeft - scrollOffsetX) > 1.5) {
      viewportRef.current.scrollLeft = scrollOffsetX;
    }
  }, [scrollOffsetX, zoomFactor]);

  // Phát xem trước theo previewSpeed (chỉ Preview, KHÔNG đổi thời lượng xuất)
  useEffect(() => {
    if (!isPlaying) return;
    let rafId = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = (now - last) * previewSpeed;
      last = now;
      const cur = useStudioStore.getState().playheadMs;
      if (cur + dt >= useStudioStore.getState().durationMs) {
        useStudioStore.getState().setPlayheadMs(0);
        useStudioStore.getState().togglePlay();
        return;
      }
      useStudioStore.getState().setPlayheadMs(cur + dt);
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [isPlaying, previewSpeed]);

  // Tính khoảng chia thước thời gian tự động chống chồng chữ
  const rulerTicks = useMemo(() => {
    const major = RULER_STEPS_SEC.find((st) => st * pps >= 76) ?? 600;
    const count = Math.ceil(durationSec / major) + 1;
    return Array.from({ length: count }, (_, i) => {
      const sec = i * major;
      return { sec, x: sec * pps, label: fmtRuler(sec) };
    });
  }, [pps, durationSec]);

  // Sóng âm mô phỏng tỷ lệ theo thời lượng clip (tự co giãn đồng bộ theo pps)
  const waveBars = useMemo(() => {
    const totalBars = Math.min(360, Math.max(48, Math.floor((durationSec * pps) / 8)));
    return Array.from({ length: totalBars }, (_, i) => {
      const h = 22 + Math.abs(Math.sin(i * 0.43) * Math.cos(i * 0.17)) * 72;
      return Math.round(h);
    });
  }, [durationSec, pps]);

  const handleWheel: React.WheelEventHandler<HTMLDivElement> = (e) => {
    if (e.ctrlKey && viewportRef.current) {
      e.preventDefault();
      const rect = viewportRef.current.getBoundingClientRect();
      const anchorX = Math.max(0, e.clientX - rect.left);
      const mult = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      setZoomFactor(zoomFactor * mult, anchorX, rect.width);
    }
  };

  const handleSeekClick: React.MouseEventHandler<HTMLDivElement> = (e) => {
    if (!viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    const canvasX = e.clientX - rect.left + viewportRef.current.scrollLeft;
    // Dùng đúng hàm targetMs từ syncCore.ts (sai số <= 1px ở mọi mức Zoom)
    setPlayheadMs(targetMs(canvasX, pps, durationMs));
  };

  const playheadX = (playheadMs / 1000) * pps;
  const realVideoSec = videoDurationMs > 0 ? videoDurationMs / 1000 : durationSec;
  const videoWidthPx = realVideoSec * pps;
  const videoEndBoundaryX = videoDurationMs > 0 ? (videoDurationMs / 1000) * pps : null;
  const previewDubClock = audioPosition(playheadMs, voiceOffsetMs, durationMs);
  const warnings = syncAudit?.warnings || [];

  const trackHeaders = [
    { id: "sub_vi", label: "Phụ đề dịch", icon: Subtitles, color: "text-[#FF3355]", height: "h-9" },
    { id: "sub_orig", label: "Phụ đề gốc", icon: Subtitles, color: "text-amber-400", height: "h-8" },
    { id: "video", label: "Video + Waveform", icon: Film, color: "text-white", height: "h-16" },
    { id: "orig_audio", label: "Giọng nói gốc", icon: Volume2, color: "text-sky-400", height: "h-9" },
    { id: "dub_audio", label: "Giọng lồng tiếng", icon: Mic, color: "text-[#22D3EE]", height: "h-10" },
    { id: "bgm", label: "Nhạc nền (BGM)", icon: Music, color: "text-emerald-400", height: "h-8" },
  ];

  return (
    <div className="flex flex-col rounded-xl border border-[#2A2A34] bg-[#0D0D11] overflow-hidden select-none">
      {/* KHU VỰC A: Transport Bar — Play căn giữa tuyệt đối */}
      <div className="flex items-center justify-between px-3 h-10 bg-[#111116] border-b border-[#252530]">
        <div className="flex items-center gap-2 font-mono text-xs text-white/90 min-w-[160px]">
          <span className="text-[#FF1744] font-bold">{fmtTime(playheadMs)}</span>
          <span className="text-zinc-500">/</span>
          <span className="text-zinc-400">{fmtTime(durationMs)}</span>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setPlayheadMs(playheadMs - 33)}
            title="Lùi 1 khung hình"
            className="p-1.5 rounded-md text-zinc-400 hover:text-white hover:bg-white/5 transition"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            onClick={togglePlay}
            title="Phát / Tạm dừng"
            className="px-3.5 py-1.5 rounded-lg bg-[#FF0033] hover:bg-[#FF2A55] text-white flex items-center gap-1.5 text-xs font-semibold shadow-sm transition"
          >
            {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
          </button>
          <button
            onClick={() => setPlayheadMs(playheadMs + 33)}
            title="Tiến 1 khung hình"
            className="p-1.5 rounded-md text-zinc-400 hover:text-white hover:bg-white/5 transition"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        {/* Tốc độ Preview & Zoom đồng bộ toàn bộ 9 lớp */}
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5 text-xs text-zinc-400">
            <span>Tốc độ</span>
            <input
              type="range"
              min={25}
              max={400}
              value={Math.round(previewSpeed * 100)}
              onChange={(e) => setPreviewSpeed(Number(e.target.value) / 100)}
              onDoubleClick={() => setPreviewSpeed(1)}
              className="d98-slider w-16"
            />
            <span className="font-mono text-white w-10 text-right">{previewSpeed.toFixed(2)}x</span>
          </div>

          <div className="h-4 w-px bg-[#2A2A34]" />

          <div className="flex items-center gap-1.5 text-xs text-zinc-400">
            <button
              onClick={() => fitTimelineToViewport(viewportRef.current?.clientWidth || 900)}
              title="Thu vừa toàn bộ Timeline"
              className="px-2 py-1 rounded bg-[#1A1A22] hover:bg-[#252532] text-zinc-200 flex items-center gap-1 transition"
            >
              <Scan className="w-3.5 h-3.5" />
              <span>Fit</span>
            </button>
            <button
              onClick={() => setZoomFactor(zoomFactor / 1.2, undefined, viewportRef.current?.clientWidth || 900)}
              className="p-1 rounded hover:bg-white/5 text-zinc-300"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <input
              type="range"
              min={25}
              max={500}
              value={Math.round(zoomFactor * 100)}
              onChange={(e) => setZoomFactor(Number(e.target.value) / 100, undefined, viewportRef.current?.clientWidth || 900)}
              onDoubleClick={() => setZoomFactor(1)}
              className="d98-slider w-24"
            />
            <button
              onClick={() => setZoomFactor(zoomFactor * 1.2, undefined, viewportRef.current?.clientWidth || 900)}
              className="p-1 rounded hover:bg-white/5 text-zinc-300"
            >
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
            <span className="font-mono text-zinc-200 w-10 text-right">{Math.round(zoomFactor * 100)}%</span>
          </div>
        </div>
      </div>

      {/* KHU VỰC D, E, F, G: Cột tên Track (trái) + 9 lớp đồng bộ hoàn toàn (phải) */}
      <div className="flex flex-1 min-h-[260px]">
        {/* Track Headers */}
        <div className="w-40 shrink-0 border-r border-[#252530] bg-[#111116]">
          <div className="h-7 px-3 flex items-center text-[11px] font-semibold text-zinc-400 border-b border-[#252530]">
            Tracks (Đồng bộ)
          </div>
          {trackHeaders.map((tr) => {
            const Icon = tr.icon;
            return (
              <div
                key={tr.id}
                className={`${tr.height} px-3 flex items-center gap-2 border-b border-[#20202A] text-xs font-medium text-zinc-200`}
              >
                <Icon className={`w-3.5 h-3.5 shrink-0 ${tr.color}`} />
                <span className="truncate">{tr.label}</span>
              </div>
            );
          })}
        </div>

        {/* Synchronized Timeline Scroll Viewport */}
        <div
          ref={viewportRef}
          onWheel={handleWheel}
          onScroll={(e) => setScrollOffsetX(e.currentTarget.scrollLeft)}
          className="flex-1 overflow-x-auto overflow-y-hidden relative bg-[#0B0B0F]"
        >
          <div style={{ width: `${contentWidthPx}px` }} className="relative">
            {/* 1. Thước thời gian (Ruler) */}
            <div
              onClick={handleSeekClick}
              className="h-7 relative border-b border-[#252530] bg-[#121218] cursor-pointer"
            >
              {rulerTicks.map((tk) => (
                <div
                  key={tk.sec}
                  style={{ left: `${tk.x}px` }}
                  className="absolute top-0 bottom-0 border-l border-[#2E2E3B] pl-1 text-[10px] font-mono text-zinc-400 flex items-center"
                >
                  {tk.label}
                </div>
              ))}
            </div>

            {/* 2. Phụ đề dịch (Tiếng Việt) — dùng geometry() + bounds() từ syncCore.ts */}
            <div className="h-9 relative border-b border-[#1E1E28] bg-[#101016]">
              {segments.map((seg) => {
                const g = geometry({ start: seg.start_ms, end: seg.end_ms }, pps);
                const err = bounds({ start: seg.start_ms, end: seg.end_ms }, videoDurationMs);
                return (
                  <div
                    key={`vi-${seg.segment_id}`}
                    style={{ left: `${g.left}px`, width: `${Math.max(18, g.width)}px` }}
                    title={`${seg.translated_text || seg.original_text}${err ? ` · ⚠ ${err}` : ""}`}
                    className={`absolute top-1 bottom-1 rounded px-1.5 text-[11px] text-white flex items-center truncate border ${
                      err
                        ? "bg-red-600/35 border-red-400"
                        : "bg-[#FF0033]/25 border-[#FF0033]/70"
                    }`}
                  >
                    {err ? `⚠ ${seg.translated_text || seg.original_text}` : seg.translated_text || "(Chưa dịch)"}
                  </div>
                );
              })}
            </div>

            {/* 3. Phụ đề gốc */}
            <div className="h-8 relative border-b border-[#1E1E28] bg-[#0E0E14]">
              {segments.map((seg) => {
                const g = geometry({ start: seg.start_ms, end: seg.end_ms }, pps);
                return (
                  <div
                    key={`orig-${seg.segment_id}`}
                    style={{ left: `${g.left}px`, width: `${Math.max(18, g.width)}px` }}
                    title={seg.original_text}
                    className="absolute top-1 bottom-1 rounded bg-amber-500/20 border border-amber-400/50 px-1.5 text-[10px] text-amber-100 flex items-center truncate"
                  >
                    {seg.original_text}
                  </div>
                );
              })}
            </div>

            {/* 4. Video Track + Waveform (75% Video Strip + 25% Cyan Waveform) */}
            <div className="h-16 relative border-b border-[#1E1E28] bg-[#13131B]">
              <div
                style={{ left: 0, width: `${videoWidthPx}px` }}
                className="absolute top-1 bottom-1 rounded-md border border-[#22D3EE]/80 overflow-hidden flex flex-col bg-gradient-to-r from-[#1D1D28] via-[#261420] to-[#1D1D28]"
              >
                <div className="flex-1 flex items-center justify-between px-3 text-[11px] text-white/90 font-medium">
                  <span className="flex items-center gap-1.5">
                    <Film className="w-3.5 h-3.5 text-[#FF0033]" />
                    Video Nguồn ({durationSec.toFixed(1)}s)
                  </span>
                  <span className="text-[10px] text-zinc-400 font-mono">Zoom {Math.round(zoomFactor * 100)}%</span>
                </div>
                <div className="h-4 bg-[#0B1218] border-t border-cyan-500/20 flex items-center gap-[2px] px-1 overflow-hidden">
                  {waveBars.map((h, idx) => (
                    <div
                      key={idx}
                      style={{ height: `${Math.max(20, h)}%` }}
                      className="flex-1 bg-[#22D3EE]/80 rounded-full min-w-[2px]"
                    />
                  ))}
                </div>
              </div>
            </div>

            {/* 5. Giọng nói gốc */}
            <div className="h-9 relative border-b border-[#1E1E28] bg-[#0F121A]">
              <div
                style={{ left: 0, width: `${videoWidthPx}px` }}
                className="absolute top-1.5 bottom-1.5 rounded bg-sky-500/20 border border-sky-400/50 px-2 flex items-center gap-1.5 text-[11px] text-sky-200"
              >
                <AudioWaveform className="w-3.5 h-3.5" />
                <span>Giọng gốc · {origVolume}%</span>
              </div>
            </div>

            {/* 6. Giọng lồng tiếng AI (áp dụng trực tiếp voiceOffsetMs cho Preview & Render) */}
            <div className="h-10 relative border-b border-[#1E1E28] bg-[#0E1318]">
              {segments.map((seg) => {
                const startWithOffset = Math.max(0, seg.start_ms + voiceOffsetMs);
                const dur = seg.tts_duration_ms && seg.tts_duration_ms > 0 ? seg.tts_duration_ms : seg.end_ms - seg.start_ms;
                const g = geometry({ start: startWithOffset, end: startWithOffset + dur }, pps);
                const over = videoDurationMs > 0 && startWithOffset + dur > videoDurationMs;
                const dubbed = seg.status === "dubbed";
                return (
                  <div
                    key={`dub-${seg.segment_id}`}
                    style={{ left: `${g.left}px`, width: `${Math.max(20, g.width)}px` }}
                    className={`absolute top-1 bottom-1 rounded px-1.5 text-[10px] flex items-center truncate border ${
                      over
                        ? "bg-red-500/30 border-red-400 text-red-100"
                        : dubbed
                        ? "bg-cyan-500/25 border-cyan-400 text-cyan-100"
                        : "bg-zinc-800/70 border-zinc-600 text-zinc-400"
                    }`}
                  >
                    {over ? "⚠ " : ""}
                    {seg.speaker_id} · #{seg.segment_id}
                  </div>
                );
              })}
            </div>

            {/* 7. Nhạc nền BGM */}
            <div className="h-8 relative border-b border-[#1E1E28] bg-[#0D1412]">
              <div
                style={{ left: 0, width: `${videoWidthPx}px` }}
                className="absolute top-1 bottom-1 rounded bg-emerald-500/15 border border-emerald-500/40 px-2 flex items-center text-[10px] text-emerald-300"
              >
                Nhạc nền & Hiệu ứng (BGM · {bgmVolume}%)
              </div>
            </div>

            {/* Vạch ranh giới cuối Video thực (KHÔNG giấu clip vượt biên) */}
            {videoEndBoundaryX !== null && (
              <div
                style={{ transform: `translateX(${videoEndBoundaryX}px)` }}
                title={`Biên cuối video gốc: ${fmtTime(videoDurationMs)}`}
                className="pointer-events-none absolute top-0 bottom-0 left-0 w-0 border-l-2 border-dashed border-red-500/80 z-10"
              />
            )}

            {/* 8. Con trỏ phát video (Playhead trắng sắc nét, bất biến khi Zoom) */}
            <div
              style={{ transform: `translateX(${playheadX}px)` }}
              className="pointer-events-none absolute top-0 bottom-0 left-0 w-[2px] bg-white z-20 will-change-transform"
            >
              <div className="w-3 h-3 -ml-[5px] bg-white rounded-b-sm shadow" />
            </div>
          </div>
        </div>
      </div>

      {/* KHU VỰC H: Thanh trộn âm lượng + Dời giọng (Preview & Render) + Cảnh báo đồng bộ thực */}
      <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-2 bg-[#111116] border-t border-[#252530] text-xs">
        <div className="flex flex-wrap items-center gap-4">
          <label className="flex items-center gap-2 text-zinc-300">
            <span>Giọng gốc</span>
            <input
              type="range"
              min={0}
              max={200}
              value={origVolume}
              onChange={(e) => setVolumes({ origVolume: Number(e.target.value) })}
              className="d98-slider w-20"
            />
            <span className="font-mono text-white w-9">{origVolume}%</span>
          </label>
          <label className="flex items-center gap-2 text-zinc-300">
            <span>Giọng lồng</span>
            <input
              type="range"
              min={0}
              max={200}
              value={dubVolume}
              onChange={(e) => setVolumes({ dubVolume: Number(e.target.value) })}
              className="d98-slider w-20"
            />
            <span className="font-mono text-white w-9">{dubVolume}%</span>
          </label>

          <div className="h-4 w-px bg-[#2A2A34]" />

          {/* Dời giọng theo ms: nối với cả Preview (audioPosition) & Render */}
          <div className="flex items-center gap-1.5 text-zinc-300">
            <span>Dời giọng (ms):</span>
            <input
              type="number"
              step={100}
              value={voiceOffsetMs}
              onChange={(e) => setVoiceOffsetMs(Number(e.target.value) || 0)}
              className="w-20 rounded bg-[#0A0A0E] border border-[#2A2A34] px-2 py-0.5 font-mono text-white text-xs outline-none focus:border-[#FF0033]"
            />
            <button
              onClick={() => commitVoiceOffsetToRender()}
              title="Xác nhận độ lệch giọng cho cả Preview và bộ Render"
              className="px-2 py-0.5 rounded bg-[#1E1E2A] hover:bg-[#FF0033] text-white text-[11px] font-semibold transition"
            >
              Áp dụng Render
            </button>
            <span className="font-mono text-[10px] text-zinc-500">
              {previewDubClock !== null ? `Dub@${(previewDubClock / 1000).toFixed(2)}s` : "Dub: im lặng"}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {warnings.length > 0 ? (
            <button
              onClick={() => setPlayheadMs(warnings[0].start_ms)}
              title={warnings.map((w) => w.message).join("\n")}
              className="px-2.5 py-1 rounded-md bg-red-500/20 border border-red-500/60 text-red-300 text-[11px] font-bold flex items-center gap-1.5 hover:bg-red-500/30 transition"
            >
              <AlertTriangle className="w-3.5 h-3.5" />
              <span>{warnings.length} cảnh báo đồng bộ</span>
            </button>
          ) : (
            <span className="px-2.5 py-1 rounded-md bg-emerald-500/15 border border-emerald-500/40 text-emerald-400 text-[11px] font-semibold flex items-center gap-1">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>0 cảnh báo</span>
            </span>
          )}
        </div>
      </div>

      {/* Danh sách cảnh báo vượt biên (nếu có) — bấm để nhảy trực tiếp tới câu lỗi */}
      {warnings.length > 0 && (
        <div className="px-3 py-1.5 bg-[#160B10] border-t border-red-500/30 flex flex-wrap gap-2">
          {warnings.slice(0, 6).map((w) => (
            <button
              key={w.warning_id}
              onClick={() => setPlayheadMs(w.start_ms)}
              className="text-[11px] px-2 py-0.5 rounded bg-red-500/15 hover:bg-red-500/30 border border-red-500/40 text-red-200 transition"
            >
              [{w.track_id}] {w.message}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
