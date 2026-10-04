import io
import os
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from . import test_storage_portability as storage_tests
from .models import PrintJob
from .preview import PreviewError, get_preview_page


class ProcessingResourceTests(SimpleTestCase):
    def test_hard_worker_death_retains_slot_until_supervised_deadline(self):
        from .processing import ProcessingBusy, processing_slot
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=0):
            ready = Path(root) / 'ready'
            child = 'import sys,time; from pathlib import Path; Path(sys.argv[1]).write_text("ready"); time.sleep(10)'
            worker = 'import sys; from printing.processing import processing_slot; from printing.conversion import _run_office\nwith processing_slot("conversion",slots=1) as fd:\n _run_office([sys.executable,"-c",sys.argv[1],sys.argv[2]],timeout=1,lease_fds=(fd,))'
            environment = dict(os.environ, DJANGO_SETTINGS_MODULE='printezy.settings', FILE_STORAGE_BACKEND='django.core.files.storage.FileSystemStorage', PRINT_PROCESSING_ROOT=root, MIN_PROCESSING_FREE_MEMORY_MB='0', MIN_PROCESSING_FREE_DISK_MB='0')
            with subprocess.Popen([sys.executable, '-c', worker, child, str(ready)], env=environment) as process:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists())
                process.kill()
                process.wait()
                with self.assertRaises(ProcessingBusy):
                    with processing_slot('conversion', slots=1):
                        self.fail('Orphan conversion lost its slot')
                time.sleep(1.3)
                with processing_slot('conversion', slots=1):
                    pass
    def test_conversion_slot_is_shared_with_another_process(self):
        from .processing import processing_slot
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=0):
            with processing_slot('conversion', slots=1):
                command = 'import fcntl,sys; f=open(sys.argv[1],"a+b"); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)'
                result = subprocess.run([sys.executable, '-c', command, str(Path(root) / 'conversion-0.lock')], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
            result = subprocess.run([sys.executable, '-c', command, str(Path(root) / 'conversion-0.lock')], capture_output=True)
            self.assertEqual(result.returncode, 0)

    def test_cleanup_removes_abandoned_work_but_preserves_live_lease(self):
        from .processing import cleanup_processing_workspaces, document_workspace
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=0, PROCESSING_WORKSPACE_TTL_SECONDS=120):
            abandoned = Path(root) / 'printing-work-abandoned'
            abandoned.mkdir()
            (abandoned / 'document').write_bytes(b'old file')
            os.utime(abandoned, (0, 0))
            with document_workspace() as live:
                os.utime(live, (0, 0))
                self.assertEqual(cleanup_processing_workspaces(), 1)
                self.assertTrue(live.exists())
            self.assertFalse(abandoned.exists())

    def test_conversion_timeout_kills_children_and_returns_promptly(self):
        from .conversion import _run_office
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / 'child-survived'
            child = 'import time,sys; from pathlib import Path; time.sleep(0.8); Path(sys.argv[1]).write_text("alive")'
            parent = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]]); time.sleep(10)'
            with self.assertRaises(subprocess.TimeoutExpired):
                _run_office([sys.executable, '-c', parent, child, str(marker)], timeout=0.25)
            time.sleep(1)
            self.assertFalse(marker.exists())

    def test_shared_conversion_slot_rejects_overlap_and_releases_after_failure(self):
        from .processing import ProcessingBusy, processing_slot
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=0):
            with self.assertRaises(RuntimeError):
                with processing_slot('conversion', slots=1):
                    with self.assertRaises(ProcessingBusy):
                        with processing_slot('conversion', slots=1):
                            self.fail('Concurrent conversion admitted')
                    raise RuntimeError('failed conversion')
            with processing_slot('conversion', slots=1):
                pass

    def test_source_is_copied_in_bounded_chunks_and_removed_after_failure(self):
        from .processing import local_document
        class ChunkedSource(io.BytesIO):
            def read(self, size=-1):
                if size < 0 or size > 1024 * 1024:
                    raise AssertionError('Unbounded read')
                return super().read(size)
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=0):
            source = ChunkedSource(b'document')
            source.seek(2)
            with self.assertRaises(RuntimeError):
                with local_document(source) as path:
                    self.assertEqual(Path(path).read_bytes(), b'document')
                    raise RuntimeError('parser failure')
            self.assertEqual(source.tell(), 2)
            self.assertFalse(list(Path(root).glob('printing-work-*')))

    def test_low_memory_refuses_work_before_source_read(self):
        from .processing import ProcessingBusy, local_document
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=192):
            with patch('printing.processing.available_memory_bytes', return_value=10 * 1024 * 1024):
                with self.assertRaises(ProcessingBusy):
                    with local_document(io.BytesIO(b'document')):
                        self.fail('Low memory work admitted')
            self.assertFalse(list(Path(root).glob('printing-work-*')))

    def test_low_disk_refuses_work_and_releases_slot(self):
        from .processing import ProcessingBusy, processing_slot
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root), MIN_PROCESSING_FREE_MEMORY_MB=0, MIN_PROCESSING_FREE_DISK_MB=256):
            with patch('printing.processing.shutil.disk_usage', return_value=shutil_usage(1024)):
                with self.assertRaises(ProcessingBusy):
                    with processing_slot():
                        self.fail('Low disk work admitted')
            with override_settings(MIN_PROCESSING_FREE_DISK_MB=0), processing_slot():
                pass


@override_settings(STORAGES=storage_tests.PATHLESS_STORAGES)
class TerminalDocumentTests(TestCase):
    setUp = storage_tests.StoragePortabilityTests.setUp
    create_job = storage_tests.StoragePortabilityTests.create_job

    def test_post_commit_cleanup_never_throws_when_storage_and_journal_fail(self):
        from .services import delete_replaced_uploads
        with patch('printing.services.default_storage.delete', side_effect=OSError('storage unavailable')):
            with patch('printing.services.track_storage_write', side_effect=OSError('disk full')):
                delete_replaced_uploads(['printjobs/replaced/document.docx'])

    def test_failed_staged_deletion_is_journaled_and_retried(self):
        from .services import _delete_staged_files
        from .cleanup_journal import retry_storage_deletions
        key = 'printjobs/uncommitted/prepared/document.pdf'
        storage_tests.PathlessMemoryStorage.files[key] = b'failed staged file'
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root)):
            with patch('printing.services.default_storage.delete', side_effect=OSError('storage unavailable')):
                _delete_staged_files([key])
            self.assertIn(key, storage_tests.PathlessMemoryStorage.files)
            self.assertEqual(retry_storage_deletions(), (1, 0))
            self.assertNotIn(key, storage_tests.PathlessMemoryStorage.files)

    def test_cleanup_journal_never_deletes_a_committed_job_source(self):
        from .cleanup_journal import track_storage_write, retry_storage_deletions
        job = self.create_job()
        with tempfile.TemporaryDirectory() as root, override_settings(PRINT_PROCESSING_ROOT=Path(root)):
            track_storage_write(job.document.name, ready=True)
            self.assertEqual(retry_storage_deletions(), (0, 0))
            self.assertTrue(job.document.storage.exists(job.document.name))

    def test_cancellation_revokes_access_when_deletion_fails_then_cleanup_retries(self):
        from .services import terminate_print_job
        from django.core.management import call_command
        job = self.create_job()
        original = job.document.name
        with patch('printing.services.delete_preview_artifacts', return_value=False):
            terminate_print_job(job, PrintJob.Status.CANCELLED)
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.CANCELLED)
        self.assertTrue(job.document.storage.exists(original))
        call_command('cleanup_expired_print_jobs')
        self.assertFalse(job.document.storage.exists(original))
    def test_stale_job_instance_never_fetches_after_terminal_transition(self):
        for status in (PrintJob.Status.COMPLETED, PrintJob.Status.CANCELLED, PrintJob.Status.EXPIRED, PrintJob.Status.FAILED):
            with self.subTest(status=status):
                job = self.create_job()
                PrintJob.objects.filter(pk=job.pk).update(status=status)
                with patch.object(job.document.storage, 'open', side_effect=AssertionError('Fetched terminal file')) as retrieval:
                    with self.assertRaises(PreviewError):
                        get_preview_page(job, 1)
                    retrieval.assert_not_called()

    def test_expired_job_never_fetches_source(self):
        job = self.create_job(expires_at=timezone.now() - timedelta(seconds=1))
        with patch.object(job.document.storage, 'open', side_effect=AssertionError('Fetched expired file')) as retrieval:
            with self.assertRaises(PreviewError):
                get_preview_page(job, 1)
            retrieval.assert_not_called()


def shutil_usage(free):
    import shutil
    return type(shutil.disk_usage('.'))(free, 0, free)
