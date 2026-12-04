"""Synthetic HTML fixtures for the independent public-calendar comparison."""
from copy import deepcopy
from datetime import date, timedelta
import io
import json
from urllib.error import URLError
from urllib.request import Request

import pytest

from scripts.verify_contribution_calendar import (
    ComparisonError, PublicGitHubRedirect, fetch_public_calendar,
    parse_public_calendar, verify_calendar,
)


def fixture(counts=(0, 1, 1200)):
    start = date(2024, 2, 28)
    end = start + timedelta(days=len(counts) - 1)
    days = [{"date": (start + timedelta(days=i)).isoformat(), "count": count, "level": "NONE" if not count else "FIRST_QUARTILE"} for i, count in enumerate(counts)]
    snapshot = {"username": "fixture-only-user", "calendar": {
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "total_contributions": sum(counts), "days": days,
    }}
    html = f'<h2 id="js-contribution-activity-description">{sum(counts):,} contributions in the last year</h2>'
    html += f'<div class="js-calendar-graph" data-from="{start} 00:00:00 UTC" data-to="{end} 23:59:59 UTC"><table>'
    # GitHub's HTML is row-major, so deliberately do not emit chronological dates.
    for i, item in reversed(list(enumerate(days))):
        identity = f"contribution-day-component-{i}"
        text = "No contributions" if not item["count"] else f'{item["count"]:,} contribution' + ("s" if item["count"] != 1 else "")
        html += f'<td data-date="{item["date"]}" id="{identity}"></td><tool-tip for="{identity}">{text} on a fixture date.</tool-tip>'
    return snapshot, html + "</table></div>"


def test_every_day_total_and_leap_year_period_match_independently():
    snapshot, html = fixture()
    parsed = parse_public_calendar(html)
    assert parsed["days"] == [{"date": row["date"], "count": row["count"]} for row in snapshot["calendar"]["days"]]
    assert verify_calendar(snapshot, html) == {
        "start_date": "2024-02-28", "end_date": "2024-03-01", "days": 3, "total_contributions": 1201,
    }


def test_zero_is_only_accepted_when_both_complete_calendars_are_zero():
    snapshot, html = fixture((0, 0, 0))
    assert verify_calendar(snapshot, html)["total_contributions"] == 0
    with pytest.raises(ComparisonError):
        verify_calendar(snapshot, "")


def test_equal_totals_do_not_hide_daily_mismatch():
    snapshot, html = fixture((0, 1, 2))
    snapshot["calendar"]["days"][1]["count"] = 2
    snapshot["calendar"]["days"][2]["count"] = 1
    with pytest.raises(ComparisonError, match="daily"):
        verify_calendar(snapshot, html)


def test_matching_days_do_not_hide_header_total_or_period_mismatch():
    snapshot, html = fixture()
    with pytest.raises(ComparisonError, match="total"):
        verify_calendar(snapshot, html.replace("1,201 contributions in", "1,202 contributions in"))
    with pytest.raises(ComparisonError, match="dates"):
        verify_calendar(snapshot, html.replace('data-from="2024-02-28', 'data-from="2024-02-27'))


@pytest.mark.parametrize("mutation", [
    lambda value: value.replace('data-date="2024-02-29"', 'data-date="2024-02-28"'),
    lambda value: value.replace('for="contribution-day-component-1"', 'for="unrelated"'),
    lambda value: value.replace("1 contribution on", "Unknown contributions on"),
    lambda value: value.replace("No contributions on", "-1 contributions on"),
])
def test_incomplete_duplicate_or_unrecognized_html_fails_closed(mutation):
    _, html = fixture()
    with pytest.raises(ComparisonError):
        parse_public_calendar(mutation(html))


@pytest.mark.parametrize("mutation", [
    lambda value: value["days"].pop(),
    lambda value: value["days"].append(deepcopy(value["days"][0])),
    lambda value: value["days"][0].update(count=True),
    lambda value: value.update(total_contributions=None),
])
def test_invalid_graphql_snapshot_cannot_pass_comparison(mutation):
    snapshot, html = fixture()
    mutation(snapshot["calendar"])
    with pytest.raises(ComparisonError):
        verify_calendar(snapshot, html)


class Response(io.BytesIO):
    def geturl(self):
        return "https://github.com/users/fixture-only-user/contributions"


def test_fetch_uses_default_rolling_view_without_date_parameters_or_credentials(monkeypatch):
    snapshot, html = fixture()
    monkeypatch.setenv("GITHUB_TOKEN", "MUST_NOT_BE_SENT")
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == "https://github.com/users/fixture-only-user/contributions"
            assert not request.has_header("Authorization")
            assert not request.has_header("Cookie")
            assert timeout == 25
            return Response(html.encode())
    assert verify_calendar(snapshot, opener=Opener())["total_contributions"] == 1201


def test_historical_snapshot_fails_when_current_rolling_period_differs():
    snapshot, _ = fixture()
    _, current_html = fixture((0, 1, 1200, 0))
    with pytest.raises(ComparisonError, match="periods"):
        verify_calendar(snapshot, current_html)


def test_network_failure_and_redirect_are_sanitized():
    class Opener:
        def open(self, *args, **kwargs):
            raise URLError("confidential-remote-error")
    with pytest.raises(ComparisonError) as exc:
        fetch_public_calendar("fixture-only-user", "2024-02-28", "2024-03-01", opener=Opener())
    assert "confidential" not in str(exc.value)
    with pytest.raises(ComparisonError):
        PublicGitHubRedirect().redirect_request(Request("https://github.com/"), None, 302, "", {}, "https://other.invalid/")


def test_cli_failure_is_nonzero_without_exposing_remote_details(tmp_path, monkeypatch, capsys):
    from scripts import verify_contribution_calendar as module
    snapshot, _ = fixture()
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["verify", "--snapshot", str(path)])
    def fail(*args, **kwargs):
        raise ComparisonError("PRIVATE_SECRET")
    monkeypatch.setattr(module, "verify_calendar", fail)
    assert module.main() == 1
    assert "PRIVATE_SECRET" not in capsys.readouterr().out
