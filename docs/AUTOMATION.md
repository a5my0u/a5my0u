# Public analytics and contribution calendar updates

## Exact data scope

Section 05 and section 06 have independent data scopes. The section 05 KPI and
language logic in `fetch_github_data.py` continues to use GitHub REST public
endpoints and API version `2026-03-10`; it does not use authenticated-user
repository lists. Section 06 uses the native GraphQL contribution calendar.

| Metric | Definition |
| --- | --- |
| Commits | Unique SHA values authored by this account on default branches of owned public, non-fork, non-archived repositories, excluding the profile repository. The UTC Git committer date defines the window. |
| Pull requests | Public PRs opened by this account during the window, across public repositories; profile repository excluded. Reviews/comments are excluded. |
| Issues | Public issues opened by this account during the window, across public repositories; PRs and profile repository excluded. |
| Stars | Current total stars on the included owned public repositories; a lifetime stock, not yearly activity. |
| Languages | Sum of GitHub language-byte totals on those repositories. Notebook/generated code can dominate; configurable exclusions apply. |
| Contribution Activity cells | `user.contributionsCollection.contributionCalendar.weeks.contributionDays`: GitHub's daily `contributionCount` and `contributionLevel`, independently of the KPI filters. |
| Contribution Activity total | The same calendar's `totalContributions`, validated against the sum of every returned daily count. |

The KPI window is 365 inclusive UTC calendar dates ending on the printed as-of
date. The calendar displays its exact first and last returned dates, including
the first partial week in GitHub's native year view, and retains the API's
collection timestamps. It is not truncated to the KPI window. Neither window
turns the current partial day into a completed day.
Language shares show the top five languages plus Other when needed; deterministic
largest-remainder rounding makes the displayed one-decimal percentages sum to
100.0%. An empty successful language response means no measured code, while a
failed request never becomes an empty response or zero metric.

Relevant official API references: [commits](https://docs.github.com/en/rest/commits/commits),
[repositories and languages](https://docs.github.com/en/rest/repos/repos),
[search](https://docs.github.com/en/rest/search/search),
[GraphQL user contributions](https://docs.github.com/en/graphql/reference/users),
and [GitHub's contribution rules](https://docs.github.com/en/account-and-profile/reference/profile-contributions-reference).

## Native calendar and public verification

`fetch_contribution_calendar.py` queries `contributionsCollection` for the
configured account. GitHub determines the contribution categories and dates;
the renderer does not reconstruct them from REST commits, PRs, and issues.
Profile-repository contributions are therefore included when GitHub counts them,
even though section 05 continues to exclude that repository.

The calendar query also checks `restrictedContributionsCount`. Any nonzero,
missing, or invalid restricted count fails the update: private activity is not
subtracted from totals or guessed into daily cells. No repository names, content,
commit details, or other private metadata are requested by this query. Only
validated public dates, counts, native intensity levels, totals, source, and
collection/fetch timestamps are retained in the calendar snapshot.

Before publication, `verify_contribution_calendar.py` separately fetches
GitHub's current anonymous public rolling-year calendar HTML. No date query
parameters are sent because GitHub can interpret them as a calendar-year
selection. This request sends neither authorization nor cookies. It requires
the returned start/end dates to match the GraphQL snapshot exactly, then checks
date coverage, every daily count, and the total. Historical `--as-of` snapshots
that differ from the current public rolling period cannot pass this check. The HTML
is an independent comparison source, never a fallback dataset. A missing page,
changed HTML structure, or mismatch stops publication and leaves the previous
published assets in place. A new contribution appearing between requests can
also stop that run; a later successful update resolves the snapshot difference.

## Fetch and failure behavior

- List endpoints paginate. Search intervals exceeding the 1,000-item cap are
  split by date; an unsplittable day fails rather than silently undercounting.
- Timeouts, rate limits and temporary errors have bounded retries. A long rate
  reset fails safely instead of waiting indefinitely. Auth failures are errors.
- Public repository metadata and matching authors are checked before counting.
- Missing fields, duplicate results, incomplete searches, GraphQL errors or
  partial responses, inconsistent calendar totals, and malformed SVGs fail the
  update. Missing numbers are never converted to zero.
- All output is generated and validated before replacing files. Local I/O errors
  trigger rollback; remote publication is a separate single-reference update.
- First-time failures create only explicit, nonnumeric local placeholders for
  missing SVGs. The command still fails, so placeholders are not published.
- Known-good assets are retained after failure. The live README remains pointed
  at the last successful assets-branch commit.

## Publication

`publish_generated.py` validates only unless explicitly passed `--publish`.
The workflow is the intended caller after tests, data validation, and the
anonymous public-calendar comparison have succeeded. It writes only
the seven named generated files to `profile-assets`, using the Actions bot
identity. It preserves the branch's other files and commits only if its tree
changes. A non-forced push updates a single reference; a competing branch
advance is rejected rather than overwritten. Workflow concurrency prevents
overlapping scheduled/manual jobs in this repository.

Bot commits are outside the default branch and use the bot identity. The entire
profile repository remains excluded from section 05's KPI and language scope.
Section 06 follows GitHub's own contribution attribution, including profile
activity when applicable. Snapshot dates and calendar fetch timestamps can
change between runs; identical generated file sets cause no extra commit.

The only credential is the repository-scoped, short-lived Actions
`GITHUB_TOKEN`; no personal access token or extra secret is required. The
workflow defaults to `contents: read` and grants its update job `contents: write`
for the generated-branch publication. No additional account or private-repository
permissions are requested. Tokens are environment values, used for
`api.github.com` requests and a GitHub-specific Git HTTP header. They are not put
in URLs or persisted in the repository. Error messages intentionally omit raw
remote responses and Git stderr, which could contain authentication context.

## Snake decision

The original Python SVG renderer consumes the separate native calendar in the
public snapshot. No Platane code, action, or dependency is included. Real dates
retain their calendar positions, and GitHub's five contribution levels map to
the existing charcoal/emerald palette without recalculating relative intensity.

The yellow `#FBBF24` snake remains a decorative outline with a transparent fill.
It never clears or recolors a data cell. The legend distinguishes the contribution
intensity scale from the gold decoration; the footer says “contributions”, not
“events”. A zero-total calendar has no moving snake. Reduced motion also hides
the snake while preserving every real date and count. Desktop and mobile use
the same validated data and retain their existing layouts.

## Actions supply chain

Official action revisions were pinned during implementation:

- `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1` (v7.0.1, MIT)
- `actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` (v7.1.0, MIT)

The workflow runs on `workflow_dispatch` and a daily `0 23 * * *` UTC schedule
(08:00 JST the following day). GitHub scheduling is best-effort and can be late.
Tests run before API acquisition; the public-calendar comparison runs before
publication. Failure in either prevents the publish step.

Static header/logo assets are not rebuilt by the daily job. No third-party stats
image service, private API data, 3D library, or extra secret is required. Real
Actions execution, publication, and GitHub image rendering for the revised
calendar must be recorded separately from local tests; this design document does
not claim that a new production run has succeeded.
