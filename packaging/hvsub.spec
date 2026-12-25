# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

ROOT = Path(SPECPATH).resolve().parent

extra_datas = [
    (str(ROOT / "branding.json"), "."),
    (str(ROOT / "config"), "config"),
    (str(ROOT / "assets"), "assets"),
] + collect_data_files("faster_whisper") + collect_data_files("piper_tts") + copy_metadata("keyring")

hidden_imports = [
    "keyring.backends.Windows",
    "win32ctypes.pywin32",
    "faster_whisper",
    "ctranslate2",
    "providers.translate.mock_translate",
    "providers.translate.gemini",
    "providers.translate.gemini_web_adapter",
    "providers.translate.ollama",
    "providers.translate.google_translate",
    "providers.translate.openai",
    "providers.translate.anthropic",
    "providers.translate.deepseek",
    "providers.translate.grok",
    "providers.translate.qwen",
    "providers.translate.openrouter",
    "providers.translate.groq",
    "providers.translate.deepl",
    "providers.translate.microsoft_translator",
    "providers.translate.custom_openai",
    "connectors.gemini_web",
    "connectors.gemini_web.browser_session",
    "connectors.gemini_web.gemini_web_bridge",
    "connectors.gemini_web.server",
    "providers.tts.mock_tts",
    "providers.tts.edge_tts_provider",
    "providers.tts.piper_provider",
    "providers.tts.elevenlabs_provider",
    "providers.tts.google_tts",
    "providers.tts.vbee",
    "providers.tts.fpt_ai",
    "providers.tts.zalo_ai",
    "providers.tts.minimax",
    "providers.tts.azure_speech",
    "providers.tts.local_server_base",
    "providers.tts.local_v2",
    "providers.tts.vieneu_v3",
    "providers.tts.omnivoice",
    "providers.tts.kokoro",
    "providers.tts.vits_vi",
    "providers.tts.zerotts",
    "providers.tts.foreign_tts",
]

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=extra_datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Demo98VietSub",
    icon=str(ROOT / "assets" / "branding" / "app.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Demo98VietSub",
)
