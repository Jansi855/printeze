import mimetypes
from pathlib import Path

from django import forms
from django.conf import settings
from PIL import Image

from .models import PrintJob
from .pdf_limits import MAX_PDF_PAGES, MAX_PDF_PAGE_PIXELS, PDF_VALIDATION_DPI, PDFLimitError
from .pricing import document_page_count, selected_page_count

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx", ".ppt", ".pptx"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def validate_upload_metadata(*, filename, size, content_type, shop=None):
    if not filename:
        raise forms.ValidationError("Choose a document to print.")
    if not isinstance(size, int) or size <= 0:
        raise forms.ValidationError("The selected file is empty.")
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if size > max_bytes:
        raise forms.ValidationError(f"File must be {settings.MAX_UPLOAD_SIZE_MB} MB or smaller.")
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise forms.ValidationError("Upload a PDF, JPG, PNG, DOC, DOCX, PPT, or PPTX file.")
    if shop and extension in {".pdf", ".doc", ".docx", ".ppt", ".pptx"} and not shop.supports_pdf:
        raise forms.ValidationError("This shop is not accepting document files.")
    if shop and extension in {".jpg", ".jpeg", ".png"} and not shop.supports_images:
        raise forms.ValidationError("This shop is not accepting image files.")
    normalized_type = (content_type or "").lower()
    guessed_type = mimetypes.guess_type(filename)[0]
    if normalized_type not in ALLOWED_MIME_TYPES or guessed_type not in ALLOWED_MIME_TYPES:
        raise forms.ValidationError("The file type does not match a supported document format.")
    return extension


def validate_document_signature(filename, header):
    extension = Path(filename).suffix.lower()
    signatures = {
        ".pdf": (b"%PDF-", "This does not appear to be a valid PDF."),
        ".jpg": (b"\xff\xd8\xff", "This does not appear to be a valid JPEG image."),
        ".jpeg": (b"\xff\xd8\xff", "This does not appear to be a valid JPEG image."),
        ".png": (b"\x89PNG\r\n\x1a\n", "This does not appear to be a valid PNG image."),
        ".docx": (b"PK\x03\x04", "This does not appear to be a valid DOCX document."),
        ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "This does not appear to be a valid DOC document."),
        ".ppt": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "This does not appear to be a valid PPT presentation."),
        ".pptx": (b"PK\x03\x04", "This does not appear to be a valid PPTX presentation."),
    }
    signature, message = signatures[extension]
    if not header.startswith(signature):
        raise forms.ValidationError(message)


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        uploads = data if isinstance(data, (list, tuple)) else [data]
        if not uploads:
            uploads = [None]
        cleaned, errors = [], []
        for upload in uploads:
            try:
                cleaned.append(super().clean(upload, initial))
            except forms.ValidationError as exc:
                errors.extend(f"{getattr(upload, 'name', 'Document')}: {message}" for message in exc.messages)
        if errors:
            raise forms.ValidationError(errors)
        return cleaned


class PrintJobForm(forms.ModelForm):
    max_pdf_pages = MAX_PDF_PAGES
    max_pdf_page_pixels = MAX_PDF_PAGE_PIXELS
    pdf_validation_dpi = PDF_VALIDATION_DPI
    document = MultipleFileField(max_length=500, widget=MultipleFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png,.doc,.docx,.ppt,.pptx"}))
    submission_token = forms.CharField(widget=forms.HiddenInput)
    page_choice = forms.ChoiceField(choices=(("all", "All pages"), ("custom", "Custom range")), initial="all", widget=forms.RadioSelect)

    class Meta:
        model = PrintJob
        fields = ["customer_name", "document", "color_mode", "copies", "paper_size", "print_side", "page_choice", "page_range", "orientation", "comment"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"placeholder": "e.g. Ravi Tiwari", "autocomplete": "name"}),
            "color_mode": forms.RadioSelect,
            "copies": forms.NumberInput(attrs={"min": 1, "max": 20, "inputmode": "numeric"}),
            "paper_size": forms.Select,
            "print_side": forms.Select,
            "page_range": forms.TextInput(attrs={"placeholder": "e.g. 1-3, 5", "inputmode": "text"}),
            "orientation": forms.Select,
            "comment": forms.Textarea(attrs={"rows": 3, "placeholder": "Add any special instructions for the shop..."}),
        }

    def __init__(self, *args, shop=None, files_required=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.shop = shop
        self.files_required = files_required
        self.documents = []
        self.max_upload_size_mb = settings.MAX_UPLOAD_SIZE_MB
        self.max_upload_files = settings.MAX_UPLOAD_FILES
        self.max_pdf_pages = settings.MAX_PDF_PAGES
        self.request_field_names = []
        self.fields["document"].required = files_required
        if not shop:
            return
        self.fields["color_mode"].choices = [choice for choice in PrintJob.ColorMode.choices if (choice[0] == PrintJob.ColorMode.BW and shop.supports_bw) or (choice[0] == PrintJob.ColorMode.COLOR and shop.supports_color)]
        self.fields["paper_size"].choices = [choice for choice in PrintJob.PaperSize.choices if (choice[0] == PrintJob.PaperSize.A4 and shop.supports_a4) or (choice[0] == PrintJob.PaperSize.A3 and shop.supports_a3)]
        self.fields["print_side"].choices = [choice for choice in PrintJob.PrintSide.choices if (choice[0] == PrintJob.PrintSide.SINGLE and shop.supports_single_sided) or (choice[0] == PrintJob.PrintSide.DOUBLE and shop.supports_double_sided)]
        for name in ("color_mode", "paper_size", "print_side"):
            if len(self.fields[name].choices) == 1:
                self.fields[name].initial = self.fields[name].choices[0][0]
        accepted = []
        if shop.supports_pdf:
            accepted.extend([".pdf", ".doc", ".docx", ".ppt", ".pptx"])
        if shop.supports_images:
            accepted.extend([".jpg", ".jpeg", ".png"])
        self.fields["document"].widget.attrs["accept"] = ",".join(accepted)
        if shop.has_institution_features:
            for configured in shop.request_fields.all():
                name = f"request_field_{configured.pk}"
                self.request_field_names.append(name)
                self.fields[name] = forms.CharField(
                    label=configured.label,
                    max_length=200,
                    required=True,
                    widget=forms.TextInput(
                        attrs={
                            "placeholder": configured.placeholder,
                            "autocomplete": "off",
                        }
                    ),
                )

    def clean_customer_name(self):
        return " ".join(self.cleaned_data["customer_name"].split())

    def clean_document(self):
        documents = [document for document in (self.cleaned_data.get("document") or []) if document]
        if not documents:
            if self.files_required:
                raise forms.ValidationError("Choose a document to print.")
            return None
        if len(documents) > settings.MAX_UPLOAD_FILES:
            raise forms.ValidationError(f"Choose no more than {settings.MAX_UPLOAD_FILES} files at once.")
        errors = []
        for uploaded in documents:
            try:
                self.validate_document(uploaded)
            except forms.ValidationError as exc:
                errors.extend(f"{uploaded.name}: {message}" for message in exc.messages)
        if errors:
            raise forms.ValidationError(errors)
        self.documents = documents
        # ModelForm still validates one document per PrintJob. The service creates
        # a separate job for every validated file in documents.
        return documents[0]

    def validate_document(self, uploaded):
        if not uploaded:
            raise forms.ValidationError("Choose a document to print.")
        validate_upload_metadata(
            filename=uploaded.name,
            size=uploaded.size,
            content_type=getattr(uploaded, "content_type", ""),
            shop=self.shop,
        )
        header = uploaded.read(8)
        uploaded.seek(0)
        validate_document_signature(uploaded.name, header)
        extension = Path(uploaded.name).suffix.lower()
        if extension == ".pdf":
            try:
                uploaded._validated_document_pages = document_page_count("pdf", uploaded, validate_raster=True)
            except PDFLimitError as exc:
                raise forms.ValidationError(str(exc)) from exc
        elif extension in {".jpg", ".jpeg", ".png"}:
            try:
                with Image.open(uploaded) as image:
                    if image.width * image.height > settings.MAX_IMAGE_PIXELS:
                        raise forms.ValidationError("This image has too many pixels. Choose a smaller image.")
            except (OSError, Image.DecompressionBombError) as exc:
                raise forms.ValidationError("This image cannot be read safely.") from exc
            finally:
                uploaded.seek(0)
        return uploaded

    def clean_copies(self):
        copies = self.cleaned_data.get("copies")
        if not copies or not 1 <= copies <= 20:
            raise forms.ValidationError("Choose between 1 and 20 copies.")
        return copies

    def clean(self):
        cleaned = super().clean()
        choice = cleaned.get("page_choice")
        page_range = (cleaned.get("page_range") or "").strip()
        if choice == "custom":
            if not page_range:
                self.add_error("page_range", "Enter the pages to print.")
            elif len(page_range) > 100 or any(ch not in "0123456789,- " for ch in page_range):
                self.add_error("page_range", "Use page numbers, commas, and hyphens only.")
            else:
                try:
                    selected_page_count(page_range)
                except (TypeError, ValueError):
                    self.add_error("page_range", "Enter valid pages such as 1-3, 5.")
        else:
            cleaned["page_range"] = ""
        return cleaned

    @property
    def request_fields(self):
        return [self[name] for name in self.request_field_names]

    @property
    def request_metadata(self):
        if not self.is_bound or not self.is_valid():
            return []
        configured = {
            f"request_field_{field.pk}": field
            for field in self.shop.request_fields.all()
        }
        return [
            {
                "field_id": field.pk,
                "label": field.label,
                "value": self.cleaned_data[name].strip(),
            }
            for name, field in configured.items()
        ]
