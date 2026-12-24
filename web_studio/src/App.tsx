import React, { useEffect } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  Clapperboard,
  Cpu,
  Layers,
  Package,
  Play,
  Sparkles,
  Wifi,
  WifiOff,
} from "lucide-react";
import { ModelsAndAIPanel } from "./components/ModelsAndAIPanel";
import { PipelinePanel } from "./components/PipelinePanel";
import { SyncedTimeline } from "./components/SyncedTimeline";
import { StudioTab, useStudioStore } from "./store/studioStore";

export const App: React.FC = () => {
  const {
    activeTab,
    wsConnected,
    brandName,
    appVersion,
    hardware,
    projects,
    activeProjectId,
    segments,
    pipeline,
    toastMessage,
    setActiveTab,
    setToast,
    bootstrap,
    connectWebSocket,
    selectProject,
    startAutoPipeline,
  } = useStudioStore();

  useEffect(() => {
    bootstrap();
    connectWebSocket();
  }, [bootstrap, connectWebSocket]);

  const navItems: { id: StudioTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { id: "studio", label: "Studio & Timeline 9 lớp", icon: Clapperboard },
    { id: "pipeline", label: "Quy trình AI 5 bước", icon: Layers },
    { id: "models", label: "Model AI & Vocabulary", icon: Package },
    { id: "ai", label: "Gemini API & GPU", icon: Sparkles },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-[#08080A] text-[#F5F5F7]">
      {/* Header thương hiệu Demo98 VietSub (Đen – Đỏ – Trắng) */}
      <header className="h-14 px-4 border-b border-[#24242E] bg-[#0D0D11]/95 backdrop-blur flex items-center justify-between gap-4 sticky top-0 z-30">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-[#080808] border border-[#FF0033]/60 flex items-center justify-center font-black tracking-tight text-sm">
            <span className="text-white">D</span>
            <span className="text-[#FF0033]">98</span>
          </div>
          <div>
            <div className="text-sm font-extrabold tracking-tight">
              <span className="text-white">Demo</span>
              <span className="text-[#FF0033]">98</span>{" "}
              <span className="text-white">VietSub</span>{" "}
              <span className="text-[11px] font-mono text-zinc-400">Web Studio v{appVersion}</span>
            </div>
            <div className="text-[11px] text-zinc-400">Dịch phim • Lồng tiếng AI • Synchronized Timeline</div>
          </div>
        </div>

        {/* Navigation Pills */}
        <nav className="flex items-center gap-1.5 bg-[#121218] p-1 rounded-xl border border-[#24242E]">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveTab(item.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition ${
                  active
                    ? "bg-[#FF0033] text-white shadow-sm"
                    : "text-zinc-400 hover:text-white hover:bg-white/5"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Status pills: GPU + WebSocket */}
        <div className="flex items-center gap-2 text-xs">
          {hardware && (
            <div className="hidden xl:flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#14141A] border border-[#252530] text-zinc-300">
              <Cpu className="w-3.5 h-3.5 text-[#22D3EE]" />
              <span className="truncate max-w-[160px]">{hardware.gpu_name}</span>
            </div>
          )}
          <div
            className={`px-2.5 py-1 rounded-lg border flex items-center gap-1.5 font-medium ${
              wsConnected
                ? "bg-emerald-500/10 border-emerald-500/40 text-emerald-400"
                : "bg-amber-500/10 border-amber-500/40 text-amber-300"
            }`}
          >
            {wsConnected ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
            <span>{wsConnected ? "Backend Online" : "Đang kết nối..."}</span>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 p-4 max-w-[1680px] w-full mx-auto flex flex-col gap-4">
        {toastMessage && (
          <div className="rounded-lg border border-[#FF0033]/50 bg-[#FF0033]/10 px-3.5 py-2 text-xs text-white flex items-center justify-between">
            <span>{toastMessage}</span>
            <button onClick={() => setToast("")} className="text-zinc-300 hover:text-white font-bold px-2">
              ×
            </button>
          </div>
        )}

        <AnimatePresence mode="wait">
          <motion.div
            key={activeTab}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16 }}
            className="flex flex-col gap-4"
          >
            {activeTab === "studio" && (
              <>
                {/* Thanh chọn dự án + Khởi chạy nhanh Auto Pipeline */}
                <div className="rounded-xl border border-[#2A2A34] bg-[#131319] p-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <span className="text-xs font-semibold text-zinc-400">Dự án:</span>
                    <select
                      value={activeProjectId ?? ""}
                      onChange={(e) => e.target.value && selectProject(Number(e.target.value))}
                      className="rounded-lg bg-[#0A0A0E] border border-[#2A2A34] px-3 py-1.5 text-xs text-white outline-none focus:border-[#FF0033]"
                    >
                      {projects.length === 0 && <option value="">Chưa có dự án trong DB</option>}
                      {projects.map((p) => (
                        <option key={p.id} value={p.id}>
                          #{p.id} · {p.name} ({p.segments_count} câu)
                        </option>
                      ))}
                    </select>
                    <span className="text-xs text-zinc-400 flex items-center gap-1.5">
                      <Activity className="w-3.5 h-3.5 text-[#22D3EE]" />
                      <span>
                        {segments.length} câu thoại · Tiến trình: <strong className="text-white">{pipeline.percent}%</strong>
                      </span>
                    </span>
                  </div>

                  <button
                    onClick={() => startAutoPipeline(true)}
                    disabled={pipeline.running}
                    className="px-4 py-1.5 rounded-lg bg-[#FF0033] hover:bg-[#FF2A55] disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 transition"
                  >
                    <Play className="w-3.5 h-3.5" />
                    <span>{pipeline.running ? "Đang xử lý AI..." : "Bắt đầu xử lý AI (5 bước)"}</span>
                  </button>
                </div>

                {/* Timeline 9 lớp đồng bộ thu phóng */}
                <SyncedTimeline />
              </>
            )}

            {activeTab === "pipeline" && <PipelinePanel />}
            {activeTab === "models" && <ModelsAndAIPanel mode="models" />}
            {activeTab === "ai" && <ModelsAndAIPanel mode="ai" />}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
};

export default App;
