"""Column mapping, value validation, and downloadable source-row diagnostics."""

import csv
import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation, localcontext
from io import StringIO
from uuid import UUID

import pandas as pd
import sqlalchemy as sa


@dataclass(frozen=True)
class RowIssue:
    row: int
    column: str
    reason: str


def mapped_data(source: pd.DataFrame, mapping: dict[str, str | None]) -> pd.DataFrame:
    selected = {name: mapping.get(name, name) for name in source.columns}
    selected = {name: target for name, target in selected.items() if target is not None}
    if not selected or any(not target.strip() for target in selected.values()):
        raise ValueError("Include at least one column and give each included column a destination name.")
    if len(set(selected.values())) != len(selected):
        raise ValueError("Map each included column to a distinct destination column.")
    return source.loc[:, list(selected)].rename(columns=selected)


def _coerce(value, sql_type, backend):
    if isinstance(sql_type, sa.Boolean):
        return {"true": True, "false": False, "1": True, "0": False}[str(value).lower()]
    if isinstance(sql_type, sa.Enum):
        value = str(value)
        if value not in sql_type.enums:
            raise ValueError("Choose an allowed value.")
        return value
    if isinstance(sql_type, sa.String):
        value = str(value)
        if sql_type.length is not None and len(value) > sql_type.length:
            raise ValueError(f"Use at most {sql_type.length} characters.")
        return value
    if isinstance(sql_type, sa.Integer):
        number = Decimal(str(value))
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError("Enter a whole number.")
        widths = {"TINYINT": 8, "SMALLINT": 16, "MEDIUMINT": 24, "INTEGER": 32, "BIGINT": 64}
        width = 64 if backend == "sqlite" else widths.get(type(sql_type).__name__.upper(), 64)
        unsigned = getattr(sql_type, "unsigned", False)
        lower, upper = (0, 2**width) if unsigned else (-(2 ** (width - 1)), 2 ** (width - 1))
        if not lower <= number < upper:
            raise ValueError("Enter a whole number within the destination's range.")
        return int(number)
    if isinstance(sql_type, sa.Float):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Enter a finite number.")
        return number
    if isinstance(sql_type, sa.Numeric):
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Enter a finite decimal number.")
        if sql_type.precision is not None and sql_type.scale is not None:
            maximum = Decimal(10) ** (sql_type.precision - sql_type.scale)
            with localcontext() as context:
                context.prec = max(context.prec, sql_type.precision + 1)
                if abs(number) >= maximum or number != round(number, sql_type.scale):
                    raise ValueError("Use a number that fits the destination precision and scale.")
        return number
    if isinstance(sql_type, sa.DateTime):
        return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if isinstance(sql_type, sa.Date):
        if isinstance(value, datetime) and value.time() == time():
            return value.date()
        return date.fromisoformat(str(value))
    if isinstance(sql_type, sa.Time):
        return value if isinstance(value, time) else time.fromisoformat(str(value))
    if isinstance(sql_type, sa.Uuid):
        return UUID(str(value)) if sql_type.as_uuid else str(UUID(str(value)))
    if isinstance(sql_type, sa.JSON):
        document = json.loads(value) if isinstance(value, str) else value
        json.dumps(document, allow_nan=False)
        return sa.JSON.NULL if document is None else document
    return value


def validate_rows(
    data: pd.DataFrame, table: sa.Table, keys: tuple[str, ...], backend: str
) -> tuple[pd.DataFrame, tuple[RowIssue, ...]]:
    positions = data.attrs.get("source_rows", range(2, len(data) + 2))
    result = data.copy()
    issues = []
    invalid_keys = set()
    for name in data.columns:
        column = table.c.get(name)
        if column is None:
            continue
        values = []
        for index, value in enumerate(data[name]):
            if value is None or pd.isna(value):
                if name in keys:
                    issues.append(RowIssue(positions[index], name, "Fill this match key."))
                    invalid_keys.add(index)
                elif not column.nullable:
                    issues.append(RowIssue(positions[index], name, "Fill this required value."))
                values.append(sa.null() if isinstance(column.type, sa.JSON) else None)
                continue
            try:
                values.append(_coerce(value, column.type, backend))
            except (ValueError, KeyError, TypeError, InvalidOperation, OverflowError) as error:
                message = str(error) if type(error) is ValueError and str(error).startswith(("Enter", "Choose", "Use")) else None
                issues.append(RowIssue(positions[index], name, message or f"Use a valid {column.type} value."))
                values.append(value)
                if name in keys:
                    invalid_keys.add(index)
        result[name] = pd.Series(values, index=data.index, dtype=object)

    if keys and all(name in result for name in keys):
        occurrences = defaultdict(list)
        for index, key in enumerate(result.loc[:, list(keys)].itertuples(index=False, name=None)):
            if index in invalid_keys:
                continue
            try:
                occurrences[key].append(index)
            except TypeError:
                issues.append(RowIssue(positions[index], ", ".join(keys), "Use a scalar value for each match key."))
        for matched in occurrences.values():
            if len(matched) > 1:
                issues.extend(RowIssue(positions[index], ", ".join(keys), "This match key repeats in the source.") for index in matched)
    return result, tuple(issues)


def report_csv(issues: tuple[RowIssue, ...]) -> bytes:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=["row", "column", "reason"])
    writer.writeheader()
    for issue in issues:
        record = asdict(issue)
        record["column"] = safe_csv_cell(issue.column)
        writer.writerow(record)
    return output.getvalue().encode("utf-8-sig")


def safe_csv_cell(value):
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value
