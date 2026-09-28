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
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{text}"
    return text


def csv_response(shop, report):
    jobs = list(report["jobs"])
    selected_date = report["period"]["kind"] == "day"
    labels = []
    for job in jobs:
        for item in metadata_items(job):
            if item["label"] not in labels:
                labels.append(item["label"])

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    filename = report["period"]["filename"] + ".csv"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(
        [
            "Request code",
            "Received",
            "Customer",
            *[_csv_safe(label) for label in labels],
            "Requested Copies",
            "Actual Copies",
            "Document",
            "Document Pages",
            "Physical Pages Printed",
            "Colour",
            "Paper",
            "Sides",
            "Pages",
            "Orientation",
            "Billable pages",
            "Rate per page (INR)",
            "Amount (INR)",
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
                job.effective_copies,
                _csv_safe(job.original_filename),
                job.document_page_count if job.document_page_count is not None else "Unknown",
                job.physical_pages if job.physical_pages is not None else "Unknown",
                job.get_color_mode_display(),
                job.get_paper_size_display(),
                job.get_print_side_display(),
                _csv_safe(job.pages_display),
                job.get_orientation_display(),
                job.billable_pages or "",
                job.rate_per_page if job.rate_per_page is not None else "",
                job.estimated_price if job.estimated_price is not None else "",
                job.get_status_display(),
                timezone.localtime(job.printed_at).strftime("%Y-%m-%d %H:%M:%S")
                if job.printed_at
                else "",
            ]
        )
    writer.writerow([])
    writer.writerow(["Summary"])
    writer.writerow(["Metric", "Value"])
    writer.writerow(["Shop", _csv_safe(shop.name)])
    writer.writerow(["Report period", report["period"]["title"]])
    writer.writerow(["Generated", report["generated_at"].isoformat()])
    writer.writerows(report["summary"])
    if report["period"]["kind"] != "day":
        writer.writerow([])
        writer.writerow(["Daily breakdown"])
        writer.writerow(["Date", "Requests", "Completed", "Copies", "Physical pages", "Earnings (INR)"])
        for row in report["daily"]:
            writer.writerow([row["day"].isoformat(), row["requests"], row["completed"], row["copies"], row["pages"], f"{row['earnings']:.2f}"])
    if not jobs:
        writer.writerow(["No printing activity was found for this period."])
    writer.writerow(["Customer document contents are never used for reports."])
    return response


def pdf_response(shop, report):
    jobs = list(report["jobs"])
    selected_date = report["period"]["kind"] == "day"
    output = io.BytesIO()
    page_size = landscape(A4)
    document = SimpleDocTemplate(
        output,
        pagesize=page_size,
        rightMargin=12 * mm,
        leftMargin=12 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"{shop.name} - {report['period']['title']}",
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
        return Paragraph(escape("" if value is None else str(value)), style)

    story = [
        Paragraph(escape(shop.name), title_style),
        Paragraph(
            escape("Detailed printing report | All history" if report["period"]["kind"] == "all"
                   else f"{report['period']['heading']} | {report['period']['title']}"),
            subtitle_style,
        ),
        Spacer(1, 5 * mm),
    ]
    summary_data = [[paragraph("Metric", header_style), paragraph("Value", header_style)]]
    summary_data.extend([[paragraph(label), paragraph(value)] for label, value in report["summary"]])
    summary_table = Table(summary_data, colWidths=[90 * mm, 169 * mm], repeatRows=1)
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

    if report["daily"]:
        story.append(Paragraph("Daily breakdown", styles["Heading2"]))
        daily_rows = [[paragraph(label, header_style) for label in ("Date", "Requests", "Completed", "Copies", "Physical pages", "Earnings (INR)")]]
        daily_rows.extend([
            [paragraph(value) for value in (row["day"].isoformat(), row["requests"], row["completed"], row["copies"], row["pages"], f"{row['earnings']:.2f}")]
            for row in report["daily"]
        ])
        daily_table = Table(daily_rows, repeatRows=1, colWidths=[42.5 * mm] * 6)
        daily_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#166534")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.extend([daily_table, Spacer(1, 6 * mm)])

    rows = [
        [
            paragraph("Code", header_style),
            paragraph("Date / time", header_style),
            paragraph("Customer / document", header_style),
            paragraph("Institution details", header_style),
            paragraph("Print settings / quantities", header_style),
            paragraph("Price", header_style),
            paragraph("Status", header_style),
        ]
    ]
    for job in jobs:
        settings = (
            f"{job.get_color_mode_display()}, "
            f"{job.get_paper_size_display()}, {job.get_print_side_display()}, "
            f"{job.pages_display}, {job.get_orientation_display()}. "
            f"Document pages: {job.document_page_count if job.document_page_count is not None else 'Unknown'}. "
            f"Requested copies: {job.copies}. Actual copies: {job.effective_copies}. "
            f"Physical pages printed: {job.physical_pages if job.physical_pages is not None else 'Unknown'}."
        )
        rows.append(
            [
                paragraph(job.request_code),
                paragraph(
                    timezone.localtime(job.report_date).strftime(
                        "%d %b %Y %H:%M"
                    )
                ),
                paragraph(f"{job.customer_name} | {job.original_filename}"),
                paragraph(metadata_text(job) or "-"),
                paragraph(settings),
                paragraph(
                    f"INR {job.estimated_price:.2f} | {job.billable_pages} pages x INR {job.rate_per_page:.2f}"
                    if job.estimated_price is not None and job.rate_per_page is not None
                    else (f"INR {job.estimated_price:.2f}" if job.estimated_price is not None else "Not calculated")
                ),
                paragraph(job.get_status_display()),
            ]
        )
    if len(rows) == 1:
        rows.append([paragraph("No printing activity was found for this period.")] + [""] * 6)

    detail_table = Table(
        rows,
        repeatRows=1,
        splitByRow=1,
        splitInRow=0,
        hAlign="LEFT",
        colWidths=[15 * mm, 23 * mm, 40 * mm, 38 * mm, 75 * mm, 39 * mm, 25 * mm],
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
    story.append(Paragraph("Customer document contents are never used for reports.", subtitle_style))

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
    filename = report["period"]["filename"] + ".pdf"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
