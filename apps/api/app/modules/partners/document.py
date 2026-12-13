from datetime import date
from io import BytesIO
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, UploadFile
from PIL import Image as Raster
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Image, SimpleDocTemplate, Spacer
from sqlalchemy import or_, select

from app.modules.core.models import Organization
from app.modules.learning.pdfs import paragraph
from app.modules.partners.common import (
    Db,
    Staff,
    conflict,
    event,
    missing,
    orgs,
    parent,
    partners,
    write,
)
from app.modules.partners.models import Partner, ProposalBrand
from app.modules.partners.quotes import option_data, options, quote, sections, totals
from app.modules.partners.schemas import Option, Section

router = APIRouter(tags=["proposal documents"])


@router.put("/partners/brand/{org_id}/logo", dependencies=write)
def brand(org_id: UUID, file: UploadFile, context: Staff, db: Db) -> dict[str, bool]:
    if not db.scalar(select(Organization.id).where(Organization.id == org_id, orgs(context))):
        raise missing()
    raw = file.file.read(1_000_001)
    if len(raw) > 1_000_000:
        raise conflict("Logo exceeds 1 MB.")
    try:
        with Raster.open(BytesIO(raw), formats=["PNG", "JPEG"]) as img:
            if img.width * img.height > 2_000_000:
                raise ValueError("image too large")
            img.thumbnail((600, 300))
            clean = BytesIO()
            img.convert("RGBA").save(clean, format="PNG")
    except (ValueError, OSError, Raster.DecompressionBombError) as exc:
        raise conflict("Invalid logo.") from exc
    row = db.get(ProposalBrand, org_id) or ProposalBrand(organization_id=org_id)
    row.logo = clean.getvalue()
    db.add(row)
    db.commit()
    return {"saved": True}


def render(
    title: str,
    number: str,
    name: str,
    expiry: date,
    opts: list[Option],
    texts: list[Section],
    refs: list[str],
    sq: bool,
    logo: bytes | None,
) -> bytes:
    def t(en: str, al: str) -> str:
        return al if sq else en

    stream = BytesIO()
    doc = SimpleDocTemplate(
        stream,
        pagesize=A4,
        leftMargin=21 * mm,
        rightMargin=21 * mm,
        topMargin=28 * mm,
        bottomMargin=21 * mm,
        title=title,
    )
    story: list[Flowable] = []
    if logo:
        im = Image(BytesIO(logo))
        im._restrictSize(40 * mm, 16 * mm)
        story.append(im)

    def add(value: str, size: int = 11, bold: bool = False) -> None:
        if value:
            story.append(paragraph(value, size, bold=bold, colour="#1B6FB5" if bold else "#183449"))

    add(title, 24, True)
    add(name, 16, True)
    add(f"{number}   |   {t('Valid until', 'Vlen deri më')}: {expiry}")

    def eur(x: Any) -> str:
        return f"{x:,.2f} EUR"

    for o in opts:
        total = totals(o)
        add(
            f"{o.label}   |   {len(o.groups)} {t('groups', 'grupe')}   |   "
            f"{o.session_minutes} min   |   {eur(total['projected_total'])}",
            12,
            True,
        )
    content: dict[str, str] = {s.key: s.body_sq if sq else s.body_en for s in texts}
    add(content.get("intro", ""))
    heads = [
        ("program", t("Offer at a glance", "Oferta në pak fjalë")),
        ("about_us", t("About us", "Rreth nesh")),
        ("program", t("Program", "Programi")),
        ("session_flow", t("Session flow", "Zhvillimi i seancës")),
        ("schedule", t("Timetable", "Orari")),
        ("responsibilities", t("Responsibilities", "Përgjegjësitë")),
        ("investment", t("Investment", "Investimi")),
        ("terms", t("Terms and next steps", "Kushtet dhe hapat e radhës")),
    ]
    for idx, (key, heading) in enumerate(heads, 1):
        story.append(Spacer(1, 3 * mm))
        h = paragraph(f"{idx:02}   {heading}", 15, bold=True, colour="#1B6FB5")
        h.keepWithNext = True
        story.append(h)
        if idx != 1:
            add(content.get(key, ""))
        if idx == 1:
            for o in opts:
                add(
                    f"{o.label}: {len(o.groups)} x {o.sessions_per_week_per_group} "
                    f"{t('sessions per week', 'seanca në javë')}, "
                    f"{o.weeks_planned} {t('weeks', 'javë')}."
                )
        if idx == 2 and refs:
            add(t("References: ", "Referenca: ") + ", ".join(refs))
        if idx == 5:
            for o in opts:
                add(o.label + ": " + ", ".join(g.label for g in o.groups))
        if idx == 7:
            for o in opts:
                v = totals(o)
                add(o.label, 12, True)
                add(
                    f"{t('Regular unit price', 'Çmimi i rregullt')}: {eur(o.regular_price)}  |  "
                    f"{o.price_basis}  |  VAT: {o.vat_mode}"
                )
                if o.promo_price is not None:
                    add(f"{t('Promotional unit price', 'Çmimi promocional')}: {eur(o.promo_price)}")
                    if o.promo_valid_until:
                        add(f"{t('Promotion until', 'Promocioni deri më')}: {o.promo_valid_until}")
                    if o.promo_sessions_limit:
                        add(
                            f"{t('Promotional sessions', 'Seanca promocionale')}: "
                            f"{o.promo_sessions_limit}"
                        )
                if v["weekly"] is not None:
                    add(
                        f"{t('First week / regular', 'Java e parë / e rregullt')}: "
                        f"{eur(v['weekly'])} / {eur(v['regular_weekly'])}"
                    )
                add(
                    f"{t('Projected / regular / savings', 'Parashikimi / i rregullt / kursimi')}: "
                    f"{eur(v['projected_total'])} / {eur(v['regular_total'])} / {eur(v['savings'])}"
                )
        if idx == 8:
            add(content.get("next_steps", ""))
    add(
        t(
            "Signature: ____________________     Date: __________",
            "Nënshkrimi: ____________________     Data: __________",
        )
    )

    def frame(c: Canvas, d: SimpleDocTemplate) -> None:
        w, h = A4
        c.setFillColor(colors.HexColor("#1B6FB5"))
        c.rect(0, h - 18 * mm, w, 18 * mm, fill=1, stroke=0)
        c.setFont("Helvetica-Bold", 12)
        c.setFillColor(colors.white)
        c.drawString(21 * mm, h - 11 * mm, "YOUNG ENGINEERS PRISHTINA")
        c.setFillColor(colors.HexColor("#3AA335"))
        c.rect(0, h - 19 * mm, w, mm, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#183449"))
        c.setFont("Helvetica", 9)
        c.drawString(21 * mm, 11 * mm, number)
        c.drawRightString(w - 21 * mm, 11 * mm, str(d.page))

    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return stream.getvalue()


@router.get("/proposals/{key}/pdf")
def proposal_pdf(
    key: UUID, context: Staff, db: Db, request: Request, lang: Literal["sq", "en"] = "sq"
) -> Response:
    q = quote(db, context, key)
    p = parent(db, context, q.partner_id)
    day = date.today()
    refs = list(
        db.scalars(
            partners(context)
            .with_only_columns(Partner.name)
            .where(
                Partner.organization_id == p.organization_id,
                Partner.relationship_status == "active",
                Partner.can_be_cited.is_(True),
                or_(Partner.effective_from.is_(None), Partner.effective_from <= day),
                or_(Partner.effective_to.is_(None), Partner.effective_to >= day),
            )
            .order_by(Partner.name)
        )
    )
    brand = db.get(ProposalBrand, p.organization_id)
    data = render(
        q.title,
        q.number,
        p.name,
        q.valid_until,
        [option_data(db, o) for o in options(db, key)],
        sections(db, key),
        refs,
        lang == "sq",
        brand.logo if brand else None,
    )
    event(db, context, request, "proposal.pdf_generated", key, p.id)
    db.commit()
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'inline; filename="{q.number}-{lang}.pdf"',
        },
    )
