import csv
import io
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def metadata_items(job):
    if not isinstance(job.request_metadata, list):
        return []
    return [
        item
        for item in job.request_metadata
        if isinstance(item, dict) and item.get("label") and item.get("value")
    ]


def metadata_text(job):
    return "; ".join(
        f"{item['label']}: {item['value']}" for item in metadata_items(job)
    )


def _csv_safe(value):
    text = str(value or "")
    if text.startswith(("=", "+", "-", "@")):
        return f"'{text}"
    return text


def _report_filename(shop, selected_date, extension):
    period = selected_date.isoformat() if selected_date else "all-history"
    return f"{shop.slug}-report-{period}.{extension}"


def csv_response(shop, selected_date, jobs):
    labels = []
    for job in jobs:
        for item in metadata_items(job):
            if item["label"] not in labels:
                labels.append(item["label"])

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    filename = _report_filename(shop, selected_date, "csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(
        [
            "Request code",
            "Received",
            "Customer",
            *labels,
            "Copies",
            "Colour",
            "Paper",
            "Sides",
            "Pages",
            "Orientation",
            "Billable pages",
            "Rate per page (INR)",
            "Estimated price (INR)",
            "Status",
            "Completed",
        ]
    )
    for job in jobs:
        values = {item["label"]: item["value"] for item in metadata_items(job)}
        writer.writerow(
            [
                _csv_safe(job.request_code),
                timezone.localtime(job.created_at).strftime(
                    "%H:%M:%S" if selected_date else "%Y-%m-%d %H:%M:%S"
                ),
                _csv_safe(job.customer_name),
                *[_csv_safe(values.get(label, "")) for label in labels],
                job.copies,
                job.get_color_mode_display(),
                job.get_paper_size_display(),
                job.get_print_side_display(),
                job.pages_display,
                job.get_orientation_display(),
                job.billable_pages or "",
                job.rate_per_page if job.rate_per_page is not None else "",
                job.estimated_price if job.estimated_price is not None else "",
                job.get_status_display(),
                timezone.localtime(job.printed_at).strftime("%H:%M:%S")
                if job.printed_at
                else "",
            ]
        )
    return response


def pdf_response(shop, selected_date, jobs, summary):
    output = io.BytesIO()
    page_size = landscape(A4)
    document = SimpleDocTemplate(
        output,
        pagesize=page_size,
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=(
            f"{shop.name} daily report - {selected_date.isoformat()}"
            if selected_date
            else f"{shop.name} all-history report"
        ),
        author="Printeze",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=22,
        textColor=colors.HexColor("#102019"),
        alignment=TA_LEFT,
        spaceAfter=3 * mm,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#526158"),
    )
    cell_style = ParagraphStyle(
        "ReportCell",
        parent=styles["Normal"],
        fontSize=7.2,
        leading=9,
        textColor=colors.HexColor("#102019"),
    )
    header_style = ParagraphStyle(
        "ReportHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )

    def paragraph(value, style=cell_style):
        return Paragraph(escape(str(value or "")), style)

    story = [
        Paragraph(escape(shop.name), title_style),
        Paragraph(
            (
                f"Detailed daily printing report | {selected_date.strftime('%d %B %Y')}"
                if selected_date
                else "Detailed printing report | All history"
            ),
            subtitle_style,
        ),
        Spacer(1, 5 * mm),
    ]
    summary_data = [
        [
            paragraph("Requests", header_style),
            paragraph("Completed", header_style),
            paragraph("Pending", header_style),
            paragraph("Cancelled", header_style),
            paragraph("Expired", header_style),
            paragraph("Total copies", header_style),
            paragraph("Completed earnings", header_style),
        ],
        [
            paragraph(summary["total"]),
            paragraph(summary["completed"]),
            paragraph(summary["pending"]),
            paragraph(summary["cancelled"]),
            paragraph(summary["expired"]),
            paragraph(summary["copies"]),
            paragraph(f"INR {summary['earnings']:.2f}"),
        ],
    ]
    summary_table = Table(summary_data, colWidths=[37 * mm] * 7)
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#166534")),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#F2F6F0")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CAD4CC")),
                ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CAD4CC")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.extend([summary_table, Spacer(1, 6 * mm)])

    rows = [
        [
            paragraph("Code", header_style),
            paragraph("Time", header_style),
            paragraph("Customer", header_style),
            paragraph("Institution details", header_style),
            paragraph("Print settings", header_style),
            paragraph("Price", header_style),
            paragraph("Status", header_style),
        ]
    ]
    for job in jobs:
        settings = (
            f"{job.copies} x {job.get_color_mode_display()}, "
            f"{job.get_paper_size_display()}, {job.get_print_side_display()}, "
            f"{job.pages_display}, {job.get_orientation_display()}"
        )
        rows.append(
            [
                paragraph(job.request_code),
                paragraph(
                    timezone.localtime(job.created_at).strftime(
                        "%H:%M" if selected_date else "%d %b %Y %H:%M"
                    )
                ),
                paragraph(job.customer_name),
                paragraph(metadata_text(job) or "-"),
                paragraph(settings),
                paragraph(
                    f"INR {job.estimated_price:.2f} | {job.billable_pages} pages x INR {job.rate_per_page:.2f}"
                    if job.estimated_price is not None
                    else "Not calculated"
                ),
                paragraph(job.get_status_display()),
            ]
        )
    if len(rows) == 1:
        rows.append([paragraph("No print requests were received on this date.")] + [""] * 6)

    detail_table = Table(
        rows,
        repeatRows=1,
        splitByRow=1,
        splitInRow=0,
        hAlign="LEFT",
        colWidths=[15 * mm, 15 * mm, 32 * mm, 55 * mm, 68 * mm, 45 * mm, 25 * mm],
    )
    detail_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#102019")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9F7")]),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CAD4CC")),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#DDE4DF")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("SPAN", (0, 1), (-1, 1)) if len(jobs) == 0 else ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(detail_table)

    generated = timezone.localtime().strftime("%d %b %Y, %H:%M")

    def add_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#66736B"))
        canvas.drawString(12 * mm, 7 * mm, f"Generated by Printeze on {generated}")
        canvas.drawRightString(page_size[0] - 12 * mm, 7 * mm, f"Page {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=add_footer, onLaterPages=add_footer)
    response = HttpResponse(output.getvalue(), content_type="application/pdf")
    filename = _report_filename(shop, selected_date, "pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
