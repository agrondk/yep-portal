"""Bounded file readers. No extraction to disk, macro execution or formula evaluation."""

import csv
import json
from collections.abc import Iterable
from io import BytesIO, StringIO
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Any
from zipfile import ZipFile

import pdfplumber
import xlrd  # type: ignore[import-untyped]
from charset_normalizer import from_bytes
from defusedxml import ElementTree as ET  # type: ignore[import-untyped]
from openpyxl import load_workbook  # type: ignore[import-untyped]

MAX_BYTES = 2_000_000
MAX_ROWS = 500
MAX_COLS = 64


def archive(data: bytes, limit: int) -> list[tuple[str, bytes]]:
    with ZipFile(BytesIO(data)) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        if len(files) > limit or sum(i.file_size for i in files) > 8_000_000:
            raise ValueError("Archive exceeds import limits.")
        return [(i.filename, z.read(i)) for i in files]


def flatten(obj: dict[str, Any], prefix: str = "") -> dict[str, str]:
    out = {}
    for k, v in obj.items():
        key = prefix + str(k)
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        elif isinstance(v, list):
            raise ValueError("Choose a record path containing scalar fields.")
        else:
            out[key] = "" if v is None else str(v)
    return out


def parsed(
    data: bytes,
    name: str,
    *,
    sheet: str = "",
    header: int = 1,
    delimiter: str = "",
    encoding: str = "",
    path: str = "",
    widths: str = "",
) -> tuple[list[str], list[dict[str, str]]]:
    ext = PurePosixPath(name.lower()).suffix
    if not data or len(data) > MAX_BYTES or not 1 <= header <= 100:
        raise ValueError("File size or header row outside import limits.")

    def table(rows: Iterable[Any]) -> tuple[list[str], list[dict[str, str]]]:
        raw = []
        for i, row in enumerate(rows, 1):
            if i < header:
                continue
            if i - header > MAX_ROWS or len(row) > MAX_COLS:
                raise ValueError("Table exceeds import limits.")
            cells = ["" if x is None else str(x).strip() for x in row]
            if any(len(x) > 4000 for x in cells):
                raise ValueError("Cell is too long.")
            if any(cells):
                raw.append(cells)
        if len(raw) < 2:
            raise ValueError("Expected a header and data rows.")
        keys = raw.pop(0)
        if not all(keys) or len(set(keys)) != len(keys):
            raise ValueError("Column headers must be unique and nonblank.")
        if any(len(r) != len(keys) for r in raw):
            raise ValueError("Inconsistent row width.")
        return keys, [dict(zip(keys, r, strict=True)) for r in raw]

    if ext in {".csv", ".tsv", ".txt"}:
        if encoding and encoding not in ("utf-8-sig", "cp1250", "cp1252", "iso8859_2"):
            raise ValueError("Unsupported encoding.")
        try:
            s = data.decode(encoding or "utf-8-sig")
        except UnicodeDecodeError:
            if encoding:
                raise
            match = from_bytes(data, cp_isolation=["cp1250", "cp1252", "iso8859_2"]).best()
            if not match:
                raise ValueError("Choose a file encoding.") from None
            s = str(match)
        if widths:
            sizes = [int(v) for v in widths.split(",")]
            if len(sizes) > MAX_COLS or min(sizes) < 1 or sum(sizes) > 4000:
                raise ValueError("Invalid widths.")
            offsets = [sum(sizes[:i]) for i in range(len(sizes) + 1)]
            return table([[line[a:b] for a, b in pairwise(offsets)] for line in s.splitlines()])
        sep = delimiter or csv.Sniffer().sniff(s[:8192], delimiters=",;\t|").delimiter
        if sep not in (",", ";", "\t", "|"):
            raise ValueError("Invalid delimiter.")
        return table(csv.reader(StringIO(s), delimiter=sep, strict=True))
    if ext in {".xlsx", ".xlsm"}:
        archive(data, 250)
        book = load_workbook(BytesIO(data), read_only=True, keep_links=False, data_only=False)
        try:
            ws = book[sheet] if sheet else book.worksheets[0]
            if (ws.max_column or 0) > MAX_COLS:
                raise ValueError("Too many columns.")

            def values() -> Iterable[list[Any]]:
                width = 0
                for index, row in enumerate(ws.iter_rows(max_col=MAX_COLS + 1), 1):
                    if any(c.data_type in ("f", "e") for c in row):
                        raise ValueError("Remove formulas or errors.")
                    cells = [c.value for c in row]
                    if cells[-1] is not None:
                        raise ValueError("Too many columns.")
                    while cells and cells[-1] is None:
                        cells.pop()
                    if not width and any(cells) and index >= header:
                        width = len(cells)
                    if width and cells and len(cells) < width:
                        cells.extend([None] * (width - len(cells)))
                    yield cells

            return table(values())
        finally:
            book.close()
    if ext == ".xls":
        legacy = xlrd.open_workbook(file_contents=data, on_demand=True)
        try:
            sh = legacy.sheet_by_name(sheet) if sheet else legacy.sheet_by_index(0)
            return table(sh.row_values(i) for i in range(sh.nrows))
        finally:
            legacy.release_resources()
    if ext == ".ods":
        files = dict(archive(data, 250))
        ns = {
            "t": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
            "p": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
        }
        uri = "{" + ns["t"] + "}"
        sheets = ET.fromstring(files["content.xml"]).findall(".//t:table", ns)
        chosen = next(x for x in sheets if not sheet or x.get(uri + "name") == sheet)

        def ods_rows() -> Iterable[list[str]]:
            for row in chosen.findall("t:table-row", ns):
                vals: list[str] = []
                for cell in row:
                    if cell.tag != uri + "table-cell":
                        continue
                    repeat = int(cell.get(uri + "number-columns-repeated", "1"))
                    if len(vals) + repeat > MAX_COLS or cell.get(uri + "formula"):
                        raise ValueError("Unsupported ODS dimensions or formula.")
                    vals.extend(
                        [" ".join("".join(p.itertext()) for p in cell.findall("p:p", ns))] * repeat
                    )
                for _ in range(int(row.get(uri + "number-rows-repeated", "1"))):
                    yield vals

        return table(ods_rows())
    if ext in {".json", ".xml"}:
        if ext == ".json":
            records = json.loads(data)
            for key in path.strip("/").split("/") if path.strip("/") else []:
                records = records[key]
        else:
            root = ET.fromstring(data)
            records = [
                {**e.attrib, **{c.tag: "".join(c.itertext()) for c in e}}
                for e in root.findall(path or "./*")
            ]
        if (
            not isinstance(records, list)
            or not records
            or len(records) > MAX_ROWS
            or not all(isinstance(x, dict) for x in records)
        ):
            raise ValueError("Choose a path to a list of records.")
        objects = [flatten(x) for x in records]
        keys = list(dict.fromkeys(k for r in objects for k in r))
        return table([keys, *[[r.get(k, "") for k in keys] for r in objects]])
    if ext == ".pdf":
        with pdfplumber.open(BytesIO(data)) as pdf:
            if len(pdf.pages) > 20:
                raise ValueError("Maximum 20 PDF pages.")
            return table(row for page in pdf.pages for tab in page.extract_tables() for row in tab)
    raise ValueError("Unsupported file type.")
