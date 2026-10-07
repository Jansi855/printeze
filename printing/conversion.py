"""Convert Office uploads into PDFs for the protected print workflow."""

import os
import signal
import sys
import shutil
import subprocess
import tempfile
from core.observability import observed
from analytics.measurements import measure_conversion
from pathlib import Path

import pymupdf
from django.conf import settings
from django.core.files import File

from .processing import document_workspace, processing_root, processing_slot


OFFICE_EXTENSIONS = {".doc", ".docx", ".ppt", ".pptx"}
MAX_CONVERTED_BYTES = 100 * 1024 * 1024


class ConversionError(Exception):
    pass


def _run_office(command, *, timeout, lease_fds=()):
    """Kill the entire LibreOffice process group on timeout or interruption."""
    supervisor = Path(__file__).with_name("office_runner.py")
    with subprocess.Popen(
        [sys.executable, str(supervisor), str(timeout), *command],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, pass_fds=tuple(lease_fds),
    ) as process:
        try:
            process.communicate(timeout=timeout + 2)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        if process.returncode == -signal.SIGKILL:
            raise subprocess.TimeoutExpired(command, timeout)
        return subprocess.CompletedProcess(command, process.returncode)


@observed("conversion")
@measure_conversion
def convert_office_file(source, filename, *, timeout=None):
    """Return a printable PDF, without depending on a storage backend's path()."""
    extension = Path(filename).suffix.lower()
    if extension not in OFFICE_EXTENSIONS:
        raise ValueError("Unsupported Office format")
    binary = os.getenv("SOFFICE_BINARY") or shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        raise ConversionError("Office conversion is temporarily unavailable.")
    workspace_leases = []
    with processing_slot() as document_lease, processing_slot("conversion", slots=settings.MAX_OFFICE_CONVERSION_CONCURRENCY) as conversion_lease, document_workspace(
        (getattr(source, "size", 0) or 0) + MAX_CONVERTED_BYTES, inherited_leases=workspace_leases,
    ) as root:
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
            result = _run_office(
                command,
                lease_fds=(document_lease, conversion_lease, *workspace_leases),
                timeout=(
                    settings.OFFICE_CONVERSION_TIMEOUT_SECONDS
                    if timeout is None else timeout
                ),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConversionError("Office conversion failed. Try a PDF instead.") from exc
        output_path = root / "source.pdf"
        if result.returncode or not output_path.is_file() or output_path.stat().st_size > MAX_CONVERTED_BYTES:
            raise ConversionError("Office conversion failed. Try a PDF instead.")
        try:
            with pymupdf.open(filename=str(output_path)) as document:
                if not 0 < len(document) <= 10000:
                    raise ConversionError("Office conversion produced no printable pages.")
        except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
            raise ConversionError("Office conversion failed. Try a PDF instead.") from exc
        # Anonymous disk-backed output stays open only until the caller stores
        # it. Its descriptor is also reclaimed automatically if a worker dies.
        output = tempfile.TemporaryFile(dir=processing_root())
        try:
            with output_path.open("rb") as converted:
                shutil.copyfileobj(converted, output, length=1024 * 1024)
            output.seek(0)
            return File(output, name="document.pdf")
        except BaseException:
            output.close()
            raise
