import mimetypes
from pathlib import Path

from django import forms
from django.conf import settings

from .models import PrintJob

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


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
    document = MultipleFileField(max_length=500, widget=MultipleFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png,.doc,.docx"}))
    submission_token = forms.CharField(widget=forms.HiddenInput)
    page_choice = forms.ChoiceField(choices=(("all", "All pages"), ("custom", "Custom range")), initial="all", widget=forms.RadioSelect)

    class Meta:
        model = PrintJob
        fields = ["customer_name", "document", "color_mode", "copies", "paper_size", "print_side", "page_choice", "page_range", "orientation"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"placeholder": "e.g. Ravi Tiwari", "autocomplete": "name"}),
            "color_mode": forms.RadioSelect,
            "copies": forms.NumberInput(attrs={"min": 1, "max": 20, "inputmode": "numeric"}),
            "paper_size": forms.Select,
            "print_side": forms.Select,
            "page_range": forms.TextInput(attrs={"placeholder": "e.g. 1-3, 5", "inputmode": "text"}),
            "orientation": forms.Select,
        }

    def __init__(self, *args, shop=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.shop = shop
        self.documents = []
        self.max_upload_size_mb = settings.MAX_UPLOAD_SIZE_MB
        if not shop:
            return
        self.fields["color_mode"].choices = [choice for choice in PrintJob.ColorMode.choices if (choice[0] == PrintJob.ColorMode.BW and shop.supports_bw) or (choice[0] == PrintJob.ColorMode.COLOR and shop.supports_color)]
        self.fields["paper_size"].choices = [choice for choice in PrintJob.PaperSize.choices if (choice[0] == PrintJob.PaperSize.A4 and shop.supports_a4) or (choice[0] == PrintJob.PaperSize.A3 and shop.supports_a3)]
        self.fields["print_side"].choices = [choice for choice in PrintJob.PrintSide.choices if (choice[0] == PrintJob.PrintSide.SINGLE and shop.supports_single_sided) or (choice[0] == PrintJob.PrintSide.DOUBLE and shop.supports_double_sided)]
        accepted = []
        if shop.supports_pdf:
            accepted.extend([".pdf", ".doc", ".docx"])
        if shop.supports_images:
            accepted.extend([".jpg", ".jpeg", ".png"])
        self.fields["document"].widget.attrs["accept"] = ",".join(accepted)

    def clean_customer_name(self):
        return " ".join(self.cleaned_data["customer_name"].split())

    def clean_document(self):
        documents = self.cleaned_data["document"]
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
        if uploaded.size == 0:
            raise forms.ValidationError("The selected file is empty.")
        max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        if uploaded.size > max_bytes:
            raise forms.ValidationError(f"File must be {settings.MAX_UPLOAD_SIZE_MB} MB or smaller.")
        extension = Path(uploaded.name).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            raise forms.ValidationError("Upload a PDF, JPG, PNG, DOC, or DOCX file.")
        if self.shop and extension in {".pdf", ".doc", ".docx"} and not self.shop.supports_pdf:
            raise forms.ValidationError("This shop is not accepting document files.")
        if self.shop and extension in {".jpg", ".jpeg", ".png"} and not self.shop.supports_images:
            raise forms.ValidationError("This shop is not accepting image files.")
        content_type = (getattr(uploaded, "content_type", "") or "").lower()
        guessed_type = mimetypes.guess_type(uploaded.name)[0]
        if content_type not in ALLOWED_MIME_TYPES or guessed_type not in ALLOWED_MIME_TYPES:
            raise forms.ValidationError("The file type does not match a supported document format.")
        if extension == ".pdf":
            header = uploaded.read(5)
            uploaded.seek(0)
            if header != b"%PDF-":
                raise forms.ValidationError("This does not appear to be a valid PDF.")
        elif extension in {".jpg", ".jpeg"}:
            header = uploaded.read(3)
            uploaded.seek(0)
            if header != b"\xff\xd8\xff":
                raise forms.ValidationError("This does not appear to be a valid JPEG image.")
        elif extension == ".png":
            header = uploaded.read(8)
            uploaded.seek(0)
            if header != b"\x89PNG\r\n\x1a\n":
                raise forms.ValidationError("This does not appear to be a valid PNG image.")
        elif extension == ".docx":
            header = uploaded.read(4)
            uploaded.seek(0)
            if header != b"PK\x03\x04":
                raise forms.ValidationError("This does not appear to be a valid DOCX document.")
        elif extension == ".doc":
            header = uploaded.read(8)
            uploaded.seek(0)
            if header != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                raise forms.ValidationError("This does not appear to be a valid DOC document.")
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
            cleaned["page_range"] = ""
        return cleaned
