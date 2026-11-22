"""Read bounded Excel and CSV uploads while preserving literal text values."""

import csv
from contextlib import closing
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pandas as pd
from openpyxl import load_workbook


MAX_UPLOAD_BYTES = 10 * 1024**2
MAX_WORKBOOK_BYTES = 100 * 1024**2
MAX_ROWS = 50_000
MAX_COLUMNS = 200
MAX_CELLS = 2_000_000
EXCEL_ENGINES = {".xlsx": "openpyxl", ".xls": "xlrd"}


class SourceError(ValueError):
    """An upload error that can be displayed to the user."""


def _file_type(filename: str, content: bytes) -> str:
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise SourceError("Choose a non-empty file up to 10 MB.")

    extension = Path(filename).suffix.lower()
    if extension == ".xlsx":
        try:
            with ZipFile(BytesIO(content)) as workbook:
                unpacked_size = sum(entry.file_size for entry in workbook.infolist())
        except BadZipFile:
            raise SourceError("This file is not a readable .xlsx workbook.") from None
        if unpacked_size > MAX_WORKBOOK_BYTES:
            raise SourceError("The workbook exceeds 100 MB when unpacked. Split it before importing.")
    elif extension not in {".xls", ".csv"}:
        raise SourceError("Choose an .xlsx, .xls, or .csv file.")
    return extension


def worksheet_names(filename: str, content: bytes) -> tuple[str, ...]:
    extension = _file_type(filename, content)
    if extension == ".csv":
        return ()

    with pd.ExcelFile(BytesIO(content), engine=EXCEL_ENGINES[extension]) as workbook:
        return tuple(workbook.sheet_names)


def _read_csv(content: bytes) -> pd.DataFrame:
    rows = []
    positions = []
    try:
        with StringIO(content.decode("utf-8-sig"), newline="") as stream:
            reader = csv.reader(stream, strict=True)
            next_line = 1
            for cells in reader:
                line = next_line
                next_line = reader.line_num + 1
                if not cells:
                    continue
                if rows and len(cells) != len(rows[0]):
                    raise SourceError(f"CSV record {line} has a different field count from the header.")
                _check_dimensions(len(rows), len(cells))
                rows.append(cells)
                positions.append(line)
    except (UnicodeDecodeError, csv.Error):
        raise SourceError("Use a comma-separated CSV with UTF-8 encoding and valid quoting.") from None
    frame = pd.DataFrame(rows, dtype=object)
    frame.attrs["source_rows"] = tuple(positions)
    return frame


def _read_xlsx(content: bytes, worksheet: str | None) -> pd.DataFrame:
    rows = []
    columns = 0
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
    with closing(workbook):
        sheet = workbook[worksheet] if worksheet is not None else workbook.worksheets[0]
        sheet.reset_dimensions()
        for cells in sheet.values:
            row = list(cells)
            while row and row[-1] is None:
                row.pop()
            columns = max(columns, len(row))
            _check_dimensions(len(rows), columns)
            rows.append(row)
    return pd.DataFrame(rows, dtype=object)


def _check_dimensions(rows: int, columns: int) -> None:
    if rows > MAX_ROWS or columns > MAX_COLUMNS or rows * columns > MAX_CELLS:
        raise SourceError("Split the source to fit 50,000 rows, 200 columns, and 2 million cells per import.")


def read_source(filename: str, content: bytes, worksheet: str | None = None) -> pd.DataFrame:
    extension = _file_type(filename, content)
    if extension == ".csv":
        raw = _read_csv(content)
    elif extension == ".xlsx":
        raw = _read_xlsx(content, worksheet)
    else:
        raw = pd.read_excel(
            BytesIO(content),
            engine=EXCEL_ENGINES[extension],
            sheet_name=worksheet if worksheet is not None else 0,
            header=None,
            dtype=object,
            keep_default_na=False,
            nrows=MAX_ROWS + 2,
        )

    if raw.empty:
        raise SourceError("Add a header row and at least one data row.")
    _check_dimensions(len(raw) - 1, len(raw.columns))

    headings = ["" if pd.isna(value) else str(value) for value in raw.iloc[0]]
    if any(not name.strip() for name in headings):
        raise SourceError("Give every source column a header in the first row.")
    if len(set(headings)) != len(headings):
        raise SourceError("Give each source column a unique header.")

    data = raw.iloc[1:].set_axis(headings, axis="columns")
    data = data.where(data.notna() & data.ne(""), None).dropna(how="all")
    if data.empty:
        raise SourceError("Add at least one non-empty data row.")
    positions = raw.attrs.get("source_rows")
    data.attrs["source_rows"] = tuple(positions[index] if positions else index + 1 for index in data.index)
    return data.reset_index(drop=True)
