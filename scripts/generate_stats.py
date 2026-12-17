#!/usr/bin/env python3

# Created by weixi on 2026/08/20.

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from html import escape
from pathlib import Path


GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"


@dataclass(frozen=True)
class Stats:
    total_contributions: int
    commit_contributions: int
    stars_earned: int


def github_token() -> str:
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token

    result = subprocess.run(
        ["gh", "auth", "token"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()

    raise RuntimeError("GITHUB_TOKEN is not set and no GitHub CLI token is available")


def graphql(token: str, query: str, variables: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        GITHUB_GRAPHQL_URL,
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "weixi779-profile-stats",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL request failed ({error.code}): {detail}") from error

    if payload.get("errors"):
        messages = "; ".join(error.get("message", "Unknown error") for error in payload["errors"])
        raise RuntimeError(f"GitHub GraphQL returned errors: {messages}")

    return payload["data"]


def fetch_profile(token: str, username: str) -> tuple[list[int], int]:
    query = """
    query Profile($login: String!, $cursor: String) {
      user(login: $login) {
        contributionsCollection {
          contributionYears
        }
        repositories(
          first: 100
          after: $cursor
          ownerAffiliations: OWNER
          privacy: PUBLIC
          isFork: false
        ) {
          nodes {
            stargazerCount
          }
          pageInfo {
            hasNextPage
            endCursor
          }
        }
      }
    }
    """

    years: list[int] = []
    stars = 0
    cursor: str | None = None

    while True:
        data = graphql(token, query, {"login": username, "cursor": cursor})
        user = data.get("user")
        if not user:
            raise RuntimeError(f"GitHub user not found: {username}")

        if not years:
            years = sorted(set(user["contributionsCollection"]["contributionYears"]))

        repositories = user["repositories"]
        stars += sum(repository["stargazerCount"] for repository in repositories["nodes"])
        page_info = repositories["pageInfo"]
        if not page_info["hasNextPage"]:
            break
        cursor = page_info["endCursor"]

    return years, stars


def fetch_contributions(token: str, username: str, years: list[int], stars: int) -> Stats:
    if not years:
        return Stats(0, 0, stars)

    fields = []
    for year in years:
        fields.append(
            f"""
            year{year}: contributionsCollection(
              from: \"{year}-01-01T00:00:00Z\"
              to: \"{year}-12-31T23:59:59Z\"
            ) {{
              contributionCalendar {{
                totalContributions
              }}
              totalCommitContributions
            }}
            """
        )

    query = f"""
    query Contributions($login: String!) {{
      user(login: $login) {{
        {''.join(fields)}
      }}
    }}
    """
    data = graphql(token, query, {"login": username})
    user = data.get("user")
    if not user:
        raise RuntimeError(f"GitHub user not found: {username}")

    collections = user.values()
    return Stats(
        total_contributions=sum(item["contributionCalendar"]["totalContributions"] for item in collections),
        commit_contributions=sum(item["totalCommitContributions"] for item in collections),
        stars_earned=stars,
    )


def fetch_stats(token: str, username: str) -> Stats:
    years, stars = fetch_profile(token, username)
    return fetch_contributions(token, username, years, stars)


THEMES = {"light": "#656d76", "dark": "#9198a1"}


ICONS = {
    "activity": """
      <path d="M1 8h3l2.2-4.5 3.3 9 2.1-4.5H15"/>
    """,
    "commit": """
      <path d="M1 8h4M11 8h4"/>
      <circle cx="8" cy="8" r="3"/>
    """,
    "star": """
      <path d="m8 1.5 2 4.1 4.5.7-3.3 3.2.8 4.5-4-2.1L4 14l.8-4.5-3.3-3.2 4.5-.7Z"/>
    """,
}


def render_svg(username: str, stats: Stats, theme_name: str) -> str:
    color = THEMES[theme_name]
    metrics = [
        (4, "activity", stats.total_contributions, "Contributions"),
        (154, "commit", stats.commit_contributions, "Commits"),
        (278, "star", stats.stars_earned, "Stars"),
    ]
    cells = []
    for x, icon, value, label in metrics:
        cells.append(
            f"""  <g transform="translate({x} 6)">
    <g fill="none" stroke="{color}" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round">
      {ICONS[icon].strip()}
    </g>
    <text x="21" y="12">{value:,} {label}</text>
  </g>"""
        )

    cells_svg = "\n".join(cells)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="360" height="32"
  viewBox="0 0 360 32" role="img" aria-labelledby="title"
  fill="{color}" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="12">
  <title id="title">{escape(username)} · Lifetime GitHub contributions, commits and stars earned</title>
{cells_svg}
</svg>
"""


def write_svgs(output_directory: Path, username: str, stats: Stats) -> None:
    output_directory.mkdir(parents=True, exist_ok=True)
    for theme_name in THEMES:
        path = output_directory / f"stats-{theme_name}.svg"
        path.write_text(render_svg(username, stats, theme_name), encoding="utf-8")
        print(f"Wrote {path}")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate GitHub profile statistics SVGs")
    parser.add_argument("--username", required=True, help="GitHub username")
    parser.add_argument("--output-dir", type=Path, default=Path("profile"))
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    try:
        stats = fetch_stats(github_token(), arguments.username)
        write_svgs(arguments.output_dir, arguments.username, stats)
    except (RuntimeError, urllib.error.URLError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
