"""Read GitHub's native calendar; never reconstruct it from REST events.

Run with the repository-scoped Actions GITHUB_TOKEN, never a personal token
with access to private repositories. Restricted aggregates fail closed. Only
date/count/level and collection bounds survive normalization.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
import re

try:
    from .fetch_github_data import DataError, GitHubClient, integer
except ImportError:
    from fetch_github_data import DataError, GitHubClient, integer

LEVELS = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")
QUERY = """query ProfileCalendar($login: String!, $from: DateTime, $to: DateTime) {
  user(login: $login) {
    login
    contributionsCollection(from: $from, to: $to) {
      startedAt endedAt restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount contributionLevel } }
      }
    }
  }
}"""


def validate_calendar(calendar):
    if not isinstance(calendar, dict) or calendar.get("public_only") is not True:
        raise ValueError("Calendar must be explicitly public-only")
    if calendar.get("source") != "GitHub GraphQL contributionCalendar":
        raise ValueError("A native GraphQL calendar is required")
    start, end = date.fromisoformat(calendar["start_date"]), date.fromisoformat(calendar["end_date"])
    length = (end - start).days + 1
    # GitHub includes the first partial calendar week in its native year view.
    if not 1 <= length <= 372:
        raise ValueError("Invalid calendar interval")
    values = {}
    for item in calendar["days"]:
        day = date.fromisoformat(item["date"])
        count = item["count"]
        if type(count) is not int or count < 0:
            raise ValueError("Invalid daily contribution count")
        if item.get("level") not in LEVELS or (count == 0) != (item["level"] == "NONE"):
            raise ValueError("Invalid contribution level")
        if day in values or not start <= day <= end:
            raise ValueError("Duplicate or out-of-range contribution day")
        values[day] = count
    expected = [start + timedelta(days=i) for i in range(length)]
    if set(values) != set(expected):
        raise ValueError("Missing contribution days must not become zero")
    total = calendar.get("total_contributions")
    if type(total) is not int or total < 0 or total != sum(values.values()):
        raise ValueError("Calendar total does not equal daily contributions")
    collection_start = datetime.fromisoformat(calendar["collection_started_at"].replace("Z", "+00:00"))
    collection_end = datetime.fromisoformat(calendar["collection_ended_at"].replace("Z", "+00:00"))
    if not collection_start.tzinfo or not collection_end.tzinfo or collection_start > collection_end:
        raise ValueError("Invalid collection timestamps")
    if not (0 <= (collection_start.date() - start).days <= 6 and end == collection_end.date()):
        raise ValueError("Calendar dates do not match collection bounds")
    return [(day, values[day]) for day in expected]


def normalize(payload, username):
    if not isinstance(payload, dict) or payload.get("errors"):
        raise DataError("GraphQL returned errors; previous assets retained")
    try:
        user = payload["data"]["user"]
        if user["login"].casefold() != username.casefold():
            raise ValueError("Unexpected calendar account")
        collection = user["contributionsCollection"]
        if integer(collection["restrictedContributionsCount"], "restricted count") != 0:
            raise DataError("Restricted calendar aggregates are not publishable")
        native = collection["contributionCalendar"]
        days = sorted(({"date": d["date"], "count": d["contributionCount"], "level": d["contributionLevel"]}
                       for week in native["weeks"] for d in week["contributionDays"]), key=lambda d: d["date"])
        result = {"source": "GitHub GraphQL contributionCalendar", "public_only": True,
                  "collection_started_at": collection["startedAt"], "collection_ended_at": collection["endedAt"],
                  "start_date": days[0]["date"], "end_date": days[-1]["date"],
                  "total_contributions": native["totalContributions"], "days": days}
        validate_calendar(result)
        return result
    except (KeyError, TypeError, IndexError, ValueError, AttributeError):
        raise DataError("Incomplete or inconsistent GraphQL calendar; previous assets retained") from None


def fetch_calendar(config, client=None, as_of=None):
    username = config["username"]
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", username):
        raise DataError("Invalid GitHub username")
    if config["analytics"].get("public_only") is not True:
        raise DataError("Only public calendars are supported")
    options = config["analytics"]
    client = client or GitHubClient(os.environ.get("GITHUB_TOKEN"), options.get("timeout_seconds", 20), options.get("max_retries", 3))
    variables = {"login": username}
    if as_of:
        end = date.fromisoformat(str(as_of)[:10])
        start = end - timedelta(days=364)
        variables.update({"from": start.isoformat() + "T00:00:00Z", "to": end.isoformat() + "T23:59:59Z"})
    payload, _ = client.graphql(QUERY, variables)
    result = normalize(payload, username)
    result["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result
