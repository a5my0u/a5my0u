"""Synthetic API responses for validation; these fixtures are never published."""
from copy import deepcopy
from datetime import date, timedelta
import io
import json
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from scripts.fetch_contribution_calendar import QUERY, fetch_calendar, normalize, validate_calendar
from scripts.fetch_github_data import DataError, GitHubClient, SameHostRedirect


def api_response(counts=(0, 2, 4, 1), start=date(2024, 2, 28)):
    days = [{"date": (start + timedelta(days=i)).isoformat(),
             "contributionCount": count,
             "contributionLevel": "NONE" if not count else "FOURTH_QUARTILE"}
            for i, count in enumerate(counts)]
    return {"data": {"user": {"login": "fixture-user", "contributionsCollection": {
        "startedAt": days[0]["date"] + "T00:00:00Z",
        "endedAt": days[-1]["date"] + "T23:59:59Z",
        "restrictedContributionsCount": 0,
        "contributionCalendar": {"totalContributions": sum(counts), "weeks": [{"contributionDays": days}]},
    }}}}


def collection(payload):
    return payload["data"]["user"]["contributionsCollection"]


def native_days(payload):
    return collection(payload)["contributionCalendar"]["weeks"][0]["contributionDays"]


def test_normalization_preserves_leap_day_native_levels_totals_and_bounds():
    result = normalize(api_response(), "Fixture-User")
    assert result["start_date"] == "2024-02-28"
    assert result["end_date"] == "2024-03-02"
    assert result["total_contributions"] == 7
    assert result["days"][1] == {"date": "2024-02-29", "count": 2, "level": "FOURTH_QUARTILE"}
    assert validate_calendar(result) == [(date(2024, 2, 28) + timedelta(days=i), n) for i, n in enumerate((0, 2, 4, 1))]


def test_full_year_calendar_can_include_first_partial_week():
    response = api_response((0,) * 370, date(2025, 11, 30))
    collection(response)["startedAt"] = "2025-12-04T05:00:00Z"
    result = normalize(response, "fixture-user")
    assert len(result["days"]) == 370
    assert result["total_contributions"] == 0
    assert result["start_date"] == "2025-11-30"
    assert result["end_date"] == "2026-12-04"


@pytest.mark.parametrize("response", [None, {}, {"data": None}, {"data": {"user": None}}, {"errors": [{"message": "fixture-confidential-detail"}]}])
def test_null_partial_and_error_responses_fail_without_exposing_payload(response):
    with pytest.raises(DataError) as exc:
        normalize(response, "fixture-user")
    assert "fixture-confidential-detail" not in str(exc.value)


def test_graphql_errors_reject_otherwise_valid_partial_data():
    response = api_response()
    response["errors"] = [{"message": "fixture-private-repository"}]
    with pytest.raises(DataError) as exc:
        normalize(response, "fixture-user")
    assert "fixture-private-repository" not in str(exc.value)


@pytest.mark.parametrize("value", [None, True, -1, "0", 1])
def test_restricted_or_unknown_aggregate_fails_closed(value):
    response = api_response()
    collection(response)["restrictedContributionsCount"] = value
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


@pytest.mark.parametrize("value", [None, True, -1, "7", 8])
def test_total_must_be_valid_and_equal_daily_sum(value):
    response = api_response()
    collection(response)["contributionCalendar"]["totalContributions"] = value
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


@pytest.mark.parametrize("value", [None, True, -1, "2", 1.5])
def test_invalid_daily_counts_are_not_coerced(value):
    response = api_response()
    native_days(response)[1]["contributionCount"] = value
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "bad_date", "out_of_range", "empty"])
def test_incomplete_or_invalid_day_coverage_is_rejected(mutation):
    response = api_response()
    days = native_days(response)
    if mutation == "missing":
        days.pop(1)
    elif mutation == "duplicate":
        days[1]["date"] = days[0]["date"]
    elif mutation == "bad_date":
        days[1]["date"] = "2024-02-30"
    elif mutation == "out_of_range":
        days[-1]["date"] = "2024-03-03"
    else:
        days.clear()
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


@pytest.mark.parametrize("index,level", [(0, "FIRST_QUARTILE"), (1, "NONE"), (1, "UNKNOWN"), (1, None)])
def test_native_levels_must_agree_with_zero_or_positive_counts(index, level):
    response = api_response()
    native_days(response)[index]["contributionLevel"] = level
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


def test_wrong_user_and_missing_calendar_do_not_produce_sample_or_zero_data():
    with pytest.raises(DataError):
        normalize(api_response(), "another-user")
    response = api_response()
    collection(response)["contributionCalendar"] = None
    with pytest.raises(DataError):
        normalize(response, "fixture-user")


def test_normalization_drops_unrequested_remote_fields():
    response = api_response()
    response["secret"] = "fixture-extra-metadata"
    collection(response)["repository"] = {"name": "fixture-private-repository"}
    native_days(response)[1]["token"] = "fixture-secret-token"
    serialized = json.dumps(normalize(response, "fixture-user"))
    for value in ("fixture-extra-metadata", "fixture-private-repository", "fixture-secret-token", "restrictedContributionsCount"):
        assert value not in serialized


def test_fetch_uses_native_default_window_and_minimal_query():
    class Client:
        def graphql(self, query, variables):
            assert query == QUERY
            assert variables == {"login": "fixture-user"}
            assert "contributionCalendar" in query and "contributionLevel" in query
            for forbidden in ("email", "repository", "commitContributions", "viewer"):
                assert forbidden not in query
            return api_response(), {}
    result = fetch_calendar({"username": "fixture-user", "analytics": {"public_only": True}}, client=Client())
    assert result["total_contributions"] == 7
    assert result["fetched_at"].endswith("+00:00")


class Response(io.BytesIO):
    headers = {}

    def geturl(self):
        return "https://api.github.com/graphql"


def test_graphql_posts_to_fixed_origin_and_keeps_token_out_of_body():
    calls = []
    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            return Response(json.dumps(api_response()).encode())
    result, _ = GitHubClient("fixture-secret", opener=Opener()).graphql(QUERY, {"login": "fixture-user"})
    request = calls[0]
    assert request.full_url == "https://api.github.com/graphql"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer fixture-secret"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {"query": QUERY, "variables": {"login": "fixture-user"}}
    assert "fixture-secret" not in request.full_url + request.data.decode() + json.dumps(result)


def test_graphql_without_token_fails_before_networking():
    class Opener:
        def open(self, *args, **kwargs):
            pytest.fail("No unauthenticated GraphQL request should be made")
    with pytest.raises(DataError, match="GITHUB_TOKEN"):
        GitHubClient(opener=Opener()).graphql(QUERY, {"login": "fixture-user"})


def test_graphql_http_errors_do_not_echo_secret_or_response_body():
    class Opener:
        def open(self, *args, **kwargs):
            raise HTTPError("https://api.github.com/graphql", 403, "fixture-secret", {}, io.BytesIO(b"fixture-private-response"))
    with pytest.raises(DataError) as exc:
        GitHubClient("fixture-secret", opener=Opener(), retries=0).graphql(QUERY, {"login": "fixture-user"})
    assert "fixture-secret" not in str(exc.value)
    assert "fixture-private-response" not in str(exc.value)


def test_graphql_redirect_never_forwards_authorization_to_another_origin():
    request = Request("https://api.github.com/graphql", data=b"{}", headers={"Authorization": "Bearer fixture-secret"})
    with pytest.raises(DataError):
        SameHostRedirect().redirect_request(request, None, 302, "", {}, "https://outside.invalid/collect")
