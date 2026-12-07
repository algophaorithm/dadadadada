# -*- coding: utf-8 -*-
"""Extract text from uploaded study materials."""
from __future__ import annotations

import base64
import io
import os
import re
import threading
import zipfile
import xml.etree.ElementTree as ET


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
ALLOWED_EXTENSIONS = {".pdf", ".pptx", ".docx", ".txt", ".md", *IMAGE_EXTENSIONS}
MIME_BY_EXTENSION = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
MAX_EXTRACTED_CHARS = 200_000
OCR_MIN_PAGE_CHARS = 24
OCR_RENDER_SCALE = 2.0
MAX_OCR_PAGES = max(1, int(os.environ.get("JIJI_OCR_MAX_PAGES", "30")))
OCR_LOCK = threading.RLock()
_OCR_ENGINE = None


def extension_for(filename: str) -> str:
    return os.path.splitext(os.path.basename(str(filename or "")))[1].lower()


def mime_for(filename: str) -> str:
    return MIME_BY_EXTENSION.get(extension_for(filename), "application/octet-stream")


def validate_filename(filename: str) -> str:
    extension = extension_for(filename)
    if extension == ".ppt":
        raise ValueError("旧版 .ppt 暂不支持，请先另存为 .pptx")
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("仅支持 PDF、PPTX、DOCX、TXT、Markdown 或 PNG/JPG/WEBP/BMP 图片资料")
    return extension


def _normalize_text(value: str) -> str:
    text = str(value or "").replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub(r"\n{4,}", "\n\n\n", text).strip()


def _limit_text(value: str) -> str:
    text = _normalize_text(value)
    if len(text) <= MAX_EXTRACTED_CHARS:
        return text
    return (
        text[:MAX_EXTRACTED_CHARS].rstrip()
        + "\n\n[资料过长，已截取前 "
        + f"{MAX_EXTRACTED_CHARS} 个字符]"
    )


def _visible_char_count(value: str) -> int:
    return len(re.sub(r"\s+", "", str(value or "")))


def _rapid_ocr():
    global _OCR_ENGINE
    with OCR_LOCK:
        if _OCR_ENGINE is None:
            try:
                from rapidocr import RapidOCR
            except ImportError as exc:
                raise RuntimeError("服务器缺少本地 OCR 组件") from exc
            _OCR_ENGINE = RapidOCR()
        return _OCR_ENGINE


def _ocr_image_local(image) -> str:
    with OCR_LOCK:
        result = _rapid_ocr()(image)
    texts = getattr(result, "txts", None) or ()
    scores = getattr(result, "scores", None) or ()
    lines = []
    for index, text in enumerate(texts):
        value = str(text or "").strip()
        try:
            score = float(scores[index])
        except (IndexError, TypeError, ValueError):
            score = 1.0
        if value and score >= 0.35:
            lines.append(value)
    return "\n".join(lines).strip()


def _ocr_image_model(image, config: dict, page_number: int) -> str:
    base_url = str(config.get("base_url") or "").strip()
    model = str(config.get("model") or "").strip()
    if not base_url or not model:
        return ""

    import requests

    from pipeline import chat_completion_url

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    image_data = base64.b64encode(buffer.getvalue()).decode("ascii")
    headers = {"Content-Type": "application/json"}
    api_key = str(config.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    response = requests.post(
        chat_completion_url(base_url),
        headers=headers,
        json={
            "model": model,
            "temperature": 0,
            "max_tokens": 4096,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"请对这张课程资料扫描页（第 {page_number} 页）做 OCR。"
                                "完整提取可见文字，保留标题、列表、表格和公式的阅读顺序。"
                                "只返回识别出的原文，不要解释、总结或添加 Markdown 代码块。"
                                "如果页面没有可识别文字，只返回空字符串。"
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64," + image_data
                            },
                        },
                    ],
                }
            ],
        },
        timeout=180,
    )
    response.raise_for_status()
    data = response.json()
    text = str(data["choices"][0]["message"]["content"] or "").strip()
    text = re.sub(r"^```(?:text|markdown)?\s*", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s*```$", "", text).strip()


def _ocr_pdf_pages(
    path: str,
    page_numbers: list[int],
    ocr_config: dict | None = None,
) -> tuple[dict[int, str], str]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise RuntimeError("服务器缺少 PDF 页面渲染组件") from exc

    document = pdfium.PdfDocument(path)
    results: dict[int, str] = {}
    first_error = ""
    selected = page_numbers[:MAX_OCR_PAGES]
    try:
        for page_number in selected:
            page = None
            bitmap = None
            try:
                page = document[page_number - 1]
                bitmap = page.render(scale=OCR_RENDER_SCALE)
                image = bitmap.to_pil().convert("RGB")
            except Exception as exc:
                if not first_error:
                    first_error = f"第 {page_number} 页渲染失败：{exc}"
                continue
            finally:
                if bitmap is not None:
                    bitmap.close()
                if page is not None:
                    page.close()

            text = ""
            local_error = None
            try:
                text = _ocr_image_local(image)
            except Exception as exc:
                local_error = exc

            if _visible_char_count(text) < 5 and ocr_config:
                try:
                    text = _ocr_image_model(image, ocr_config, page_number)
                except Exception as exc:
                    if not first_error:
                        first_error = f"第 {page_number} 页视觉 OCR 失败：{exc}"

            if text:
                results[page_number] = text
            elif local_error and not first_error:
                first_error = f"第 {page_number} 页本地 OCR 失败：{local_error}"
    finally:
        document.close()
    return results, first_error


def _extract_pdf(path: str, ocr_config: dict | None = None) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("服务器缺少 PDF 解析组件") from exc

    reader = PdfReader(path)
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ValueError("PDF 已加密，无法读取文字") from exc

    page_texts: list[str] = []
    ocr_candidates: list[int] = []
    for page_number, page in enumerate(reader.pages[:300], start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = _normalize_text(text)
        page_texts.append(text)
        if _visible_char_count(text) < OCR_MIN_PAGE_CHARS:
            ocr_candidates.append(page_number)

    ocr_results: dict[int, str] = {}
    ocr_error = ""
    if ocr_candidates:
        try:
            ocr_results, ocr_error = _ocr_pdf_pages(
                path,
                ocr_candidates,
                ocr_config=ocr_config,
            )
        except Exception as exc:
            ocr_error = str(exc)

    page_chunks = []
    for page_number, original_text in enumerate(page_texts, start=1):
        ocr_text = _normalize_text(ocr_results.get(page_number, ""))
        text = (
            ocr_text
            if _visible_char_count(ocr_text) > _visible_char_count(original_text)
            else original_text
        )
        if text:
            page_chunks.append(f"[第 {page_number} 页]\n{text}")
    if not page_chunks and ocr_candidates:
        detail = f"：{ocr_error}" if ocr_error else ""
        raise ValueError(f"PDF 扫描页没有识别到可用文字{detail}")
    chunks = list(page_chunks)
    if len(ocr_candidates) > MAX_OCR_PAGES:
        chunks.append(
            f"[提示：扫描页超过 OCR 上限，仅识别前 {MAX_OCR_PAGES} 页]"
        )
    return "\n\n".join(chunks)


def _extract_pptx(path: str) -> str:
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("PPTX 资料格式损坏，无法读取文字") from exc
    with archive:
        slide_names = sorted(
            (
                name
                for name in archive.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            ),
            key=lambda name: int(re.search(r"(\d+)\.xml$", name).group(1)),
        )
        chunks = []
        for slide_number, name in enumerate(slide_names, start=1):
            try:
                root = ET.fromstring(archive.read(name))
            except ET.ParseError:
                continue
            values = [
                _normalize_text(element.text)
                for element in root.iter()
                if element.tag.endswith("}t") and element.text
            ]
            values = [value for value in values if value]
            if values:
                chunks.append(f"[第 {slide_number} 页]\n" + "\n".join(values))
    return "\n\n".join(chunks)


def _extract_docx(path: str) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
    except (KeyError, OSError, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError("DOCX 资料格式损坏，无法读取文字") from exc

    chunks = []
    for paragraph in root.iter():
        if not paragraph.tag.endswith("}p"):
            continue
        values = [
            _normalize_text(element.text)
            for element in paragraph.iter()
            if element.tag.endswith("}t") and element.text
        ]
        text = "".join(value for value in values if value)
        if text:
            chunks.append(text)
    return "\n\n".join(chunks)


def _extract_plain_text(path: str) -> str:
    with open(path, "rb") as handle:
        payload = handle.read()
    for encoding in ("utf-8-sig", "gb18030", "utf-16", "latin-1"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文本资料编码")


def _extract_image(path: str, ocr_config: dict | None = None) -> str:
    """从图片资料中提取文字，优先使用本地 OCR，必要时回退到视觉模型 OCR。"""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("服务器缺少图片处理组件") from exc

    try:
        with Image.open(path) as raw_image:
            image = raw_image.convert("RGB")
    except Exception as exc:
        raise ValueError(f"图片文件无法读取或已损坏：{exc}") from exc

    text = ""
    local_error = None
    try:
        text = _ocr_image_local(image)
    except Exception as exc:
        local_error = exc

    model_error = None
    if _visible_char_count(text) < 5 and ocr_config:
        try:
            model_text = _ocr_image_model(image, ocr_config, 1)
            if _visible_char_count(model_text) > _visible_char_count(text):
                text = model_text
        except Exception as exc:
            model_error = exc

    text = _normalize_text(text)
    if not text:
        detail = ""
        if model_error:
            detail = f"：{model_error}"
        elif local_error:
            detail = f"：{local_error}"
        raise ValueError(f"图片中没有识别到可用文字{detail}")
    return text


def extract_text(
    path: str,
    filename: str,
    *,
    ocr_config: dict | None = None,
) -> str:
    extension = validate_filename(filename)
    if extension == ".pdf":
        text = _extract_pdf(path, ocr_config=ocr_config)
    elif extension == ".pptx":
        text = _extract_pptx(path)
    elif extension == ".docx":
        text = _extract_docx(path)
    elif extension in IMAGE_EXTENSIONS:
        text = _extract_image(path, ocr_config=ocr_config)
    else:
        text = _extract_plain_text(path)

    text = _limit_text(text)
    min_chars = 2 if extension in IMAGE_EXTENSIONS else 20
    if len(re.sub(r"\s+", "", text)) < min_chars:
        if extension == ".pdf":
            raise ValueError("PDF 中没有提取到可用文字，可能是扫描件")
        if extension in IMAGE_EXTENSIONS:
            raise ValueError("图片中没有识别到可用文字")
        raise ValueError("资料中没有提取到可用文字")
    return text
