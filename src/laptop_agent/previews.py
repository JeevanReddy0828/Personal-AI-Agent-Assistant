"""A quick look inside a generated Word or PowerPoint file, with the standard library only.

Both are zip archives of XML: a Word document's text is the `w:t` runs of each `w:p` paragraph
in `word/document.xml`, and a slide's is the `a:t` runs of each `a:p` in `ppt/slides/slideN.xml`.
That is enough to show what a file says before it is downloaded; layout, pictures and styles
are left to the program that opens it. A part larger than MAX_PART is not read, so a crafted
archive cannot make the server inflate gigabytes, and the preview stops at MAX_BLOCKS.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from laptop_agent.failures import record_failure

MAX_PART = 8 * 1024 * 1024
MAX_BLOCKS = 400
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _paragraphs(xml: bytes, prefix: str) -> list[str]:
    root = ElementTree.fromstring(xml)
    lines = ("".join(run.text or "" for run in para.iter(f"{prefix}t")).strip() for para in root.iter(f"{prefix}p"))
    return [line for line in lines if line]


def _part(archive: zipfile.ZipFile, name: str) -> bytes:
    if archive.getinfo(name).file_size > MAX_PART:
        raise ValueError(f"{name} is larger than a preview reads")
    return archive.read(name)


def _slide_number(name: str) -> int:
    found = re.search(r"slide(\d+)\.xml$", name)
    return int(found[1]) if found else 0


def document_preview(path: Path) -> dict[str, object]:
    """{"kind": "paragraphs", "paragraphs": [...]} for Word, {"kind": "slides", "slides":
    [[line, ...], ...]} for PowerPoint, or {"kind": "none", "reason": ...} when it cannot be read."""
    suffix = path.suffix.lower()
    try:
        with zipfile.ZipFile(path) as archive:
            if suffix == ".docx":
                paragraphs = _paragraphs(_part(archive, "word/document.xml"), _W)
                return {
                    "kind": "paragraphs",
                    "paragraphs": paragraphs[:MAX_BLOCKS],
                    "more": len(paragraphs) > MAX_BLOCKS,
                }
            if suffix == ".pptx":
                names = sorted(
                    (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=_slide_number
                )
                slides = [_paragraphs(_part(archive, name), _A) for name in names[:MAX_BLOCKS]]
                return {"kind": "slides", "slides": slides, "more": len(names) > MAX_BLOCKS}
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        record_failure("preview/document", exc, name=path.name)
        return {"kind": "none", "reason": "This file could not be read for a preview; download it to open it."}
    return {"kind": "none", "reason": "There is no preview for this kind of file."}
