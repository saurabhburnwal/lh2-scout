"""Authenticated Google Sheets I/O. Run as a module once on an empty workbook."""

import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from uuid import UUID, uuid4

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException

HEADERS = [
    "Company",
    "Website",
    "Country",
    "Status",
    "Fit",
    "Confidence",
    "Primary dataset",
    "Opportunity count",
    "Why",
    "Evidence",
    "Follow-up",
    "Assessment URL",
    "Updated",
    "Row ID",
]
SCOPE = "https://www.googleapis.com/auth/spreadsheets"


@dataclass(frozen=True)
class Row:
    uid: str
    company: str
    website: str = ""
    country: str = ""


class SheetError(Exception):
    """Safe to report without exposing the workbook ID or the user's cells."""


class Sheets:
    def __init__(self, session: AuthorizedSession, sheet_id: str, tab: str = "Companies"):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sheet_id) or not re.fullmatch(r"\w+", tab):
            raise ValueError("Invalid spreadsheet ID or tab name")
        self.session = session
        self.url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}"
        self.tab = tab

    @classmethod
    def from_env(cls):
        account = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        credentials = Credentials.from_service_account_info(account, scopes=[SCOPE])
        return cls(AuthorizedSession(credentials), os.environ["SHEET_ID"])

    def _request(self, method, path="", **kwargs):
        # The worker retries failed writes from the saved assessment. Never replay
        # a write to the same physical row number, which may have moved.
        for attempt in range(2):
            try:
                response = self.session.request(
                    method, self.url + path, timeout=(5, 15), allow_redirects=False, **kwargs
                )
                status = response.status_code
                if status == 200:
                    return response.json()
            except (RequestException, GoogleAuthError, ValueError):
                raise SheetError("Sheets connection or authentication error") from None
            delay = response.headers.get("Retry-After", "2")
            if (
                method == "GET"
                and not attempt
                and status in (429, 500, 502, 503, 504)
                and delay.isdigit()
                and int(delay) <= 5
            ):
                time.sleep(int(delay))
                continue
            raise SheetError(f"Sheets HTTP {status}")

    def _update(self, ranges):
        body = {
            "valueInputOption": "RAW",
            "data": [
                {"range": f"{self.tab}!{cells}", "values": [values]} for cells, values in ranges
            ],
        }
        result = self._request("POST", "/values:batchUpdate", json=body)
        if result.get("totalUpdatedCells") != sum(len(values) for _, values in ranges):
            raise SheetError("Incomplete acknowledgement from Sheets")

    def _records(self):
        # Read formulas literally. A changing calculated value must not create
        # an unbounded stream of new inputs.
        response = self._request(
            "GET", f"/values/{self.tab}!A1:N", params={"valueRenderOption": "FORMULA"}
        )
        if response.get("nextPageToken") or response.get("majorDimension", "ROWS") != "ROWS":
            raise SheetError("Incomplete Sheet read")
        grid = response.get("values", [])
        if not grid or grid[0] != HEADERS:
            raise SheetError("Expected the LH2 Scout header in row 1")
        for number, cells in enumerate(grid[1:], start=2):
            if not isinstance(cells, list) or len(cells) > len(HEADERS):
                raise SheetError("Malformed Sheet row")
            row = [str(value).strip() for value in cells] + [""] * (14 - len(cells))
            yield number, Row(row[13], *row[:3]), cells[3:13]

    def _rows(self):
        for number, row, _ in self._records():
            yield number, row

    @staticmethod
    def _valid_uid(value):
        try:
            return str(UUID(value)) == value
        except ValueError:
            return False

    def read(self) -> list[Row]:
        """Assign UUIDs in one write. Re-read after assignment to observe any reordering."""
        seen = set()
        updates = []
        rows = []
        for number, row in self._rows():
            if not row.company:
                continue
            if row.uid in seen or not self._valid_uid(row.uid):
                updates.append((f"N{number}", [str(uuid4())]))
            seen.add(row.uid)
            rows.append(row)
        if updates:
            self._update(updates)
            expected = Counter((r.company, r.website, r.country) for r in rows)
            rows = [row for _, row in self._rows() if row.company]
            if (
                Counter((r.company, r.website, r.country) for r in rows) != expected
                or any(not self._valid_uid(r.uid) for r in rows)
                or len({r.uid for r in rows}) != len(rows)
            ):
                raise SheetError("Sheet changed during row identification")
        return rows

    def write(self, row: Row, values: list) -> bool:
        """Find the current physical row by UUID and reject edited/deleted/ambiguous targets."""
        if len(values) != 10:
            raise ValueError("Expected exactly ten generated values")
        matches = [
            (n, current, saved) for n, current, saved in self._records() if current.uid == row.uid
        ]
        if len(matches) != 1 or matches[0][1] != row or not row.company:
            return False
        number, _, saved = matches[0]
        # Sheets skips nulls. Empty strings explicitly clear previous results.
        clean = ["" if value is None else value for value in values]
        # A successful write may lose its acknowledgement. Compare the complete RAW
        # result, including timestamp and URL, against the same UUID-checked read.
        if clean[0] and saved == clean:
            return True
        self._update([(f"D{number}:M{number}", clean)])
        return True

    def initialize(self):
        """Format and protect a dedicated, blank, one-tab workbook. Refuse to replace data."""
        workbook = self._request("GET", params={"fields": "sheets(properties,protectedRanges)"})
        tabs = workbook["sheets"]
        if len(tabs) != 1:
            raise SheetError("Use a new workbook with one blank tab")
        tab = tabs[0]
        if self._request("GET", "/values/A:Z").get("values") or tab.get("protectedRanges"):
            raise SheetError("Refusing to replace existing data or protection")
        sheet = {"sheetId": tab["properties"]["sheetId"]}
        inputs = {**sheet, "startRowIndex": 1, "endColumnIndex": 3}
        credential = self.session.credentials.service_account_email
        requests = [
            {
                "updateSheetProperties": {
                    "properties": {
                        **sheet,
                        "title": self.tab,
                        "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 1},
                    },
                    "fields": "title,gridProperties.frozenRowCount,gridProperties.frozenColumnCount",
                }
            },
            {
                "addProtectedRange": {
                    "protectedRange": {
                        "description": "LH2 Scout generated fields and header",
                        "range": sheet,
                        "unprotectedRanges": [inputs],
                        "warningOnly": False,
                        "editors": {"users": [credential]},
                    }
                }
            },
        ]
        for i, width in enumerate(
            [185, 175, 110, 210, 145, 120, 280, 165, 380, 410, 350, 260, 205, 305]
        ):
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            **sheet,
                            "dimension": "COLUMNS",
                            "startIndex": i,
                            "endIndex": i + 1,
                        },
                        "properties": {"pixelSize": width, "hiddenByUser": i == 13},
                        "fields": "pixelSize,hiddenByUser",
                    }
                }
            )
        for area, color, bold in [
            ({**sheet, "endRowIndex": 1, "endColumnIndex": 14}, [0.07, 0.16, 0.26], True),
            ({**sheet, "endRowIndex": 1, "endColumnIndex": 3}, [0.02, 0.38, 0.33], True),
            (inputs, [0.92, 0.98, 0.96], False),
            (
                {**sheet, "startRowIndex": 1, "startColumnIndex": 3, "endColumnIndex": 14},
                [1, 1, 1],
                False,
            ),
        ]:
            ink = 1 if bold else 0.13
            requests.append(
                {
                    "repeatCell": {
                        "range": area,
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": dict(zip(["red", "green", "blue"], color)),
                                "wrapStrategy": "CLIP",
                                "verticalAlignment": "MIDDLE",
                                "textFormat": {
                                    "bold": bold,
                                    "foregroundColor": dict.fromkeys(["red", "green", "blue"], ink),
                                },
                            }
                        },
                        "fields": "userEnteredFormat",
                    }
                }
            )
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {**sheet, "dimension": "ROWS", "startIndex": 0},
                    "properties": {"pixelSize": 35},
                    "fields": "pixelSize",
                }
            }
        )
        self._request("POST", ":batchUpdate", json={"requests": requests})
        self._update([("A1:N1", HEADERS)])


if __name__ == "__main__":
    Sheets.from_env().initialize()
    print("Initialized Companies. Add companies in columns A to C, starting in row 2.")
