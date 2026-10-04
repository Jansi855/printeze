"""Disk upload files carry a lease so crash cleanup cannot remove live uploads."""
import fcntl
from pathlib import Path
from django.conf import settings
from django.core.files.uploadhandler import StopUpload, TemporaryFileUploadHandler
from .processing import ProcessingBusy, check_resources


class LeasedTemporaryFileUploadHandler(TemporaryFileUploadHandler):
    def new_file(self, *args, **kwargs):
        self._admit(0)
        super().new_file(*args, **kwargs)
        fcntl.flock(self.file.file.fileno(), fcntl.LOCK_EX)

    def _admit(self, size):
        try:
            check_resources(size)
        except ProcessingBusy as exc:
            self.request._upload_processing_error = exc
            raise StopUpload(connection_reset=False) from exc

    def receive_data_chunk(self, raw_data, start):
        self._admit(len(raw_data))
        if start + len(raw_data) > settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024:
            filename = Path(self.file_name).name
            self.request._upload_validation_error = f"{filename}: File must be {settings.MAX_UPLOAD_SIZE_MB} MB or smaller."
            raise StopUpload(connection_reset=False)
        return super().receive_data_chunk(raw_data, start)
