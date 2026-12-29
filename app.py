import sys
import time
from pathlib import Path
import tkinter as tk
import version_info
version_info.setup_frozen_environment()
import ai_runtime_core as _AIR
_AIR.configure_cpu_thread_budgets(reserve_for_ui=2)
import crash_logger
import digital_startup


def _install_crash_guards(root):
    crash_logger.init_crash_logging(root)


def main():
    # Set stable Windows AppUserModelID BEFORE creating the first Tk window (§03)
    version_info.set_windows_app_user_model_id()
    root = tk.Tk()
    root.title('TunVN')
    # Apply multi-size TunVN.ico + TunVN.png immediately before Splash Screen (§05)
    version_info.apply_win32_window_icon(root, set_default=True)
    _install_crash_guards(root)
    # Keep root hidden via alpha=0.0 so Win32 HWND stays mapped (prevents frameless deadlock & white flash!)
    try:
        root.configure(bg='#000000')
        root.attributes('-alpha', 0.0)
    except Exception:
        pass

    no_splash = ('--no-splash' in sys.argv)
    startup_cfg = digital_startup.load_startup_settings()
    splash = digital_startup.TunVNDigitalSplash(root, settings=startup_cfg, no_splash=no_splash)

    def _on_step(step_num: int, frac: float = 0.0):
        try:
            splash.set_step(step_num, frac)
        except Exception:
            pass

    def _boot_editor():
        cur_step = [1]
        try:
            # Step 01 / 06: Load core editor module
            cur_step[0] = 1
            splash.set_step(1, 0.25)
            from studio import Studio
            splash.set_step(1, 0.95)

            def _tracked_step(s_num, frac=0.0):
                cur_step[0] = s_num
                _on_step(s_num, frac)

            # Steps 02..06 executed inside Studio.__init__ on real milestones
            root.editor = Studio(root, on_step=_tracked_step)
            splash.set_complete()
        except Exception as exc:
            log_p = crash_logger.get_logs_dir() / 'crash.log'
            crash_logger.log_exception('STARTUP_ERROR', type(exc), exc, exc.__traceback__)
            if '--smoke-check' in sys.argv:
                splash.close_safe(fade_out=False)
                root.destroy()
                return
            splash.show_error(
                step_num=cur_step[0],
                exc_msg=f'{type(exc).__name__}: {exc}',
                log_path=str(log_p),
                can_continue=False,
                on_retry=lambda: (splash._error_frame.destroy() if splash._error_frame else None, _boot_editor()),
                on_exit=lambda: (splash.close_safe(fade_out=False), root.destroy()),
            )
            return

        # Step 10: Reveal Editor FIRST, re-apply Win32 Taskbar icon, then fade-out Splash (zero white/black gap!)
        try:
            root.attributes('-alpha', 1.0)
            root.deiconify()
            version_info.apply_win32_window_icon(root, set_default=True)
            root.lift()
            root.focus_force()
        except Exception:
            pass
        splash.close_safe(fade_out=('--smoke-check' not in sys.argv))
        # Re-affirm Win32 WM_SETICON after Splash closes so Taskbar never loses TunVN logo (§06)
        root.after(120, lambda: version_info.apply_win32_window_icon(root, set_default=True))

        if '--smoke-check' in sys.argv:
            meta = version_info.load_version_meta()
            out_f = None
            for idx, a in enumerate(sys.argv):
                if a == '--smoke-out' and idx + 1 < len(sys.argv):
                    out_f = Path(sys.argv[idx + 1])

            def _finish_smoke():
                try:
                    fw_ok = 'ok'
                    try:
                        import faster_whisper, ctranslate2  # noqa: F401
                    except Exception as fw_exc:
                        fw_ok = f'err:{fw_exc}'
                    vn_ok = 'ok'
                    try:
                        import vieneu, vn_tts_normalizer  # noqa: F401
                    except Exception as vn_exc:
                        vn_ok = f'err:{vn_exc}'
                    mods_ok = 'ok'
                    try:
                        for _mn in (
                            'export_dialog', 'stt_studio', 'voice_studio', 'subtitle_style_panel',
                            'subtitle_renderer', 'blur_panel', 'color_panel', 'gemini_settings_dialog',
                            'chatgpt_account_dialog', 'translator_dialog_v2', 'ollama_manager',
                            'workspace_reset', 'ai_recovery_engine', 'ai_recovery_dialog', 'digital_startup',
                            'system_resource_manager', 'system_center_dialog',
                        ):
                            __import__(_mn)
                    except Exception as m_exc:
                        mods_ok = f'err:{m_exc}'
                    if out_f is not None:
                        out_f.write_text(
                            f"TUNVN_SMOKE_OK|version={meta.get('version')}|commit={meta.get('commit')}|stt_fw={fw_ok}|tts_vn={vn_ok}|mods={mods_ok}|exe={sys.executable}\n",
                            encoding='utf-8',
                        )
                finally:
                    try:
                        root.editor.close()
                    except Exception:
                        root.destroy()

            root.after(450, _finish_smoke)

    _boot_editor()
    root.mainloop()


if __name__ == '__main__':
    main()
