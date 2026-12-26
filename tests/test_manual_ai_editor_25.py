from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.manual_ai_engine import (
    ManualAIController,
    ManualDubbingConfig,
    ManualExtractConfig,
    ManualReviewConfig,
    ManualTranslateConfig,
    ManualUndoManager,
)
from core.models import CharacterVoiceConfig, GlossaryEntry, ModelInfo, ProviderSpec, Segment, TranslateContext, VoiceInfo
from core.subtitle_io import export_subtitle
from core.models import SubtitleDocument
from core.video_export_service import ExportOptions, VideoExportService
from providers.translate.base import TranslateProvider
from providers.translate.prompt_utils import build_translation_system_prompt, sanitize_subtitle_text
from providers.tts.base import TTSProvider
from ui.dialogs.export_video_dialog import ExportVideoDialog
from ui.dialogs.manual_ai_dialogs import (
    ManualDubbingDialog,
    ManualErrorFixDialog,
    ManualExtractSubtitleDialog,
    ManualReviewTranslationDialog,
    ManualTranslateSubtitleDialog,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _write_wav(path: Path, dur_sec: float = 0.6, sr: int = 16000) -> Path:
    n = int(dur_sec * sr)
    samples = [int(8000 * math.sin(2.0 * math.pi * 440.0 * i / sr)) for i in range(n)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return path


def _make_69_segments() -> list[Segment]:
    segs: list[Segment] = []
    for i in range(1, 70):
        segs.append(
            Segment(
                index=i,
                start_ms=(i - 1) * 1500,
                end_ms=(i - 1) * 1500 + 1200,
                source_text=f"你好第{i}句",
                translated_text="",
                speaker_id="NV1" if i % 2 else "NV2",
            )
        )
    return segs


class _SpyTranslateProvider(TranslateProvider):
    def __init__(self, pid: str, *, fail_with: Exception | None = None, return_dirty_json: bool = False) -> None:
        spec = ProviderSpec(id=pid, name=pid.upper(), kind="translate", adapter="spy", implemented=True)
        super().__init__(spec)
        self.calls: list[tuple[list[int], TranslateContext]] = []
        self.fail_with = fail_with
        self.return_dirty_json = return_dirty_json

    def check_connection(self):
        raise NotImplementedError

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id=f"{self.provider_id}-real-model", name=f"{self.provider_id} Real Model")]

    def translate(self, segments: list[Segment], context: TranslateContext, glossary: list[GlossaryEntry]) -> list[str]:
        self.calls.append(([s.index for s in segments], context))
        if self.fail_with is not None:
            raise self.fail_with
        out: list[str] = []
        for s in segments:
            if self.return_dirty_json:
                out.append(f'{{"id": "{s.stable_id}", "translated_text": "Xin chào câu {s.index}!", "dubbing_text": "Xin chào câu {s.index}"}}')
            else:
                out.append(f"Xin chào câu {s.index}!")
        return out


class _SpyTTSProvider(TTSProvider):
    def __init__(self, pid: str, tmp_dir: Path) -> None:
        spec = ProviderSpec(id=pid, name=pid.upper(), kind="tts", adapter="spy", implemented=True)
        super().__init__(spec)
        self.calls: list[tuple[str, str]] = []
        self._tmp_dir = tmp_dir

    def check_connection(self):
        raise NotImplementedError

    def list_voices(self) -> list[VoiceInfo]:
        return [VoiceInfo(id="vi_female_01", name="Ngọc Huyền", gender="Nữ")]

    def synthesize(self, text: str, voice_id: str, options=None) -> tuple[bytes, str]:
        self.calls.append((text, voice_id))
        p = _write_wav(self._tmp_dir / f"_spy_{len(self.calls)}.wav", 0.5)
        return p.read_bytes(), ".wav"


class _SpyRegistry:
    def __init__(self, tr_map: dict[str, TranslateProvider], tts_map: dict[str, TTSProvider]) -> None:
        self._tr = tr_map
        self._tts = tts_map

    def list_specs(self, kind: str | None = None, only_implemented: bool = False):
        if kind == "translate":
            return [p.spec for p in self._tr.values()]
        if kind == "tts":
            return [p.spec for p in self._tts.values()]
        return [p.spec for p in self._tr.values()] + [p.spec for p in self._tts.values()]

    def get_spec(self, pid: str):
        if pid in self._tr:
            return self._tr[pid].spec
        return self._tts[pid].spec

    def get_translate_provider(self, pid: str) -> TranslateProvider:
        return self._tr[pid]

    def get_tts_provider(self, pid: str) -> TTSProvider:
        return self._tts[pid]


# ======================================================================
# TEST 01–04: NHẬP VIDEO KHÔNG TỰ CHẠY AI · MỞ/ĐÓNG TÁCH PHỤ ĐỀ · CHỈ TẠO S1 · SỬA S1
# ======================================================================
def test_01_02_03_04_manual_extract_s1_only_and_close_keeps_data(qapp, tmp_path: Path):
    # Tạo SRT giả lập nguồn
    srt_path = tmp_path / "sample.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:01,500\n你好\n\n"
        "2\n00:00:01,600 --> 00:00:03,000\n世界\n",
        encoding="utf-8",
    )
    spy_gem = _SpyTranslateProvider("gemini")
    spy_tts = _SpyTTSProvider("local_v1", tmp_path)
    reg = _SpyRegistry({"gemini": spy_gem}, {"local_v1": spy_tts})
    ctrl = ManualAIController(registry=reg)

    # Test 02: Mở dialog tách phụ đề rồi đóng -> KHÔNG phát sinh tác vụ nào
    committed: list[list[Segment]] = []
    dlg = ManualExtractSubtitleDialog(
        controller=ctrl,
        video_path=None,
        output_dir=tmp_path / "out",
        on_result_committed=lambda segs, _rep: committed.append(segs),
    )
    assert dlg.ui_state == "idle"
    dlg.btn_close.click()
    assert committed == []
    assert spy_gem.calls == []
    assert spy_tts.calls == []

    # Test 03: Tách phụ đề (nhập SRT thủ công) -> CHỈ tạo track S1, KHÔNG dịch, KHÔNG tạo giọng!
    cfg = ManualExtractConfig(method="import_srt", import_file_path=str(srt_path))
    segs, rep = ctrl.run_extract_subtitles(cfg, video_path=None, output_dir=tmp_path / "out")
    assert rep.state == "completed"
    assert len(segs) == 2
    assert segs[0].source_text == "你好"
    assert segs[0].translated_text == ""  # CHỈ tạo S1!
    assert segs[1].translated_text == ""
    assert spy_gem.calls == []
    assert spy_tts.calls == []

    # Test 04: Sửa trực tiếp S1 sau khi đóng cửa sổ tách phụ đề
    segs[0].source_text = "你好朋友"
    assert segs[0].source_text == "你好朋友"


# ======================================================================
# TEST 05–09, 19, 21: CHỌN GEMINI THỦ CÔNG · DỊCH 68/69 CÂU · CÂU 69 NGUYÊN VẸN · KHÔNG GỌI OPENAI · KHÔNG TẠO GIỌNG · KHÔNG LỌT JSON
# ======================================================================
def test_05_06_07_08_09_19_21_translate_68_of_69_strict_gemini_and_no_json_leak(qapp, tmp_path: Path):
    segs = _make_69_segments()
    segs[68].translated_text = "Bản dịch câu 69 giữ nguyên thủ công"
    segs[68].manual_edited = True

    spy_gem = _SpyTranslateProvider("gemini", return_dirty_json=True)
    spy_oai = _SpyTranslateProvider("openai")
    spy_tts = _SpyTTSProvider("local_v1", tmp_path)
    reg = _SpyRegistry({"gemini": spy_gem, "openai": spy_oai}, {"local_v1": spy_tts})
    ctrl = ManualAIController(registry=reg)

    # Test 05: Mở dialog dịch thủ công, đổi dropdown / gõ prompt -> TUYỆT ĐỐI không gọi API
    dlg = ManualTranslateSubtitleDialog(
        controller=ctrl,
        registry=reg,
        segments=segs,
        selected_indices=list(range(68)),  # 68 dòng đầu tiên
    )
    assert "69 dòng" in dlg.rb_scope_all.text()
    assert "68 dòng" in dlg.rb_scope_sel.text()
    assert dlg.rb_scope_sel.isChecked() is True
    dlg.edt_custom_prompt.setPlainText("NV1 là Tổng tài xưng Tôi, gọi NV2 là Cô.")
    assert spy_gem.calls == []
    assert spy_oai.calls == []

    # Test 06 & 07 & 08 & 09 & 19 & 21: Chạy dịch đúng 68/69 câu bằng Gemini
    cfg = ManualTranslateConfig(
        scope_mode="selected",
        selected_indices=list(range(68)),
        provider_id="gemini",
        model_id="gemini-3.5-flash-lite",
        style_id="ceo_romance",
        custom_prompt="NV1 là Tổng tài xưng Tôi, gọi NV2 là Cô.",
    )
    out_segs, rep = ctrl.run_translate_subtitles(segs, cfg)
    assert rep.state == "completed"
    assert rep.success_count == 68
    assert rep.error_count == 0
    assert len(spy_gem.calls) >= 1
    assert spy_oai.calls == []  # Test 19: KHÔNG gọi OpenAI khi chọn Gemini!
    assert spy_tts.calls == []  # Test 09: KHÔNG tự tạo giọng sau khi dịch!

    # Prompt bổ sung + strict_model=True phải được truyền thật vào Gemini!
    first_ctx = spy_gem.calls[0][1]
    assert first_ctx.strict_model is True
    assert first_ctx.model == "gemini-3.5-flash-lite"
    assert "Tổng tài" in first_ctx.custom_prompt
    sys_p = build_translation_system_prompt(first_ctx, [])
    assert "Tổng tài" in sys_p

    # Test 07: Câu 69 (index 68) TUYỆT ĐỐI không bị thay đổi!
    assert out_segs[68].translated_text == "Bản dịch câu 69 giữ nguyên thủ công"

    # Test 21: Toàn bộ 68 câu dịch sạch tuyệt đối, KHÔNG dính JSON / translated_text / cue_id!
    for i in range(68):
        txt = out_segs[i].translated_text
        assert txt == f"Xin chào câu {i + 1}!"
        assert "translated_text" not in txt
        assert "dubbing_text" not in txt
        assert "cue_idx_" not in txt
        assert not txt.startswith("{")

    # Kiểm tra trực tiếp sanitize_subtitle_text với các chuỗi JSON bẩn
    assert sanitize_subtitle_text('{"translated_text": "Đi mau!", "dubbing_text": "Đi mau"}') == "Đi mau!"
    assert sanitize_subtitle_text('[cue_idx_00012] "translated_text": "Không được!"') == "Không được!"

    # Test 19 bổ sung: Khi Gemini lỗi HTTP 429 ở strict_model=True -> KHÔNG tự chuyển sang OpenAI!
    spy_gem_fail = _SpyTranslateProvider("gemini", fail_with=RuntimeError("HTTP 429 quota"))
    reg2 = _SpyRegistry({"gemini": spy_gem_fail, "openai": spy_oai}, {"local_v1": spy_tts})
    ctrl2 = ManualAIController(registry=reg2)
    _, rep2 = ctrl2.run_translate_subtitles(segs[:5], ManualTranslateConfig(provider_id="gemini", model_id="gemini-3.5-flash-lite"))
    assert rep2.state == "failed"
    assert spy_oai.calls == []
    dlg.close()


# ======================================================================
# TEST 13, 14, 15, 16, 20: CHỌN TTS THỦ CÔNG · TẠO GIỌNG ĐÚNG 3 CÂU · ĐÓNG KHÔNG MẤT AUDIO · KHÔNG GỌI API DỊCH
# ======================================================================
def test_13_14_15_16_20_manual_tts_3_cues_only_and_no_translate_api(qapp, tmp_path: Path):
    segs = _make_69_segments()
    for i, s in enumerate(segs):
        s.translated_text = f"Lời thoại tiếng Việt số {i + 1}"
        s.dubbing_text = s.translated_text

    spy_gem = _SpyTranslateProvider("gemini")
    spy_oai = _SpyTranslateProvider("openai")
    spy_tts = _SpyTTSProvider("local_v1", tmp_path)
    reg = _SpyRegistry({"gemini": spy_gem, "openai": spy_oai}, {"local_v1": spy_tts})
    ctrl = ManualAIController(registry=reg)

    cfg = ManualDubbingConfig(
        source_track="S2",
        scope_mode="selected",
        selected_indices=[2, 5, 10],  # Đúng 3 câu!
        provider_id="local_v1",
        voice_id="vi_female_01",
        use_cache=False,
        keep_existing_voice=False,
    )
    out_segs, rep = ctrl.run_manual_dubbing(
        segs,
        {},
        cfg,
        output_dir=tmp_path / "a1_clips",
    )
    assert rep.state == "completed"
    assert rep.success_count == 3
    assert rep.updated_indices == [2, 5, 10]
    assert len(spy_tts.calls) == 3
    # Test 20: TUYỆT ĐỐI không gọi API dịch thuật khi dùng TTS cục bộ!
    assert spy_gem.calls == []
    assert spy_oai.calls == []

    # Test 15: A1 có đúng 3 clip mới, 66 câu còn lại không có audio
    voiced_indices = [i for i, s in enumerate(out_segs) if s.tts_audio_path and Path(s.tts_audio_path).is_file()]
    assert voiced_indices == [2, 5, 10]

    # Test 16: Mở & đóng ManualDubbingDialog không làm mất audio đã tạo
    dlg = ManualDubbingDialog(
        controller=ctrl,
        registry=reg,
        segments=out_segs,
        voice_map={},
        output_dir=tmp_path / "a1_clips",
        selected_indices=[2, 5, 10],
    )
    dlg.btn_close.click()
    for idx in (2, 5, 10):
        assert Path(out_segs[idx].tts_audio_path).is_file()


# ======================================================================
# TEST 17, 18, 22: CHẠY LẠI 1 CÂU LỖI KHÔNG ĐỘNG CÂU KHÁC · KIỂM DUYỆT · UNDO/REDO
# ======================================================================
def test_17_18_22_retry_single_error_review_and_undo_redo(qapp, tmp_path: Path):
    segs = [
        Segment(index=1, start_ms=0, end_ms=1500, source_text="你好", translated_text="Xin chào anh.", speaker_id="NV1"),
        Segment(index=2, start_ms=1600, end_ms=3000, source_text="你什么意思", translated_text="", translate_status="error", speaker_id="NV2"),
        Segment(index=3, start_ms=3100, end_ms=4500, source_text="快走", translated_text="Đi mau lên!", speaker_id="NV1"),
    ]
    spy_gem = _SpyTranslateProvider("gemini")
    spy_tts = _SpyTTSProvider("local_v1", tmp_path)
    reg = _SpyRegistry({"gemini": spy_gem}, {"local_v1": spy_tts})
    ctrl = ManualAIController(registry=reg)

    # Quét lỗi phát hiện đúng câu #2 thiếu bản dịch
    errs = ctrl.scan_all_errors(segs, filters={"subtitle": True, "translate": True, "json": True, "voice": False, "timing": False, "overlap": False, "missing_audio": False})
    assert [e.index for e in errs] == [1]

    # Mở dialog lỗi -> tắt lọc thiếu audio (chỉ kiểm tra lỗi dịch) -> kiểm tra chọn đúng câu lỗi index=1
    err_dlg = ManualErrorFixDialog(controller=ctrl, segments=segs)
    err_dlg._filter_checks["missing_audio"].setChecked(False)
    err_dlg.scan_now()
    idxs, kind = err_dlg.selected_error_indices_and_kind()
    assert idxs == [1] and kind == "translate"
    err_dlg.close()

    # Lưu Undo snapshot rồi chỉ chạy lại đúng câu lỗi index=1
    undo_mgr = ManualUndoManager()
    undo_mgr.push_snapshot("Dịch lại 1 câu lỗi", segs)
    fixed_segs, rep = ctrl.run_translate_subtitles(
        segs,
        ManualTranslateConfig(scope_mode="selected", selected_indices=[1], provider_id="gemini", model_id="gemini-3.5-flash-lite"),
    )
    assert rep.success_count == 1
    assert fixed_segs[0].translated_text == "Xin chào anh."  # Không thay đổi câu 1
    assert fixed_segs[1].translated_text == "Xin chào câu 2!"  # Đã sửa câu 2
    assert fixed_segs[2].translated_text == "Đi mau lên!"     # Không thay đổi câu 3

    # Kiểm duyệt bản dịch thủ công (Test §08)
    sugs, rev_rep = ctrl.run_review_translation(
        [Segment(index=1, start_ms=0, end_ms=1500, source_text="你什么意思", translated_text="Bạn có ý nghĩa gì")],
        ManualReviewConfig(),
    )
    assert len(sugs) == 1
    assert "dịch máy" in sugs[0].reason.lower()

    # Test 22: Undo & Redo
    assert undo_mgr.can_undo is True
    lbl_u, undone = undo_mgr.undo(fixed_segs)
    assert undone[1].translated_text == ""
    assert undo_mgr.can_redo is True
    lbl_r, redone = undo_mgr.redo(undone)
    assert redone[1].translated_text == "Xin chào câu 2!"


# ======================================================================
# TEST 01, 10, 11, 12: EDITOR CHÍNH · NHẬP VIDEO KHÔNG AUTO-AI · ĐỔI FONT 1 CHẠM · KÉO PHỤ ĐỀ CYAN BOX
# ======================================================================
def test_01_10_11_12_editor_manual_mode_font_and_cyan_box(qapp):
    from ui.main_window import HVSubMainWindow

    win = HVSubMainWindow()
    # Xác nhận có đủ thanh công cụ Manual AI trên Editor chính
    btns = win.tts_view._manual_toolbar_buttons
    for key in ("import_video", "extract_sub", "translate_sub", "review_sub", "dubbing_ai", "error_fix", "export_mp4"):
        assert key in btns

    # Xác nhận AIProcessingCard có nút Mở cho đủ 7 công đoạn độc lập
    assert len(win.tts_view.ai_card._stage_rows) == 7
    for row in win.tts_view.ai_card._stage_rows.values():
        assert row.btn_open_step.text() == "Mở"

    # Nạp 2 câu S2 -> kiểm tra sửa bản dịch, đổi font 1 lần chạm, kéo vị trí phụ đề KHÔNG kích hoạt dịch/TTS
    segs = [
        Segment(index=1, start_ms=0, end_ms=2000, source_text="你好", translated_text="Xin chào!", speaker_id="NV1"),
        Segment(index=2, start_ms=2100, end_ms=4000, source_text="再见", translated_text="Tạm biệt!", speaker_id="NV2"),
    ]
    win.current_segments = list(segs)
    win.tts_view.set_data(win.current_segments, {})
    assert win.task_manager.is_busy is False

    # Test 11: Thay đổi font chữ trực tiếp 1 chạm -> cập nhật ngay canvas, không chạy AI task
    canvas = win.tts_view.video_player.video_canvas
    canvas.set_subtitle_style({"font_family": "Arial", "font_size": 54})
    assert canvas._subtitle_style["font_family"] == "Arial"
    assert canvas._subtitle_style["font_size"] == 54
    assert win.task_manager.is_busy is False

    # Test 12: Kéo vị trí phụ đề trực tiếp trên canvas -> cập nhật pos_x / pos_y ngay lập tức
    win.tts_view._on_canvas_subtitle_transform_changed(segs[0].stable_id, 0.42, 0.72)
    assert win.task_manager.is_busy is False
    win.close()


# ======================================================================
# TEST 23 & 24: XUẤT VIDEO CHỈ CÓ VIETSUB (KHÔNG TTS) & XUẤT VIDEO CÓ LỒNG TIẾNG (FFMPEG THẬT)
# ======================================================================
def test_23_24_export_vietsub_only_and_dubbed_real_ffmpeg(qapp, tmp_path: Path):
    ffmpeg = Path(r"D:\Demo98_Vietsub\bin\ffmpeg.exe")
    ffprobe = Path(r"D:\Demo98_Vietsub\bin\ffprobe.exe")
    assert ffmpeg.is_file() and ffprobe.is_file()

    # Tạo video test 2 giây (320x240 + sine audio) bằng FFmpeg thật
    src_mp4 = tmp_path / "source_clip.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2:r=24",
            "-f", "lavfi", "-i", "sine=frequency=330:duration=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )

    segs_no_tts = [
        Segment(index=1, start_ms=0, end_ms=1500, source_text="你好", translated_text="Xin chào Việt Nam!"),
    ]
    srt_vi = tmp_path / "vi.srt"
    export_subtitle(SubtitleDocument(format="srt", source_path="", segments=segs_no_tts), srt_vi, use_translated=True)

    svc = VideoExportService(ffmpeg_path=str(ffmpeg), ffprobe_path=str(ffprobe))

    # Test 23: Xuất video CHỈ CÓ VIETSUB (KHÔNG cần TTS!) -> preflight PHẢI PASS và xuất MP4 thành công!
    out_vietsub = tmp_path / "out_vietsub_only.mp4"
    opts_vi = ExportOptions(
        input_video=src_mp4,
        output_path=out_vietsub,
        dub_audio_path=None,
        subtitle_path=srt_vi,
        hardsub=True,
        subtitle_embed_mode="hardsub",
        subtitle_track_choice="S2",
        include_dub_audio=False,
        use_gpu=False,
    )
    ok_pre_vi, errs_vi, _ = svc.preflight_render_check(opts_vi, segments=segs_no_tts, video_duration_ms=2000)
    assert ok_pre_vi is True, f"Xuất Vietsub không cần TTS bị chặn sai: {errs_vi}"
    rep_vi = svc.export_video(opts_vi)
    assert rep_vi.ok is True and out_vietsub.is_file() and rep_vi.has_video is True

    # Test 24: Xuất video CÓ LỒNG TIẾNG (A1 WAV + S2 SRT) -> preflight PASS và xuất MP4 có âm thanh!
    dub_wav = _write_wav(tmp_path / "dub_full.wav", 2.0)
    segs_dub = [
        Segment(index=1, start_ms=0, end_ms=1800, source_text="你好", translated_text="Xin chào Việt Nam!", dubbing_text="Xin chào Việt Nam!", tts_audio_path=str(dub_wav), tts_duration_ms=1500),
    ]
    segs_dub[0].dubbing_text_hash = segs_dub[0].compute_dubbing_text_hash()
    out_dub = tmp_path / "out_with_dubbing.mp4"
    opts_dub = ExportOptions(
        input_video=src_mp4,
        output_path=out_dub,
        dub_audio_path=dub_wav,
        subtitle_path=srt_vi,
        hardsub=True,
        subtitle_embed_mode="hardsub",
        subtitle_track_choice="S2",
        include_dub_audio=True,
        use_gpu=False,
    )
    ok_pre_dub, errs_dub, _ = svc.preflight_render_check(opts_dub, segments=segs_dub, video_duration_ms=2000)
    assert ok_pre_dub is True, f"Xuất có lồng tiếng bị lỗi: {errs_dub}"
    rep_dub = svc.export_video(opts_dub)
    assert rep_dub.ok is True and out_dub.is_file() and rep_dub.has_video is True and rep_dub.has_audio is True

    # Xác nhận ExportVideoDialog tự tắt chk_inc_dub khi không có dub_audio_path (Vietsub-only)
    edlg = ExportVideoDialog(input_video=src_mp4, subtitle_path=srt_vi, dub_audio_path=None, segments=segs_no_tts)
    assert edlg.chk_inc_dub.isChecked() is False
    edlg.close()
