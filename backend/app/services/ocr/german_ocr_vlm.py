"""German-OCR Vision Language Model engine via local Ollama (Keyvanhardani/german-ocr)."""

from __future__ import annotations

import base64

import httpx

from app.services.ocr.base import OCRResult
from app.services.preprocessor import preprocess_image_bytes


class GermanOCRVLMEngine:
    """Uses local Ollama VLM (e.g., Keyvan/german-ocr-3.1) for German letter OCR."""

    name = "german_ocr_vlm"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        keep_alive: str = "60s",
        timeout_seconds: float = 120.0,
        max_edge_px: int = 2048,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._keep_alive = keep_alive
        self._timeout = timeout_seconds
        self._max_edge_px = max_edge_px

    async def extract_text(self, file_bytes: bytes, mime_type: str) -> OCRResult:
        """Preprocess image (capped <=1280px for 16 GB VLM latency) and transcribe via Ollama."""
        vlm_edge = min(self._max_edge_px, 1280)
        prep = preprocess_image_bytes(file_bytes, max_edge_px=vlm_edge)
        b64 = base64.b64encode(prep.png_bytes).decode("ascii")
        payload = {
            "model": self._model,
            "stream": False,
            "keep_alive": self._keep_alive,
            "options": {
                "temperature": 0,
                "num_predict": 700,
                "repeat_penalty": 1.1,
            },
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "Transkribiere den gesamten deutschen Text in diesem Brief wortgetreu "
                        "mit Umlauten (ä, ö, ü, ß), Datum, Beträgen und Aktenzeichen. "
                        "Gib nur den erkannten Text zurück, ohne Kommentare."
                    ),
                    "images": [b64],
                }
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(f"{self._base_url}/api/chat", json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.TimeoutException as exc:
            raise RuntimeError(
                f"Local Ollama VLM OCR timed out after {int(self._timeout)}s. "
                "Use OCR_ENGINE=auto (RapidOCR) for faster local CPU scans or switch to API mode."
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Ollama VLM OCR request failed: {exc}") from exc

        text = str(data.get("message", {}).get("content", "")).strip()
        confidence = 0.92 if text else 0.0
        warnings = [] if text else ["German-OCR VLM returned empty transcription."]
        return OCRResult(
            text=text,
            confidence=confidence,
            engine_used=f"{self.name}:{self._model}",
            warnings=warnings,
        )
