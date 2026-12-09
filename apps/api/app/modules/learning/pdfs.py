"""Printable learning documents. All user-provided values are treated as plain text."""

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer

INK = "#16344A"
TEAL = "#12736E"


def paragraph(text: str, size: int = 11, *, bold: bool = False, colour: str = INK) -> Paragraph:
    return Paragraph(
        escape(text).replace("\n", "<br/>"),
        ParagraphStyle(
            "text",
            fontName="Helvetica-Bold" if bold else "Helvetica",
            fontSize=size,
            leading=size * 1.35,
            textColor=colors.HexColor(colour),
            spaceAfter=6,
            splitLongWords=True,
        ),
    )


def document(title: str, story: list[Flowable], *, wide: bool = False) -> bytes:
    stream = BytesIO()
    paper = landscape(A4) if wide else A4
    doc = SimpleDocTemplate(
        stream,
        pagesize=paper,
        leftMargin=24 * mm,
        rightMargin=24 * mm,
        topMargin=29 * mm,
        bottomMargin=23 * mm,
        title=title,
        author="Young Engineers Prishtina",
    )

    def frame(canvas: Canvas, doc: SimpleDocTemplate) -> None:
        w, h = paper
        canvas.saveState()
        canvas.setFillColor(colors.HexColor(TEAL))
        canvas.rect(0, h - 5 * mm, w, 5 * mm, fill=1, stroke=0)
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(25 * mm, h - 18 * mm, "YOUNG ENGINEERS  /  PRISHTINA")
        canvas.setStrokeColor(colors.HexColor("#C9DAD9"))
        canvas.line(25 * mm, 17 * mm, w - 25 * mm, 17 * mm)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(25 * mm, 11 * mm, title)
        canvas.drawRightString(w - 25 * mm, 11 * mm, str(doc.page))
        canvas.restoreState()

    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return stream.getvalue()


def certificate_pdf(
    name: str, program: str, wording: str, number: str, issued: str, code: str, sq: bool
) -> bytes:
    title = "Certifikatë përfundimi" if sq else "Certificate of completion"
    return document(
        title,
        [
            paragraph(title, 28, bold=True),
            Spacer(1, 5 * mm),
            paragraph(name, 25, bold=True, colour=TEAL),
            paragraph(program, 17),
            paragraph(wording, 13),
            Spacer(1, 5 * mm),
            paragraph(("Lëshuar më" if sq else "Issued on") + f": {issued}    |    {number}"),
            paragraph(("Kodi i verifikimit" if sq else "Verification code") + f": {code}", 10),
        ],
        wide=True,
    )


def report_pdf(
    group: str,
    month: str,
    names: list[str],
    sessions: list[tuple[str, str, str, str, str]],
    attended: int,
    denominator: int,
) -> bytes:
    title = "Raport mujor i programit"
    rate = f"{100 * attended / denominator:.1f}%" if denominator else "Pa të dhëna"
    story: list[Flowable] = [
        paragraph(title, 24, bold=True),
        paragraph(f"{group}  /  {month}", 16, colour=TEAL),
        paragraph(
            f"Pjesëmarrës: {len(names)}   |   Seanca të zhvilluara: {len(sessions)}"
            f"   |   Vijueshmëria: {rate}"
        ),
        paragraph("Pjesëmarrësit", 14, bold=True),
        paragraph(", ".join(names) or "Asnjë pjesëmarrës."),
        paragraph("Seancat dhe pikat kryesore", 14, bold=True),
    ]
    for day, topic, model, principles, highlights in sessions:
        heading = paragraph(f"{day}   /   {topic}", 12, bold=True, colour=TEAL)
        heading.keepWithNext = True
        story.extend(
            [
                heading,
                paragraph(f"Modeli: {model or '-'}  |  Parimet: {principles or '-'}"),
                paragraph(highlights),
                Spacer(1, 2 * mm),
            ]
        )
    if not sessions:
        story.append(paragraph("Nuk ka seanca të zhvilluara gjatë këtij muaji."))
    return document(title, story)
