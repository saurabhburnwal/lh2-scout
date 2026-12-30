"""Sheets API fixtures stop at the HTTP boundary. No live credentials in CI."""

import json
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from requests import Response, Timeout

from scout.sheets import HEADERS, Row, SheetError, Sheets


def reply(data=None, status=200, headers=None):
    result = Response()
    result.status_code = status
    result.headers.update(headers or {})
    result._content = json.dumps(data).encode()
    return result


def read_grid(*rows):
    return reply({"values": [HEADERS, *rows]})


def cells(row):
    return [row.company, row.website, row.country, *([""] * 10), row.uid]


@pytest.fixture
def sheet():
    return Sheets(Mock(), "private-workbook-id")


def test_assign_missing_and_duplicate_uuids_in_one_raw_batch(sheet):
    existing = Row(str(uuid4()), "Fixture One")
    initial = [cells(existing), [], ["Fixture Two"], cells(existing), ["", "no-company.example"]]
    calls = []

    def api(method, url, **kwargs):
        calls.append(method)
        if method == "GET":
            assert kwargs["params"] == {"valueRenderOption": "FORMULA"}
            return read_grid(*initial)
        assert method == "POST" and url.endswith("values:batchUpdate")
        payload = kwargs["json"]
        assert payload["valueInputOption"] == "RAW"
        assert [r["range"] for r in payload["data"]] == ["Companies!N4", "Companies!N5"]
        for position, item in zip([2, 3], payload["data"]):
            uid = item["values"][0][0]
            assert UUID(uid).version == 4
            initial[position] = cells(Row(uid, initial[position][0]))
        return reply({"totalUpdatedCells": 2})

    sheet.session.request.side_effect = api
    rows = sheet.read()
    assert rows[0] == existing
    assert [row.company for row in rows] == ["Fixture One", "Fixture Two", "Fixture One"]
    assert len({row.uid for row in rows}) == 3
    assert sheet.read() == rows
    assert calls == ["GET", "POST", "GET", "GET"]


def test_reordered_row_raw_outputs_only_and_clear_nulls(sheet):
    target = Row(str(uuid4()), "Fixture One", "one.example", "IN")
    other = Row(str(uuid4()), "Fixture Two")
    sheet.session.request.side_effect = [
        read_grid(cells(target), cells(other)),
        read_grid(cells(other), cells(target)),
        reply({"totalUpdatedCells": 10}),
    ]
    selected = sheet.read()[0]
    output = ["COMPLETE", "INVESTIGATE", "LOW", "=1+2", 1, "why", None, "?", "", "now"]
    assert sheet.write(selected, output)
    request = sheet.session.request.call_args
    assert request.args[0] == "POST"
    assert request.kwargs["json"] == {
        "valueInputOption": "RAW",
        "data": [
            {
                "range": "Companies!D3:M3",
                "values": [
                    ["COMPLETE", "INVESTIGATE", "LOW", "=1+2", 1, "why", "", "?", "", "now"]
                ],
            }
        ],
    }


@pytest.mark.parametrize("change", ["company", "website", "country", "deleted", "duplicate_id"])
def test_no_stale_or_ambiguous_write(sheet, change):
    target = Row(str(uuid4()), "Fixture", "fixture.example", "IN")
    current = cells(target)
    if change in ("company", "website", "country"):
        current[["company", "website", "country"].index(change)] = "Edited"
    rows = {"deleted": [], "duplicate_id": [current, current]}.get(change, [current])
    sheet.session.request.return_value = read_grid(*rows)
    assert not sheet.write(target, ["stale"] * 10)
    assert sheet.session.request.call_count == 1
    assert sheet.session.request.call_args.args[0] == "GET"


def test_header_mismatch_and_wrong_output_count_cannot_overwrite_inputs(sheet):
    sheet.session.request.return_value = reply({"values": [HEADERS[::-1]]})
    with pytest.raises(SheetError, match="header"):
        sheet.read()
    with pytest.raises(ValueError, match="ten"):
        sheet.write(Row(str(uuid4()), "Fixture"), ["value"] * 11)
    assert sheet.session.request.call_count == 1


def test_read_backoff_is_bounded(sheet, monkeypatch):
    waits = []
    monkeypatch.setattr("scout.sheets.time.sleep", waits.append)
    sheet.session.request.side_effect = [
        reply(status=429, headers={"Retry-After": "4"}),
        reply(status=503),
        read_grid(),
    ]
    with pytest.raises(SheetError, match="503"):
        sheet.read()
    assert waits == [4]
    assert sheet.session.request.call_count == 2


@pytest.mark.parametrize(
    "outcome",
    [
        Timeout("private-workbook-id"),
        reply(status=429),
        reply(status=403),
        reply({"totalUpdatedCells": 9}),
    ],
)
def test_write_failure_never_replays_stale_coordinates_or_exposes_ids(sheet, outcome):
    row = Row(str(uuid4()), "Fixture")
    sheet.session.request.side_effect = [
        read_grid(cells(row)),
        outcome,
        reply({"totalUpdatedCells": 10}),
    ]
    with pytest.raises(SheetError) as error:
        sheet.write(row, [""] * 10)
    assert "private-workbook-id" not in str(error.value)
    assert sheet.session.request.call_count == 2


def test_setup_refuses_populated_workbook(sheet):
    sheet.session.request.side_effect = [
        reply({"sheets": [{"properties": {"sheetId": 0}}]}),
        reply({"values": [["existing data"]]}),
    ]
    with pytest.raises(SheetError, match="Refusing"):
        sheet.initialize()
    assert all(call.args[0] == "GET" for call in sheet.session.request.call_args_list)


def test_partial_uuid_reread_must_not_be_a_snapshot(sheet):
    sheet.session.request.side_effect = [
        read_grid(["New company"]),
        reply({"totalUpdatedCells": 1}),
        read_grid(),
    ]
    with pytest.raises(SheetError):
        sheet.read()


def test_committed_raw_result_with_lost_ack_is_not_posted_twice(sheet):
    row = Row(str(uuid4()), "Fixture One")
    output = ["COMPLETE", "INVESTIGATE", "LOW", "=1+2", 1, " why ", "", "?", "url", "now"]
    saved = cells(row)
    calls = []

    def api(method, url, **kwargs):
        calls.append(method)
        if method == "GET":
            return read_grid(saved)
        saved[3:13] = kwargs["json"]["data"][0]["values"][0]
        raise Timeout

    sheet.session.request.side_effect = api
    with pytest.raises(SheetError):
        sheet.write(row, output)
    assert sheet.write(row, output)
    assert calls == ["GET", "POST", "GET"]
    saved[8] = "why"
    with pytest.raises(SheetError):
        sheet.write(row, output)
    assert calls[-2:] == ["GET", "POST"]
