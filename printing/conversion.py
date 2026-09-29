"""Convert Office uploads into PDFs for the protected print workflow."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pymupdf
from django.conf import settings
from django.core.files.base import ContentFile


OFFICE_EXTENSIONS = {".doc", ".docx", ".ppt", ".pptx"}
MAX_CONVERTED_BYTES = 100 * 1024 * 1024


class ConversionError(Exception):
    pass


def convert_office_file(source, filename, *, timeout=None):
    """Return a printable PDF, without depending on a storage backend's path()."""
    extension = Path(filename).suffix.lower()
    if extension not in OFFICE_EXTENSIONS:
        raise ValueError("Unsupported Office format")
    binary = os.getenv("SOFFICE_BINARY") or shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        raise ConversionError("Office conversion is temporarily unavailable.")
    with tempfile.TemporaryDirectory(prefix="printeze-convert-") as directory:
        root = Path(directory)
        input_path = root / f"source{extension}"
        with input_path.open("wb") as target:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                target.write(chunk)
        try:
            command = [
                binary,
                f"-env:UserInstallation={root.joinpath('profile').as_uri()}",
                "--headless", "--convert-to", "pdf", "--outdir", str(root),
                str(input_path),
            ]
            result = subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=(
                    settings.OFFICE_CONVERSION_TIMEOUT_SECONDS
                    if timeout is None else timeout
                ),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConversionError("Office conversion failed. Try a PDF instead.") from exc
        output_path = root / "source.pdf"
        if result.returncode or not output_path.is_file() or output_path.stat().st_size > MAX_CONVERTED_BYTES:
            raise ConversionError("Office conversion failed. Try a PDF instead.")
        content = output_path.read_bytes()
        try:
            with pymupdf.open(stream=content, filetype="pdf") as document:
                if not 0 < len(document) <= 10000:
                    raise ConversionError("Office conversion produced no printable pages.")
        except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
            raise ConversionError("Office conversion failed. Try a PDF instead.") from exc
        return ContentFile(content, name="document.pdf")
