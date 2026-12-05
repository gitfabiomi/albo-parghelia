from pathlib import Path
from typing import Tuple
from pypdf import PdfReader


def inspect_pdf(pdf_path: Path) -> Tuple[bool, bool]:
    if pdf_path.suffix.lower() != ".pdf" or not pdf_path.exists():
        return False, False
    try:
        reader = PdfReader(str(pdf_path))
        if len(reader.pages) == 0:
            return False, False
        extracted = ""
        for page in reader.pages[:3]:
            extracted += page.extract_text() or ""
        has_text = len(extracted.strip()) >= 25
        return True, has_text
    except Exception:
        return False, False
