"""Standalone PaddleOCR worker script executed in isolated Python 3.12 subprocess."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _run_paddle(
    image_path: str, lang: str, use_orientation: bool, use_unwarping: bool
) -> dict[str, object]:
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    # Guard against Windows CPU oneDNN/PIR runtime conversion bug in paddlepaddle 3.x
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    os.environ.setdefault("FLAGS_enable_mkldnn", "0")
    os.environ.setdefault("FLAGS_enable_pir_api", "0")
    import paddleocr
    from paddleocr import PaddleOCR

    ver = getattr(paddleocr, "__version__", "3.0.0")
    # PaddleOCR 3.x uses PP-OCRv5 with `de` or `german` (normalize safely across 2.x/3.x)
    resolved_lang = "german" if (ver.startswith("2.") and lang == "de") else lang

    try:
        v5_kwargs: dict[str, object] = {
            "lang": resolved_lang,
            "use_textline_orientation": False,
            "use_doc_orientation_classify": use_orientation,
            "use_doc_unwarping": use_unwarping,
            "enable_mkldnn": False,
            "cpu_threads": 4,
        }
        if resolved_lang in {"de", "german", "latin", "en"}:
            v5_kwargs["text_detection_model_name"] = "PP-OCRv5_mobile_det"
            v5_kwargs["text_recognition_model_name"] = "latin_PP-OCRv5_mobile_rec"
        ocr = PaddleOCR(**v5_kwargs)
    except (TypeError, ValueError):
        try:
            ocr = PaddleOCR(
                lang=resolved_lang,
                use_textline_orientation=False,
                use_doc_orientation_classify=use_orientation,
                use_doc_unwarping=use_unwarping,
            )
        except TypeError:
            ocr = PaddleOCR(
                use_angle_cls=use_orientation,
                lang=resolved_lang,
                show_log=False,
                use_gpu=False,
                enable_mkldnn=False,
            )

    lines_out: list[dict[str, object]] = []
    if hasattr(ocr, "predict"):
        preds = ocr.predict(image_path)
        for res in preds:
            rec_texts = (
                res.get("rec_texts") if isinstance(res, dict) else getattr(res, "rec_texts", [])
            )
            rec_scores = (
                res.get("rec_scores") if isinstance(res, dict) else getattr(res, "rec_scores", [])
            )
            dt_polys = (
                res.get("dt_polys") if isinstance(res, dict) else getattr(res, "dt_polys", [])
            )
            for idx, txt in enumerate(rec_texts or []):
                poly_raw = dt_polys[idx] if dt_polys is not None and idx < len(dt_polys) else []
                poly = [[float(p[0]), float(p[1])] for p in poly_raw] if len(poly_raw) else []
                conf = (
                    float(rec_scores[idx])
                    if rec_scores is not None and idx < len(rec_scores)
                    else 0.9
                )
                lines_out.append({"text": str(txt), "polygon": poly, "confidence": round(conf, 4)})
    else:
        raw_res = ocr.ocr(image_path, cls=use_orientation)
        for block in raw_res or []:
            for entry in block or []:
                if len(entry) >= 2:
                    poly = [[float(p[0]), float(p[1])] for p in entry[0]]
                    txt, conf = entry[1][0], float(entry[1][1])
                    lines_out.append(
                        {"text": str(txt), "polygon": poly, "confidence": round(conf, 4)}
                    )

    return {"version": ver, "lang": resolved_lang, "lines": lines_out}


if __name__ == "__main__":
    img_arg = sys.argv[1]
    lang_arg = sys.argv[2] if len(sys.argv) > 2 else "de"
    orient_arg = (sys.argv[3] if len(sys.argv) > 3 else "1") == "1"
    unwarp_arg = (sys.argv[4] if len(sys.argv) > 4 else "0") == "1"
    payload = _run_paddle(str(Path(img_arg).resolve()), lang_arg, orient_arg, unwarp_arg)
    print(json.dumps(payload, ensure_ascii=False))
