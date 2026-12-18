# ScanLingo offline neural translation fallback installer (Windows PowerShell)
# Installs transformers + sentencepiece + torch into backend/.venv and pre-downloads Helsinki-NLP/opus-mt-de-en.
$ErrorActionPreference = "Stop"

$VenvPy = Join-Path $PSScriptRoot "..\backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Error "Backend virtual environment not found at $VenvPy. Run 'python -m venv backend/.venv' first."
}

Write-Host "Installing offline translation packages (transformers, sentencepiece, torch)..."
& $VenvPy -m pip install --upgrade transformers sentencepiece torch

Write-Host "Pre-downloading Helsinki-NLP/opus-mt-de-en model for offline translation..."
& $VenvPy -c "from transformers import pipeline; pipeline('translation_de_to_en', model='Helsinki-NLP/opus-mt-de-en'); print('Model downloaded cleanly.')"
