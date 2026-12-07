"""Evidence lookup: fetch log lines by line_no from events.parquet."""
from pathlib import Path

import duckdb
import pandas as pd

from agents.parser.formats import FORMATS, SOURCES, header_regex


def get_lines(events_path: str, line_nos: list[int]) -> pd.DataFrame:
    """Return the event rows for the given line numbers, in line order."""
    if not line_nos:
        return pd.DataFrame()
    return duckdb.execute(
        "SELECT * FROM read_parquet(?) WHERE line_no IN (SELECT UNNEST(?)) ORDER BY line_no",
        [events_path, list(map(int, line_nos))],
    ).df()


def evidence_for(anomaly: dict | pd.Series, events_path: str) -> pd.DataFrame:
    """Return the evidence lines behind one anomaly row."""
    return get_lines(events_path, list(anomaly["evidence_line_nos"]))


def get_raw_lines(input_dir: str, line_nos: list[int]) -> dict[int, str]:
    """Look up original records, including continuation lines, using parser numbering."""
    paths = [Path(input_dir) / name for name in SOURCES]
    if any(not path.is_file() for path in paths):
        return {}
    return get_raw_records(paths, line_nos)


def get_raw_records(paths: list[Path], line_nos: list[int]) -> dict[int, str]:
    """Read original records using physical line numbers across ordered files."""
    wanted = set(map(int, line_nos))
    result = {}
    if not wanted:
        return result
    number = 0
    header = header_regex(FORMATS['OpenStack'])
    for path in paths:
        current = None
        with path.open(encoding='utf-8', errors='replace') as f:
            for line in f:
                number += 1
                if header.match(line.rstrip('\r\n')):
                    current = number if number in wanted else None
                    if current is not None:
                        result[current] = line.rstrip('\r\n')
                elif current is not None:
                    result[current] += '\n' + line.rstrip('\r\n')
    return result
