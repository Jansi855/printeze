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


class PrintJobForm(forms.ModelForm):
    submission_token = forms.CharField(widget=forms.HiddenInput)
    page_choice = forms.ChoiceField(choices=(("all", "All pages"), ("custom", "Custom range")), initial="all", widget=forms.RadioSelect)

    class Meta:
        model = PrintJob
        fields = ["customer_name", "document", "color_mode", "copies", "paper_size", "print_side", "page_choice", "page_range", "orientation"]
        widgets = {
            "customer_name": forms.TextInput(attrs={"placeholder": "e.g. Ravi Tiwari", "autocomplete": "name"}),
            "document": forms.FileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png,.doc,.docx"}),
            "color_mode": forms.RadioSelect,
            "copies": forms.NumberInput(attrs={"min": 1, "max": 20, "inputmode": "numeric"}),
            "paper_size": forms.Select,
            "print_side": forms.Select,
            "page_range": forms.TextInput(attrs={"placeholder": "e.g. 1-3, 5", "inputmode": "text"}),
            "orientation": forms.Select,
        }

    def clean_customer_name(self):
        return " ".join(self.cleaned_data["customer_name"].split())

    def clean_document(self):
        uploaded = self.cleaned_data.get("document")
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
