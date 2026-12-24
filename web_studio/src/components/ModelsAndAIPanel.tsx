import React from "react";
import {
  CheckCircle2,
  Cpu,
  HardDrive,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Wrench,
} from "lucide-react";
import { useStudioStore } from "../store/studioStore";

export const ModelsAndAIPanel: React.FC<{ mode: "models" | "ai" }> = ({ mode }) => {
  const { models, aiStatus, hardware, checkingAI, refreshModels, validateModelVocab, checkAIConnection } =
    useStudioStore();

  if (mode === "models") {
    return (
      <div className="rounded-xl border border-[#2A2A34] bg-[#14141A] p-4 space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-white">Quản lý Model AI & Kiểm định Vocabulary (Whisper / CTranslate2)</h2>
            <p className="text-xs text-zinc-400">
              Hiển thị toàn bộ model đã cài đặt trên máy, kiểm tra toàn vẹn file từ vựng chống lỗi &quot;Cannot load the vocabulary&quot;.
            </p>
          </div>
          <button
            onClick={() => refreshModels()}
            className="px-3 py-1.5 rounded-lg bg-[#1E1E28] hover:bg-[#2A2A38] text-xs text-white flex items-center gap-1.5"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Quét lại</span>
          </button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {models.map((m) => (
            <div key={m.id} className="rounded-lg border border-[#252530] bg-[#0D0D12] p-3 flex flex-col justify-between gap-2">
              <div className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-white truncate">{m.name}</span>
                  <span
                    className={`px-2 py-0.5 rounded text-[10px] font-semibold ${
                      m.installed ? "bg-emerald-500/20 text-emerald-400" : "bg-zinc-800 text-zinc-400"
                    }`}
                  >
                    {m.installed ? "Đã cài" : "Chưa tải"}
                  </span>
                </div>
                <div className="text-[11px] text-zinc-400">
                  Nhóm: {m.category} {m.size_mb ? `· ~${m.size_mb} MB` : ""}
                </div>
                {m.vocab_ok !== null && (
                  <div className={`text-[11px] flex items-center gap-1 ${m.vocab_ok ? "text-emerald-400" : "text-red-400"}`}>
                    {m.vocab_ok ? <ShieldCheck className="w-3.5 h-3.5" /> : <ShieldAlert className="w-3.5 h-3.5" />}
                    <span className="truncate">{m.vocab_message || (m.vocab_ok ? "Vocabulary hợp lệ" : "Thiếu file Vocabulary")}</span>
                  </div>
                )}
              </div>
              {m.installed && (
                <button
                  onClick={() => validateModelVocab(m.id)}
                  className="mt-1 px-2.5 py-1.5 rounded bg-[#1C1C26] hover:bg-[#FF0033] text-white text-[11px] font-semibold flex items-center justify-center gap-1.5 transition"
                >
                  <Wrench className="w-3.5 h-3.5" />
                  <span>Kiểm tra Vocabulary</span>
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
      {/* Gemini API & 5 quyền truy cập (HTTP 403 Diagnostics) */}
      <div className="lg:col-span-2 rounded-xl border border-[#2A2A34] bg-[#14141A] p-4 space-y-4">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-white flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-[#FF0033]" />
              <span>Gemini API & Kiểm tra quyền truy cập (HTTP 403)</span>
            </h2>
            <p className="text-xs text-zinc-400">
              API Key được lưu bảo mật trong Windows Credential Manager tại backend Python — không bao giờ lưu trên giao diện Web.
            </p>
          </div>
          <button
            onClick={() => checkAIConnection()}
            disabled={checkingAI}
            className="px-3.5 py-2 rounded-lg bg-[#FF0033] hover:bg-[#FF2A55] disabled:opacity-60 text-white text-xs font-bold flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${checkingAI ? "animate-spin" : ""}`} />
            <span>{checkingAI ? "Đang kiểm tra..." : "Kiểm tra quyền & Model"}</span>
          </button>
        </div>

        <div className="flex items-center gap-3 rounded-lg border border-[#252530] bg-[#0D0D12] px-3 py-2.5 text-xs">
          <KeyRound className="w-4 h-4 text-[#22D3EE]" />
          <span className="text-zinc-300">
            Trạng thái API Key (Backend):{" "}
            <strong className={aiStatus?.has_api_key ? "text-emerald-400" : "text-amber-400"}>
              {aiStatus?.has_api_key ? "Đã cấu hình bảo mật" : "Chưa thiết lập (mở Cài đặt trên Desktop để nhập Key)"}
            </strong>
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {(aiStatus?.capabilities || []).length === 0 ? (
            <div className="col-span-2 text-xs text-zinc-500 py-6 text-center border border-dashed border-[#2A2A34] rounded-lg">
              {aiStatus?.summary || "Nhấn 'Kiểm tra quyền & Model' để xác thực 5 năng lực Gemini AI."}
            </div>
          ) : (
            aiStatus!.capabilities.map((cap) => (
              <div key={cap.code} className="rounded-lg border border-[#252530] bg-[#0D0D12] p-3 space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-white">{cap.title}</span>
                  <span
                    className={`px-2 py-0.5 rounded text-[10px] font-semibold ${
                      cap.status === "ready" || cap.status === "connected"
                        ? "bg-emerald-500/20 text-emerald-400"
                        : "bg-red-500/20 text-red-400"
                    }`}
                  >
                    {cap.status}
                  </span>
                </div>
                <div className="text-[11px] text-zinc-400">{cap.detail}</div>
                {cap.model_id && <div className="text-[10px] font-mono text-[#22D3EE]">Model: {cap.model_id}</div>}
              </div>
            ))
          )}
        </div>
      </div>

      {/* NVIDIA GPU / CPU / RAM Telemetry */}
      <div className="rounded-xl border border-[#2A2A34] bg-[#14141A] p-4 space-y-3">
        <h3 className="text-sm font-bold text-white flex items-center gap-2">
          <Cpu className="w-4 h-4 text-[#22D3EE]" />
          <span>Hiệu năng Phần cứng (GPU / CPU / RAM)</span>
        </h3>
        {hardware ? (
          <div className="space-y-2.5 text-xs">
            <div className="rounded-lg bg-[#0D0D12] border border-[#252530] p-3 space-y-1">
              <div className="text-zinc-400">Card đồ họa (NVIDIA CUDA)</div>
              <div className="font-bold text-white flex items-center gap-1.5">
                <CheckCircle2 className={`w-3.5 h-3.5 ${hardware.cuda_available ? "text-emerald-400" : "text-amber-400"}`} />
                <span>{hardware.gpu_name}</span>
              </div>
              {hardware.vram_total_mb > 0 && (
                <div className="text-[11px] font-mono text-[#22D3EE]">
                  VRAM: {hardware.vram_used_mb} / {hardware.vram_total_mb} MB ({hardware.gpu_util_pct}% GPU)
                </div>
              )}
            </div>
            <div className="rounded-lg bg-[#0D0D12] border border-[#252530] p-3 flex items-center justify-between">
              <span className="text-zinc-400 flex items-center gap-1.5">
                <HardDrive className="w-3.5 h-3.5" /> RAM hệ thống
              </span>
              <span className="font-mono text-white">
                {hardware.ram_used_pct.toFixed(0)}% / {hardware.ram_total_gb} GB
              </span>
            </div>
            <div className="rounded-lg bg-[#0D0D12] border border-[#252530] p-3 flex items-center justify-between">
              <span className="text-zinc-400">Nhân CPU khả dụng</span>
              <span className="font-mono text-white">{hardware.cpu_cores} luồng</span>
            </div>
          </div>
        ) : (
          <div className="text-xs text-zinc-500">Đang đo thông số phần cứng...</div>
        )}
      </div>
    </div>
  );
};
