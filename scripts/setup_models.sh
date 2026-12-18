#!/usr/bin/env bash
# ScanLingo offline neural translation fallback installer (Linux/macOS)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="${SCRIPT_DIR}/../backend/.venv/bin/python"

if [[ ! -x "${VENV_PY}" ]]; then
  echo "Backend virtual environment not found at ${VENV_PY}." >&2
  exit 1
fi

echo "Installing offline translation packages (transformers, sentencepiece, torch)..."
"${VENV_PY}" -m pip install --upgrade transformers sentencepiece torch

echo "Pre-downloading Helsinki-NLP/opus-mt-de-en model for offline translation..."
"${VENV_PY}" -c "from transformers import pipeline; pipeline('translation_de_to_en', model='Helsinki-NLP/opus-mt-de-en'); print('Model downloaded cleanly.')"
