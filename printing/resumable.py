import hashlib
import io
import math
import time
import uuid
from core.observability import observed
from analytics.measurements import measure_batch
from datetime import timedelta
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from django import forms
from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .forms import PrintJobForm, validate_document_signature, validate_upload_metadata
from .conversion import ConversionError
from .models import ResumableUpload, ResumableUploadFile, Shop
from .processing import ProcessingBusy
from .services import (
    ShopUnavailable,
    _delete_staged_files,
    delete_replaced_uploads,
    new_batch_deadline,
    persist_prepared_jobs,
    prepare_print_jobs_from_storage,
)

PART_SIZE = 5 * 1024 * 1024
PRESIGNED_URL_TTL_SECONDS = 15 * 60
UPLOAD_SESSION_TTL_HOURS = 24


class ResumableUploadError(Exception):
    pass


class IncompleteUpload(ResumableUploadError):
    pass


class DocumentConversionFailed(ResumableUploadError):
    pass


class ShopNoLongerAccepting(ResumableUploadError):
    pass


def completion_stale_after():
    return timedelta(seconds=max(120, settings.PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS + 60))


def resumable_uploads_enabled():
    return settings.RESUMABLE_UPLOADS_ENABLED and settings.FILE_STORAGE_BACKEND in settings.S3_STORAGE_BACKENDS


def session_key_hash(request):
    if not request.session.session_key:
        request.session.save()
    return hashlib.sha256(request.session.session_key.encode()).hexdigest()


def get_s3_client():
    return boto3.client(
        "s3",
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        endpoint_url=settings.AWS_S3_ENDPOINT_URL,
        region_name=settings.AWS_S3_REGION_NAME,
        config=Config(
            signature_version="s3v4",
            retries={"total_max_attempts": 5, "mode": "adaptive"},
            connect_timeout=5,
            read_timeout=30,
            max_pool_connections=20,
            s3={"addressing_style": settings.AWS_S3_ADDRESSING_STYLE},
        ),
    )


def _error_code(exc):
    return str(exc.response.get("Error", {}).get("Code", ""))


def _head_object(client, object_key):
    try:
        return client.head_object(Bucket=settings.AWS_STORAGE_BUCKET_NAME, Key=object_key)
    except ClientError as exc:
        if _error_code(exc) in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def _list_parts(client, upload_file):
    parts = []
    marker = None
    while True:
        params = {
            "Bucket": settings.AWS_STORAGE_BUCKET_NAME,
            "Key": upload_file.object_key,
            "UploadId": upload_file.multipart_upload_id,
        }
        if marker is not None:
            params["PartNumberMarker"] = marker
        response = client.list_parts(**params)
        parts.extend(
            {"PartNumber": part["PartNumber"], "ETag": part["ETag"], "Size": part["Size"]}
            for part in response.get("Parts", [])
        )
        if not response.get("IsTruncated"):
            return parts
        marker = response.get("NextPartNumberMarker")
        if marker is None:
            raise ResumableUploadError("Object storage returned an invalid parts response.")


def _expected_part_count(upload_file):
    return math.ceil(upload_file.file_size / upload_file.part_size)


def _part_bounds(upload_file, part_number):
    start = (part_number - 1) * upload_file.part_size
    return start, min(start + upload_file.part_size, upload_file.file_size)


def _parts_are_complete(upload_file, parts):
    expected_count = _expected_part_count(upload_file)
    if [part["PartNumber"] for part in parts] != list(range(1, expected_count + 1)):
        return False
    for part in parts:
        start, end = _part_bounds(upload_file, part["PartNumber"])
        if part["Size"] != end - start:
            return False
    return True


def _valid_part_numbers(upload_file, uploaded_parts):
    valid = set()
    for part in uploaded_parts:
        if not 1 <= part["PartNumber"] <= _expected_part_count(upload_file):
            continue
        start, end = _part_bounds(upload_file, part["PartNumber"])
        if part["Size"] == end - start:
            valid.add(part["PartNumber"])
    return valid


def _presign_missing_parts(client, upload_file, uploaded_parts):
    uploaded_numbers = _valid_part_numbers(upload_file, uploaded_parts)
    signed = []
    for part_number in range(1, _expected_part_count(upload_file) + 1):
        if part_number in uploaded_numbers:
            continue
        start, end = _part_bounds(upload_file, part_number)
        signed.append({
            "number": part_number,
            "start": start,
            "end": end,
            "url": client.generate_presigned_url(
                "upload_part",
                Params={
                    "Bucket": settings.AWS_STORAGE_BUCKET_NAME,
                    "Key": upload_file.object_key,
                    "UploadId": upload_file.multipart_upload_id,
                    "PartNumber": part_number,
                },
                ExpiresIn=PRESIGNED_URL_TTL_SECONDS,
                HttpMethod="PUT",
            ),
        })
    return signed


def _file_payload(client, upload_file):
    if upload_file.status == ResumableUploadFile.Status.COMPLETED:
        uploaded_numbers = list(range(1, _expected_part_count(upload_file) + 1))
        return {
            "id": str(upload_file.uuid),
            "name": upload_file.original_filename,
            "size": upload_file.file_size,
            "part_size": upload_file.part_size,
            "uploaded_parts": uploaded_numbers,
            "parts": [],
        }
    try:
        uploaded_parts = _list_parts(client, upload_file)
    except ClientError as exc:
        if _error_code(exc) not in {"404", "NoSuchUpload", "NotFound"}:
            raise
        metadata = _head_object(client, upload_file.object_key)
        if metadata and metadata.get("ContentLength") == upload_file.file_size:
            upload_file.status = ResumableUploadFile.Status.COMPLETED
            upload_file.save(update_fields=["status", "updated_at"])
            return _file_payload(client, upload_file)
        raise ResumableUploadError("The saved upload can no longer be resumed.") from exc
    return {
        "id": str(upload_file.uuid),
        "name": upload_file.original_filename,
        "size": upload_file.file_size,
        "part_size": upload_file.part_size,
        "uploaded_parts": sorted(_valid_part_numbers(upload_file, uploaded_parts)),
        "parts": _presign_missing_parts(client, upload_file, uploaded_parts),
    }


def upload_payload(upload, client=None):
    client = client or get_s3_client()
    return {
        "id": str(upload.uuid),
        "status": upload.status,
        "files": [_file_payload(client, upload_file) for upload_file in upload.files.all()],
        "parts_url": reverse("printing:resumable_parts", args=[upload.shop.slug, upload.uuid]),
        "complete_url": reverse("printing:resumable_complete", args=[upload.shop.slug, upload.uuid]),
        "abort_url": reverse("printing:resumable_abort", args=[upload.shop.slug, upload.uuid]),
    }


def validate_preferences(data, shop):
    form_data = {key: value for key, value in data.items() if key != "files"}
    form = PrintJobForm(form_data, shop=shop, files_required=False)
    if not form.is_valid():
        raise forms.ValidationError({
            field: [error["message"] for error in errors]
            for field, errors in form.errors.get_json_data().items()
        })
    preferences = {name: form.cleaned_data[name] for name in (
        "customer_name", "color_mode", "copies", "paper_size", "print_side",
        "page_range", "orientation", "comment",
    )}
    preferences["request_metadata"] = form.request_metadata
    return preferences


def validate_file_descriptions(files, shop):
    if not isinstance(files, list) or not files:
        raise forms.ValidationError({"files": ["Choose at least one document to print."]})
    if len(files) > settings.MAX_UPLOAD_FILES:
        raise forms.ValidationError({"files": [f"Choose no more than {settings.MAX_UPLOAD_FILES} files at once."]})
    validated = []
    errors = []
    for item in files:
        try:
            if not isinstance(item, dict):
                raise forms.ValidationError("Invalid file information.")
            filename = Path(str(item.get("name", ""))).name[:255]
            size = item.get("size")
            if isinstance(size, bool):
                size = None
            extension = validate_upload_metadata(
                filename=filename,
                size=size,
                content_type=str(item.get("type", "")),
                shop=shop,
            )
            validated.append({
                "name": filename,
                "size": size,
                "type": str(item.get("type", "")).lower(),
                "extension": extension,
            })
        except forms.ValidationError as exc:
            display_name = item.get("name", "Document") if isinstance(item, dict) else "Document"
            errors.extend(f"{display_name}: {message}" for message in exc.messages)
        except (TypeError, ValueError):
            display_name = item.get("name", "Document") if isinstance(item, dict) else "Document"
            errors.append(f"{display_name}: Invalid file information.")
    if errors:
        raise forms.ValidationError({"files": errors})
    return validated


@observed("upload.resumable.start")
def create_upload(*, shop, request, data):
    token = str(data.get("submission_token", ""))
    if token not in request.session.get("upload_tokens", []):
        raise forms.ValidationError({"submission_token": ["This form was already submitted or expired. Refresh the page and try again."]})
    preferences = validate_preferences(data, shop)
    file_descriptions = validate_file_descriptions(data.get("files"), shop)
    owner_hash = session_key_hash(request)
    existing = ResumableUpload.objects.filter(
        shop=shop,
        session_key_hash=owner_hash,
        submission_token=token,
        status__in=[ResumableUpload.Status.UPLOADING, ResumableUpload.Status.COMPLETING],
        expires_at__gt=timezone.now(),
    ).order_by("-created_at").first()
    if existing:
        existing_files = [
            {"name": item.original_filename, "size": item.file_size, "type": item.content_type}
            for item in existing.files.all()
        ]
        requested_files = [
            {"name": item["name"], "size": item["size"], "type": item["type"]}
            for item in file_descriptions
        ]
        if existing.preferences == preferences and existing_files == requested_files:
            return resume_upload(existing)
        abort_upload(existing)
    upload = ResumableUpload.objects.create(
        shop=shop,
        session_key_hash=owner_hash,
        submission_token=token,
        preferences=preferences,
        expires_at=timezone.now() + timedelta(hours=UPLOAD_SESSION_TTL_HOURS),
    )
    client = get_s3_client()
    created_files = []
    initiated_uploads = []
    try:
        for description in file_descriptions:
            job_uuid = uuid.uuid4()
            object_key = f"printjobs/{job_uuid}/document{description['extension']}"
            response = client.create_multipart_upload(
                Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                Key=object_key,
                ContentType=description["type"],
            )
            initiated_uploads.append({"object_key": object_key, "upload_id": response["UploadId"]})
            created_files.append(ResumableUploadFile.objects.create(
                upload=upload,
                job_uuid=job_uuid,
                original_filename=description["name"],
                content_type=description["type"],
                file_size=description["size"],
                object_key=object_key,
                multipart_upload_id=response["UploadId"],
                part_size=PART_SIZE,
            ))
    except Exception as exc:
        for initiated in initiated_uploads:
            try:
                client.abort_multipart_upload(
                    Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                    Key=initiated["object_key"],
                    UploadId=initiated["upload_id"],
                )
            except ClientError:
                pass
        upload.status = ResumableUpload.Status.FAILED
        upload.error_message = "Object storage could not start the upload."
        upload.save(update_fields=["status", "error_message", "updated_at"])
        raise ResumableUploadError("Object storage could not start the upload.") from exc
    return upload_payload(upload, client)


def owned_upload(*, request, shop, upload_uuid):
    return ResumableUpload.objects.get(
        uuid=upload_uuid,
        shop=shop,
        session_key_hash=session_key_hash(request),
    )


@observed("upload.resumable.resume")
def resume_upload(upload):
    if upload.expires_at <= timezone.now():
        raise ResumableUploadError("This upload session has expired.")
    if upload.status == ResumableUpload.Status.COMPLETED:
        return {
            **upload_payload(upload),
            "redirect_url": reverse("printing:otp", args=[upload.first_job.uuid]),
        }
    if upload.status not in {ResumableUpload.Status.UPLOADING, ResumableUpload.Status.COMPLETING}:
        raise ResumableUploadError("This upload session can no longer be resumed.")
    if upload.status == ResumableUpload.Status.COMPLETING:
        if upload.updated_at > timezone.now() - completion_stale_after():
            raise IncompleteUpload("The upload is still being finalized. Please retry shortly.")
        upload.status = ResumableUpload.Status.UPLOADING
        upload.save(update_fields=["status", "updated_at"])
    return upload_payload(upload)


def _verify_completed_object(client, upload_file):
    metadata = _head_object(client, upload_file.object_key)
    if not metadata or metadata.get("ContentLength") != upload_file.file_size:
        raise ResumableUploadError(f"{upload_file.original_filename} did not upload completely.")
    image = Path(upload_file.original_filename).suffix.lower() in {".png", ".jpg", ".jpeg"}
    header_size = 65536 if image else 8
    response = client.get_object(
        Bucket=settings.AWS_STORAGE_BUCKET_NAME,
        Key=upload_file.object_key,
        Range=f"bytes=0-{header_size - 1}",
    )
    body = response["Body"]
    try:
        header = body.read(header_size)
    finally:
        body.close()
    validate_document_signature(upload_file.original_filename, header)
    if image:
        try:
            with Image.open(io.BytesIO(header)) as document:
                if document.width * document.height > settings.MAX_IMAGE_PIXELS:
                    raise forms.ValidationError("This image has too many pixels. Choose a smaller image.")
        except (OSError, Image.DecompressionBombError) as exc:
            raise forms.ValidationError("This image header cannot be read safely.") from exc


@observed("upload.resumable.complete")
@measure_batch
def complete_upload(upload):
    with transaction.atomic():
        locked = ResumableUpload.objects.select_for_update().get(pk=upload.pk)
        if locked.status == ResumableUpload.Status.COMPLETED:
            return locked.first_job
        if locked.status == ResumableUpload.Status.COMPLETING:
            raise IncompleteUpload("The upload is already being finalized.")
        if locked.status != ResumableUpload.Status.UPLOADING or locked.expires_at <= timezone.now():
            raise ResumableUploadError("This upload session can no longer be completed.")
        locked.status = ResumableUpload.Status.COMPLETING
        locked.error_message = ""
        locked.save(update_fields=["status", "error_message", "updated_at"])

    deadline = new_batch_deadline()
    prepared = None
    try:
        client = get_s3_client()
        for upload_file in upload.files.all():
            if deadline - time.monotonic() <= 0:
                raise ConversionError("The documents took too long to process. Try uploading PDFs instead.")
            if upload_file.status != ResumableUploadFile.Status.COMPLETED:
                try:
                    parts = _list_parts(client, upload_file)
                    if not _parts_are_complete(upload_file, parts):
                        raise IncompleteUpload(f"{upload_file.original_filename} still has missing parts.")
                    client.complete_multipart_upload(
                        Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                        Key=upload_file.object_key,
                        UploadId=upload_file.multipart_upload_id,
                        MultipartUpload={
                            "Parts": [{"ETag": part["ETag"], "PartNumber": part["PartNumber"]} for part in parts]
                        },
                    )
                except ClientError as exc:
                    if _error_code(exc) not in {"404", "NoSuchUpload", "NotFound"}:
                        raise
                    _verify_completed_object(client, upload_file)
                upload_file.status = ResumableUploadFile.Status.COMPLETED
                upload_file.save(update_fields=["status", "updated_at"])
            _verify_completed_object(client, upload_file)

        prepared = prepare_print_jobs_from_storage(upload=upload, deadline=deadline)
        completed_job = None
        discard_prepared = False
        with transaction.atomic():
            locked = ResumableUpload.objects.select_for_update().get(pk=upload.pk)
            if locked.status == ResumableUpload.Status.COMPLETED:
                completed_job = locked.first_job
                discard_prepared = True
            elif (locked.status != ResumableUpload.Status.COMPLETING
                    or locked.expires_at <= timezone.now()):
                raise ResumableUploadError("This upload session can no longer be completed.")
            else:
                active_shop = Shop.objects.select_for_update().get(pk=locked.shop_id)
                if (active_shop.status != Shop.Status.ACTIVE or not active_shop.is_active
                        or not active_shop.accepting_jobs):
                    raise ShopUnavailable("This shop is no longer accepting print requests.")
                completed_job = locked.shop.print_jobs.filter(
                    upload_batch=locked.upload_batch,
                ).order_by("created_at", "pk").first()
                if completed_job:
                    discard_prepared = True
                else:
                    jobs = persist_prepared_jobs(
                        prepared=prepared,
                        shop=active_shop,
                        upload_batch=locked.upload_batch,
                        preferences=locked.preferences,
                        expires_at=timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES),
                    )
                    completed_job = jobs[0]
                locked.status = ResumableUpload.Status.COMPLETED
                locked.first_job = completed_job
                locked.error_message = ""
                locked.save(update_fields=["status", "first_job", "error_message", "updated_at"])
                if prepared.originals_to_delete:
                    transaction.on_commit(
                        lambda keys=tuple(prepared.originals_to_delete): delete_replaced_uploads(keys)
                    )

        if discard_prepared:
            _delete_staged_files(prepared.staged_keys)
        return completed_job
    except ConversionError as exc:
        upload.status = ResumableUpload.Status.FAILED
        try:
            abort_upload(upload, force=True)
        finally:
            ResumableUpload.objects.filter(pk=upload.pk).update(
                status=ResumableUpload.Status.FAILED,
                error_message=str(exc),
                updated_at=timezone.now(),
            )
        raise DocumentConversionFailed(str(exc)) from exc
    except (IncompleteUpload, ProcessingBusy):
        _delete_staged_files(prepared.staged_keys if prepared else [])
        ResumableUpload.objects.filter(pk=upload.pk).update(
            status=ResumableUpload.Status.UPLOADING,
            updated_at=timezone.now(),
        )
        raise
    except ShopUnavailable as exc:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        ResumableUpload.objects.filter(pk=upload.pk).update(
            status=ResumableUpload.Status.UPLOADING,
            error_message=str(exc),
            updated_at=timezone.now(),
        )
        raise ShopNoLongerAccepting(str(exc)) from exc
    except forms.ValidationError as exc:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        abort_upload(upload, force=True)
        ResumableUpload.objects.filter(pk=upload.pk).update(
            status=ResumableUpload.Status.FAILED,
            error_message="An uploaded file did not match its declared format.",
            updated_at=timezone.now(),
        )
        raise ResumableUploadError("An uploaded file did not match its declared format.") from exc
    except Exception as exc:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        ResumableUpload.objects.filter(pk=upload.pk).update(
            status=ResumableUpload.Status.UPLOADING,
            error_message="The upload could not be finalized. Please retry.",
            updated_at=timezone.now(),
        )
        raise ResumableUploadError("The upload could not be finalized. Please retry.") from exc


@observed("upload.resumable.abort")
def abort_upload(upload, *, force=False):
    with transaction.atomic():
        locked = ResumableUpload.objects.select_for_update().get(pk=upload.pk)
        return _abort_locked_upload(locked, force=force)


def _abort_locked_upload(upload, *, force):
    if upload.status in {ResumableUpload.Status.ABORTED, ResumableUpload.Status.COMPLETED}:
        return
    if (
        not force and upload.status == ResumableUpload.Status.COMPLETING
        and upload.updated_at > timezone.now() - completion_stale_after()
    ):
        raise IncompleteUpload("The upload is being finalized and cannot be cancelled yet.")
    client = get_s3_client()
    errors = []
    for upload_file in upload.files.all():
        if upload_file.status == ResumableUploadFile.Status.ABORTED:
            continue
        try:
            if upload_file.status == ResumableUploadFile.Status.COMPLETED:
                client.delete_object(Bucket=settings.AWS_STORAGE_BUCKET_NAME, Key=upload_file.object_key)
            else:
                client.abort_multipart_upload(
                    Bucket=settings.AWS_STORAGE_BUCKET_NAME,
                    Key=upload_file.object_key,
                    UploadId=upload_file.multipart_upload_id,
                )
            upload_file.status = ResumableUploadFile.Status.ABORTED
            upload_file.save(update_fields=["status", "updated_at"])
        except ClientError as exc:
            if _error_code(exc) in {"404", "NoSuchUpload", "NoSuchKey", "NotFound"}:
                try:
                    client.delete_object(Bucket=settings.AWS_STORAGE_BUCKET_NAME, Key=upload_file.object_key)
                    upload_file.status = ResumableUploadFile.Status.ABORTED
                    upload_file.save(update_fields=["status", "updated_at"])
                except ClientError as deletion_error:
                    errors.append(deletion_error)
            else:
                errors.append(exc)
    if errors:
        raise errors[0]
    upload.status = ResumableUpload.Status.ABORTED
    upload.save(update_fields=["status", "updated_at"])


def configure_bucket_cors(origins):
    get_s3_client().put_bucket_cors(
        Bucket=settings.AWS_STORAGE_BUCKET_NAME,
        CORSConfiguration={
            "CORSRules": [{
                "AllowedHeaders": ["*"],
                "AllowedMethods": ["PUT"],
                "AllowedOrigins": sorted(set(origins)),
                "ExposeHeaders": ["ETag"],
                "MaxAgeSeconds": 3600,
            }]
        },
    )
