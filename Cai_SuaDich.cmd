@echo off
setlocal
set "OLLAMA_HOST=127.0.0.1:11434"
where ollama >nul 2>&1 || goto fail
ollama list || goto fail
ollama pull translategemma:4b || goto fail
ollama show translategemma:4b || goto fail
echo OK. Trong tab Dich, chon Model sua - TranslateGemma 4B + Qwen3.
echo Can co Qwen3. Neu chua co, chay Cai_Qwen3.cmd.
pause
exit /b 0
:fail
echo Kiem tra Ollama, mang va cho trong o dia.
pause
exit /b 1
