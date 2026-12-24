import React from "react";
import { motion } from "framer-motion";
import {
  CheckCircle2,
  Clock,
  FolderCheck,
  Loader2,
  Play,
  RotateCcw,
  SkipForward,
  Square,
  XCircle,
} from "lucide-react";
import { useStudioStore } from "../store/studioStore";

const statusBadge = (status: string) => {
  switch (status) {
    case "running":
      return { text: "Đang chạy", cls: "bg-[#FF0033]/20 text-[#FF3355] border-[#FF0033]/60", Icon: Loader2, spin: true };
    case "done":
      return { text: "Hoàn tất", cls: "bg-emerald-500/20 text-emerald-400 border-emerald-500/50", Icon: CheckCircle2, spin: false };
    case "skipped":
      return { text: "Đã có · Bỏ qua", cls: "bg-cyan-500/20 text-cyan-300 border-cyan-500/50", Icon: SkipForward, spin: false };
    case "error":
      return { text: "Lỗi", cls: "bg-red-500/20 text-red-400 border-red-500/60", Icon: XCircle, spin: false };
    default:
      return { text: "Chờ xử lý", cls: "bg-zinc-800 text-zinc-400 border-zinc-700", Icon: Clock, spin: false };
  }
};

export const PipelinePanel: React.FC = () => {
  const {
    videoPathInput,
    setVideoPathInput,
    pipeline,
    checkpoints,
    startAutoPipeline,
    cancelAutoPipeline,
    selectProject,
  } = useStudioStore();

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
      {/* Cột trái: Điều khiển & 5 công đoạn thực tế */}
      <div className="lg:col-span-2 flex flex-col gap-4">
        <div className="rounded-xl border border-[#2A2A34] bg-[#14141A] p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-white">Bảng điều khiển Quy trình AI Tự động (5 công đoạn)</h2>
              <p className="text-xs text-zinc-400">
                Tự động kiểm tra dữ liệu thực tế: thiếu phụ đề tự chạy Tách Sub, thiếu bản dịch tự Dịch, không yêu cầu nhập SRT trước.
              </p>
            </div>
            <div className="flex items-center gap-2">
              {pipeline.running ? (
                <button
                  onClick={() => cancelAutoPipeline()}
                  className="px-3.5 py-2 rounded-lg bg-red-600/20 border border-red-500 text-red-300 hover:bg-red-600/30 text-xs font-semibold flex items-center gap-1.5"
                >
                  <Square className="w-3.5 h-3.5" />
                  <span>Hủy tác vụ</span>
                </button>
              ) : (
                <button
                  onClick={() => startAutoPipeline(true)}
                  className="px-4 py-2 rounded-lg bg-[#FF0033] hover:bg-[#FF2A55] text-white text-xs font-bold flex items-center gap-1.5 shadow-sm transition"
                >
                  <Play className="w-3.5 h-3.5" />
                  <span>Bắt đầu xử lý AI</span>
                </button>
              )}
            </div>
          </div>

          <div className="flex gap-2">
            <input
              type="text"
              value={videoPathInput}
              onChange={(e) => setVideoPathInput(e.target.value)}
              placeholder="Đường dẫn tệp video nguồn trên máy (VD: D:\Videos\tap01.mp4)..."
              className="flex-1 rounded-lg bg-[#0B0B0F] border border-[#2A2A34] focus:border-[#FF0033] outline-none px-3 py-2 text-xs text-white placeholder:text-zinc-500"
            />
          </div>

          {/* Thanh tiến trình thực tế */}
          <div className="space-y-1">
            <div className="flex justify-between text-xs">
              <span className="text-zinc-300">{pipeline.summary}</span>
              <span className="font-mono font-bold text-[#22D3EE]">{pipeline.percent}%</span>
            </div>
            <div className="h-2.5 w-full rounded-full bg-[#0A0A0E] overflow-hidden border border-[#252530]">
              <motion.div
                className="h-full bg-gradient-to-r from-[#FF0033] to-[#22D3EE]"
                initial={false}
                animate={{ width: `${pipeline.percent}%` }}
                transition={{ duration: 0.25 }}
              />
            </div>
          </div>

          {/* 5 thẻ công đoạn */}
          <div className="space-y-2 pt-1">
            {pipeline.stages.map((st) => {
              const badge = statusBadge(st.status);
              const Icon = badge.Icon;
              return (
                <motion.div
                  key={st.code}
                  layout
                  className="flex items-center justify-between gap-3 rounded-lg border border-[#252530] bg-[#0E0E13] px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-white">{st.title}</div>
                    <div className="text-[11px] text-zinc-400 truncate">{st.detail}</div>
                  </div>
                  <span
                    className={`shrink-0 px-2.5 py-1 rounded-md border text-[11px] font-semibold flex items-center gap-1.5 ${badge.cls}`}
                  >
                    <Icon className={`w-3.5 h-3.5 ${badge.spin ? "animate-spin" : ""}`} />
                    {badge.text}
                  </span>
                </motion.div>
              );
            })}
          </div>

          {pipeline.output_video && (
            <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-300 flex items-center gap-2">
              <FolderCheck className="w-4 h-4 shrink-0" />
              <span className="truncate">Thành phẩm MP4: {pipeline.output_video}</span>
            </div>
          )}
          {pipeline.error && (
            <div className="rounded-lg border border-red-500/50 bg-red-500/10 px-3 py-2 text-xs text-red-300">
              {pipeline.error}
            </div>
          )}
        </div>

        {/* Nhật ký thời gian thực */}
        <div className="rounded-xl border border-[#2A2A34] bg-[#0D0D12] p-3">
          <div className="text-xs font-bold text-zinc-300 mb-2">Nhật ký công đoạn (Real-time Worker Log)</div>
          <div className="h-36 overflow-y-auto font-mono text-[11px] text-zinc-400 space-y-1 bg-[#08080A] rounded-lg p-2.5 border border-[#20202A]">
            {pipeline.logs.length === 0 ? (
              <div className="text-zinc-600">Chưa có nhật ký chạy nền.</div>
            ) : (
              pipeline.logs.map((line, i) => <div key={i}>{line}</div>)
            )}
          </div>
        </div>
      </div>

      {/* Cột phải: Checkpoint & Khôi phục tác vụ */}
      <div className="rounded-xl border border-[#2A2A34] bg-[#14141A] p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <RotateCcw className="w-4 h-4 text-[#FF0033]" />
            <span>Checkpoint & Khôi phục</span>
          </h3>
          <span className="text-[11px] text-zinc-400">{checkpoints.length} bản lưu</span>
        </div>
        <div className="flex-1 space-y-2 overflow-y-auto max-h-[420px]">
          {checkpoints.length === 0 ? (
            <div className="text-xs text-zinc-500 py-8 text-center">
              Checkpoint tự động lưu sau mỗi lô dịch & công đoạn xử lý.
            </div>
          ) : (
            checkpoints.map((cp) => (
              <div
                key={cp.path}
                className="rounded-lg border border-[#252530] bg-[#0D0D12] p-2.5 space-y-1.5"
              >
                <div className="flex items-center justify-between text-xs">
                  <span className="font-mono font-bold text-white">Job #{cp.job_id}</span>
                  <span className="text-[10px] text-zinc-400">{cp.updated_at}</span>
                </div>
                <div className="text-[11px] text-zinc-400 truncate">{cp.video_path || `Project #${cp.project_id}`}</div>
                <div className="flex items-center justify-between pt-1">
                  <span className="text-[11px] text-[#22D3EE]">{cp.segments_count} câu thoại</span>
                  {cp.project_id > 0 && (
                    <button
                      onClick={() => selectProject(cp.project_id)}
                      className="px-2 py-1 rounded bg-[#1E1E28] hover:bg-[#FF0033] text-white text-[11px] font-semibold transition"
                    >
                      Khôi phục
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
