"""Make a GitHub release descriptive: add what the merged pull requests describe.

release-please writes only one line per commit. This script keeps that list,
removes the duplicate lines that merge commits cause, and adds:

- "Upgrade notes": every "Upgrade notes" / "Breaking changes" / "Migration"
  section of the pull requests, at the top, so nobody misses them;
- "What's new": each pull request's title and description (without its
  testing/verification sections and the bot footer);
- "Dependency updates": one line per Dependabot pull request.

Running it again on the same release gives the same result.

Usage: python release_notes.py TAG [--dry-run]
Needs the gh CLI (GH_TOKEN in CI) and a clone with full history and tags.
"""

import argparse
import json
import re
import subprocess

CHANGELOG_START = "<!-- changelog -->"
CHANGELOG_END = "<!-- /changelog -->"

# Sections of a PR description that matter to reviewers, not to users.
SKIP_SECTIONS = {"testing", "test plan", "tests", "verification", "checklist"}
UPGRADE_SECTIONS = {"upgrade notes", "breaking changes", "migration"}
# A heading that only repeats the PR title.
INTRO_SECTIONS = {"what", "summary", "description"}

FOOTER = re.compile(r"^(🤖 Generated with|Co-Authored-By:)", re.IGNORECASE)
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
CONVENTIONAL = re.compile(r"^\w+(\([^)]*\))?!?:\s*")
# "* text ([abc1234](https://.../commit/...))" -> "* text"
COMMIT_LINK = re.compile(r"\s*\(\[[0-9a-f]{7,}\]\([^)]*\)\)\s*$")
# release-please's "## [0.3.0](compare link) (date)": the release title says it.
VERSION_HEADING = re.compile(r"^##? \[?\d+\.\d+\.\d+.*$")


def run(*args: str) -> str:
    result = subprocess.run(
        args, check=True, capture_output=True, text=True, encoding="utf-8"
    )
    return result.stdout


def gh_json(*args: str):
    return json.loads(run("gh", *args))


def previous_tag(tag: str) -> str | None:
    try:
        return run("git", "describe", "--tags", "--abbrev=0", f"{tag}^").strip()
    except subprocess.CalledProcessError:
        return None  # first release


def merged_prs(repo: str, tag: str, prev: str | None) -> list[dict]:
    """Pull requests merged between the previous tag and this one, oldest first."""
    rev_range = f"{prev}..{tag}" if prev else tag
    # First-parent commits are the merge/squash commits that landed on main.
    shas = run("git", "rev-list", "--first-parent", "--reverse", rev_range).split()
    prs: dict[int, dict] = {}
    for sha in shas:
        for pr in gh_json("api", f"repos/{repo}/commits/{sha}/pulls"):
            if pr.get("merged_at") and pr["number"] not in prs:
                prs[pr["number"]] = pr
    return list(prs.values())


def split_sections(body: str) -> list[tuple[str, int, list[str]]]:
    """Split markdown into (heading title, heading level, lines) outside code."""
    sections: list[tuple[str, int, list[str]]] = [("", 0, [])]
    in_code = False
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        match = None if in_code else HEADING.match(line)
        if match:
            sections.append((match.group(2), len(match.group(1)), []))
        else:
            sections[-1][2].append(line)
    return sections


def render(sections, min_level: int) -> str:
    """Join sections back, shifting headings so the top one is min_level."""
    levels = [level for _, level, _ in sections if level]
    shift = min_level - min(levels) if levels else 0
    out: list[str] = []
    for title, level, lines in sections:
        if level:
            out.append(f"{'#' * min(level + shift, 6)} {title}")
        out.extend(lines)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def describe_pr(pr: dict) -> tuple[str, str]:
    """Return (description, upgrade notes) of one PR's body."""
    lines = [ln for ln in (pr.get("body") or "").split("\n") if not FOOTER.match(ln)]
    keep, upgrade = [], []
    for i, (title, level, body) in enumerate(split_sections("\n".join(lines))):
        name = title.strip().lower().rstrip(":")
        if name in SKIP_SECTIONS:
            continue
        if name in UPGRADE_SECTIONS:
            upgrade.append(("", 0, body))
        elif i == 1 and name in INTRO_SECTIONS:
            keep.append(("", 0, body))  # drop the heading, keep the text
        else:
            keep.append((title, level, body))
    return render(keep, 4), render(upgrade, 4)


def pr_title(pr: dict) -> str:
    title = CONVENTIONAL.sub("", pr["title"]).strip()
    return title[:1].upper() + title[1:]


def changelog_part(body: str) -> str:
    """release-please's list, with the merge-commit duplicates removed."""
    if CHANGELOG_START in body and CHANGELOG_END in body:
        body = body.split(CHANGELOG_START, 1)[1].split(CHANGELOG_END, 1)[0]
    seen: set[str] = set()
    out: list[str] = []
    for line in body.strip().split("\n"):
        if VERSION_HEADING.match(line):
            continue
        if line.startswith("* "):
            key = COMMIT_LINK.sub("", line).lower()
            if key in seen:
                continue
            seen.add(key)
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def build_body(changelog: str, prs: list[dict], compare: str) -> str:
    features, upgrades, deps = [], [], []
    for pr in prs:
        ref = f"[#{pr['number']}]({pr['html_url']})"
        if pr["head"]["ref"].startswith("release-please--"):
            continue
        if pr["user"]["login"] == "dependabot[bot]":
            deps.append(f"- {pr_title(pr)} ({ref})")
            continue
        description, upgrade = describe_pr(pr)
        features.append(f"### {pr_title(pr)} ({ref})\n\n{description}".strip())
        if upgrade:
            upgrades.append(f"**{pr_title(pr)}** ({ref})\n\n{upgrade}")

    parts = []
    if upgrades:
        parts.append("## Upgrade notes\n\n" + "\n\n".join(upgrades))
    parts.append(f"## Changes\n\n{CHANGELOG_START}\n{changelog}\n{CHANGELOG_END}")
    if features:
        parts.append("## What's new\n\n" + "\n\n".join(features))
    if deps:
        parts.append("## Dependency updates\n\n" + "\n".join(deps))
    if compare:
        parts.append(f"**Full diff:** {compare}")
    return "\n\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("tag")
    parser.add_argument("--dry-run", action="store_true", help="print, don't edit")
    args = parser.parse_args()

    repo = gh_json("repo", "view", "--json", "nameWithOwner")["nameWithOwner"]
    release = gh_json("release", "view", args.tag, "--json", "body")
    prev = previous_tag(args.tag)
    compare = f"https://github.com/{repo}/compare/{prev}...{args.tag}" if prev else ""
    prs = merged_prs(repo, args.tag, prev)
    body = build_body(changelog_part(release["body"]), prs, compare)

    if args.dry_run:
        print(body)
    else:
        run("gh", "release", "edit", args.tag, "--notes", body)
        print(f"Updated release notes of {args.tag} (since {prev or 'the start'}).")


if __name__ == "__main__":
    main()
