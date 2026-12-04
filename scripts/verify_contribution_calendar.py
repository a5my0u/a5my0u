"""Compare GraphQL calendar counts with GitHub's anonymous public calendar.

The current rolling-year HTML is an independent verification source, never a
rendering fallback. No date query parameters are sent: GitHub can reinterpret
them as a calendar-year selection. Historical snapshots fail on a period
mismatch. This request has no authentication, cookies, or private metadata.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ComparisonError(ValueError):
    """The public calendar could not be verified; do not publish new assets."""


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ComparisonError("Invalid calendar date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ComparisonError("Invalid calendar date") from None


def _dates(start, end):
    first, last = _day(start), _day(end)
    length = (last - first).days + 1
    if not 1 <= length <= 372:
        raise ComparisonError("Invalid calendar interval")
    return [(first + timedelta(days=i)).isoformat() for i in range(length)]


NUMBER = r"(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)"


class _CalendarParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells = {}
        self.tooltips = {}
        self.period = None
        self.heading = None
        self.capture = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "td" and "data-date" in attrs:
            day = attrs["data-date"]
            _day(day)
            identity = attrs.get("id")
            if not identity or identity in self.cells or day in self.cells.values():
                raise ComparisonError("Duplicate or unidentified public calendar day")
            self.cells[identity] = day
        if "js-calendar-graph" in attrs.get("class", "").split():
            if self.period is not None:
                raise ComparisonError("Multiple public calendar periods")
            values = [attrs.get("data-from", ""), attrs.get("data-to", "")]
            if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC", value) for value in values):
                raise ComparisonError("Missing public calendar period")
            self.period = tuple(value[:10] for value in values)
        if tag == "h2" and attrs.get("id") == "js-contribution-activity-description":
            if self.heading is not None or self.capture is not None:
                raise ComparisonError("Duplicate public calendar total")
            self.capture = (tag, None)
            self.text = []
        if tag == "tool-tip" and attrs.get("for", "").startswith("contribution-day-"):
            target = attrs["for"]
            if target in self.tooltips or self.capture is not None:
                raise ComparisonError("Duplicate or nested public calendar tooltip")
            self.capture = (tag, target)
            self.text = []

    def handle_data(self, data):
        if self.capture is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if self.capture is not None and self.capture[0] == tag:
            value = " ".join("".join(self.text).split())
            if tag == "h2":
                self.heading = value
            else:
                self.tooltips[self.capture[1]] = value
            self.capture = None
            self.text = []


def parse_public_calendar(html: str) -> dict:
    """Require a complete, internally consistent public contribution calendar."""
    parser = _CalendarParser()
    parser.feed(html)
    parser.close()
    if parser.capture is not None or parser.period is None or not parser.heading:
        raise ComparisonError("Incomplete public calendar HTML")
    start, end = parser.period
    expected = _dates(start, end)
    if set(parser.cells.values()) != set(expected):
        raise ComparisonError("Missing or extra public calendar dates")
    if set(parser.cells) != set(parser.tooltips):
        raise ComparisonError("Missing or extra public calendar counts")
    heading = re.fullmatch(rf"({NUMBER}) contributions?(?: .*)?", parser.heading)
    if heading is None:
        raise ComparisonError("Unrecognized public calendar total")
    total = int(heading[1].replace(",", ""))
    counts = {}
    for identity, day in parser.cells.items():
        match = re.fullmatch(rf"(No|{NUMBER}) contributions? on .+\.", parser.tooltips[identity])
        if match is None:
            raise ComparisonError("Unrecognized public calendar count")
        counts[day] = 0 if match[1] == "No" else int(match[1].replace(",", ""))
    if sum(counts.values()) != total:
        raise ComparisonError("Public calendar total differs from its daily counts")
    return {
        "start_date": start, "end_date": end, "total_contributions": total,
        "days": [{"date": day, "count": counts[day]} for day in expected],
    }


class PublicGitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc != "github.com":
            raise ComparisonError("Refusing a public calendar redirect outside GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_public_calendar(username: str, start: str, end: str, opener=None) -> str:
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", username):
        raise ComparisonError("Invalid GitHub username")
    _dates(start, end)
    # GitHub interprets explicit from/to parameters as a calendar-year selection
    # in this endpoint. Compare the current default rolling view, then require
    # its exact returned bounds to match the GraphQL snapshot.
    url = f"https://github.com/users/{username}/contributions"
    request = Request(url, headers={
        "User-Agent": "obsidian-emerald-profile-calendar-verification",
        "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9",
    })
    opener = opener or build_opener(PublicGitHubRedirect())
    try:
        with opener.open(request, timeout=25) as response:
            origin = urlsplit(response.geturl())
            if origin.scheme != "https" or origin.netloc != "github.com":
                raise ComparisonError("Unexpected public calendar origin")
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ComparisonError("Public calendar response exceeds size limit")
            return raw.decode("utf-8")
    except Exception:
        # HTTP exceptions can contain remote bodies/URLs; never expose them.
        raise ComparisonError("Public calendar fetch failed; assets retained") from None


def verify_calendar(snapshot: dict, html: str | None = None, opener=None) -> dict:
    """Compare the current public rolling view; reject historical/period mismatches."""
    calendar = snapshot.get("calendar")
    if not isinstance(calendar, dict):
        raise ComparisonError("Missing GraphQL calendar")
    start, end = calendar.get("start_date"), calendar.get("end_date")
    expected = _dates(start, end)
    total = calendar.get("total_contributions")
    if type(total) is not int or total < 0:
        raise ComparisonError("Invalid GraphQL calendar total")
    days = calendar.get("days")
    if not isinstance(days, list):
        raise ComparisonError("Missing GraphQL calendar days")
    counts = {}
    for item in days:
        if not isinstance(item, dict):
            raise ComparisonError("Invalid GraphQL calendar day")
        day, count = item.get("date"), item.get("count")
        _day(day)
        if day in counts or type(count) is not int or count < 0:
            raise ComparisonError("Invalid or duplicate GraphQL calendar count")
        counts[day] = count
    if set(counts) != set(expected) or sum(counts.values()) != total:
        raise ComparisonError("GraphQL calendar coverage or total is inconsistent")
    if html is None:
        html = fetch_public_calendar(snapshot.get("username"), start, end, opener=opener)
    public = parse_public_calendar(html)
    if (public["start_date"], public["end_date"]) != (start, end):
        raise ComparisonError("Public and GraphQL calendar periods differ")
    if public["total_contributions"] != total:
        raise ComparisonError("Public and GraphQL calendar totals differ")
    if {item["date"]: item["count"] for item in public["days"]} != counts:
        raise ComparisonError("Public and GraphQL daily contribution counts differ")
    return {"start_date": start, "end_date": end, "total_contributions": total, "days": len(expected)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("assets/generated/public-data.json"))
    args = parser.parse_args()
    try:
        result = verify_calendar(json.loads(args.snapshot.read_text(encoding="utf-8")))
    except Exception:
        print("Public calendar verification failed. No new assets should be published.")
        return 1
    print(f"Verified {result['days']} daily counts and {result['total_contributions']} contributions "
          f"against GitHub's anonymous public calendar: {result['start_date']} to {result['end_date']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
