import csv
from io import BytesIO, StringIO
from typing import Any

from fastapi import Response
from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.styles import Font  # type: ignore[import-untyped]

from app.modules.finance.portal import pdf_bytes
from app.modules.franchise.models import Report
from app.modules.franchise.service import COUNTS, MONEY


def render(report: Report, fmt: str) -> Response:
    s = report.snapshot
    title = f"Franchise report: {report.period_start} to {report.period_end}"
    meta = f"Version {report.version} | {report.status} | {s['currency']} | {s['terms']}"
    rows: list[list[Any]] = [[title], [meta], [], ["Scope", *COUNTS, *MONEY]]
    for group, m in s["metrics"].items():
        rows.append([group, *[m[k] for k in COUNTS], *[float(m[k]) for k in MONEY]])
    rows.extend([[], ["Fee basis", "Definition", "Quantity / basis", "Rate", "Fee amount"]])
    for fee in s["fees"]:
        rows.append(
            [fee["basis"], fee["definition"], *[float(fee[k]) for k in ("value", "rate", "amount")]]
        )
    mime = "text/csv"
    if fmt == "pdf":
        mime = "application/pdf"
        body = pdf_bytes(
            title,
            [meta],
            [
                (g, ", ".join(f"{k}: {m[k]}" for k in (*COUNTS, *MONEY)))
                for g, m in s["metrics"].items()
            ]
            + [
                (f["definition"], f"{f['value']} ({f['basis']}) at {f['rate']}: {f['amount']} EUR")
                for f in s["fees"]
            ],
            "End of report",
        )
    elif fmt == "xlsx":
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        wb = Workbook()
        ws = wb.active
        ws.title = "Franchise report"
        for row in rows:
            ws.append(row)
            for c in ws[ws.max_row]:
                if isinstance(c.value, str):
                    c.data_type = "s"
        ws.merge_cells("A1:H1")
        ws.merge_cells("A2:H2")
        ws.freeze_panes = "B5"
        ws["A1"].font = Font(size=14, bold=True)
        for col in "ABCDEFGH":
            ws.column_dimensions[col].width = 36 if col in "AB" else 18
        buf = BytesIO()
        wb.save(buf)
        body = buf.getvalue()
    else:
        out = StringIO()
        for row in rows:
            csv.writer(out).writerow(
                [
                    "'" + v
                    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                    else v
                    for v in row
                ]
            )
        body = out.getvalue().encode("utf-8-sig")
    filename = f"franchise-{report.period_start}-v{report.version}.{fmt}"
    return Response(
        body,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
