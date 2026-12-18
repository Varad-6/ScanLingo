"""Tesseract CLI German OCR engine (16 GB RAM lightweight CPU fallback)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.services.ocr.base import OCRResult
from app.services.preprocessor import preprocess_image_bytes


class TesseractOCREngine:
    """Runs Tesseract OCR CLI with German (`deu`) language pack."""

    name = "tesseract"

    def __init__(self, lang: str = "deu", max_edge_px: int = 2048) -> None:
        self._lang = lang
        self._max_edge_px = max_edge_px

    @staticmethod
    def is_available() -> bool:
        """Return True when `tesseract` executable exists on PATH."""
        return shutil.which("tesseract") is not None

    async def extract_text(self, file_bytes: bytes, mime_type: str) -> OCRResult:
        """Preprocess image and extract German text via Tesseract CLI."""
        if not self.is_available():
            raise RuntimeError("Tesseract executable is not installed on PATH.")

        prep = preprocess_image_bytes(file_bytes, max_edge_px=self._max_edge_px)
        return await asyncio.to_thread(self._run_tesseract, prep.png_bytes)

    def _run_tesseract(self, png_bytes: bytes) -> OCRResult:
        with tempfile.TemporaryDirectory() as tmp_dir:
            img_path = Path(tmp_dir) / "page.png"
            img_path.write_bytes(png_bytes)
            cmd = [
                "tesseract",
                str(img_path),
                "stdout",
                "-l",
                self._lang,
                "--psm",
                "6",
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Tesseract failed: {proc.stderr.strip()}")
            text = proc.stdout.strip()
            confidence = 0.85 if text else 0.0
            warnings = [] if text else ["Tesseract produced empty output; image may be blurry."]
            return OCRResult(
                text=text, confidence=confidence, engine_used=self.name, warnings=warnings
            )
