#!/usr/bin/env python3
"""What changed upstream between two versions, and who reviews the update:
the part the update bots of two repositories share.

Change this file in both:

    freva-service-config   .github/workflows/.changelog.py
    dkrz-deployments       .github/scripts/changelog.py

    changelog.py show NAME OLD NEW       print the notes (to try a source out)
    changelog.py whats-new SERVICE       bumps on stdin, as .find-updates.py
                                         prints them: put an entry for each
                                         into SERVICE/WHATS_NEW.md and print
                                         the section for the pull request
    changelog.py reviewers SERVICE       whom to ask for a review
    changelog.py check                   is the configuration valid, and is
                                         anything missing?

The configuration is services.yml where there is one (dkrz-deployments), with
the keys of a service in its entry. Otherwise (freva-service-config) it is
config.yaml in the top directory for the maintainers and config.yaml in each
service's directory for the rest:

    maintainers: [octocat]             asked about every service

    reviewers: [hubot]                 asked about this service, too
    changelog:                         where release notes come from, by
      docker.io/litellm/litellm:       package or image
        github: BerriAI/litellm

People are GitHub user names with access to the repository. A changelog
source counts for the whole repository, so an image that two services use
needs one only once. Its keys:

    github     owner/repo: the notes of its GitHub releases
    file       a plain changelog file (Markdown, reST or text, not HTML) with
               a heading per version; used for the versions without a release
    prereleases  true if that file lists changes under the release
               candidates only (Zabbix); they then count to the release
    url        a page for people; linked, never fetched
    whats_new  owner/repo/service: an image built in that repository, whose
               dated tags (<version>-<YYYYMMDDHHMM>) lead to the commits it
               was built from; the entries added to the service's
               WHATS_NEW.md in between are the notes

file and url may contain {version}, {major}, {minor}, {patch}, {dashed}
(9-7-4) of the new version, {old} and {new} (the tags as they are) and
{old_hash} and {new_hash} (a commit hash at the end of the tags).

Nothing here stops an update: what cannot be found or fetched is said in the
notes and logged as a warning. Python 3.9 or newer; reading the configuration
needs PyYAML.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

KEYS = {"github", "file", "prereleases", "url", "whats_new"}
USER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
FILE = "WHATS_NEW.md"
HEADER = """# What's new

Version updates of this service, newest first. The update bot adds an entry
for every bump. Add one by hand for other changes that matter to whoever runs
the image: a heading `## YYYY-MM-DD: what changed`, ending in `(major)` if it
needs a look before it is rolled out.
"""
KEEP_ENTRIES = 40      # in WHATS_NEW.md; older ones stay in the git history
ENTRY_BYTES = 12_000   # notes of one bump
SECTION_BYTES = 50_000  # all of them in one PR; GitHub allows 65536 characters
RELEASE_PAGES = 5      # of 100 releases each

ZWSP = "\u200b"
PRERELEASE = re.compile(r"(?i)(?:^|[^a-z])(?:rc|alpha|beta|dev|pre|nightly|snapshot|[abm]\d)")
RELEASE_TAG = re.compile(r"(?:v|release-|version-)?(\d+(?:\.\d+)*)([-.+_A-Za-z0-9]*)")
ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2}: .+)$", re.MULTILINE)
BEGIN = re.compile(r"<!-- changelog:(ok|incomplete) -->")
END = "<!-- /changelog -->"


class Unavailable(Exception):
    """The lookup failed, which says nothing about whether there are notes."""


@dataclass
class Notes:
    title: str                      # "patroni 4.1.6 → 5.0.0 (major)"
    body: str = ""                  # Markdown, safe to put into a PR
    url: str | None = None
    link: str = "Upstream changes"     # what the URL is called
    problems: list[str] = field(default_factory=list)
    failed: bool = False            # a lookup failed: worth another try


# --- versions ---------------------------------------------------------------

def numbers(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in text.split("."))


def version_in(tag: str) -> str | None:
    """The version in an image tag: alpine-7.0.33 is 7.0.33."""
    match = re.search(r"\d+(?:\.\d+)*", tag)
    return match.group() if match else None


def release_version(tag: str) -> tuple[int, ...] | None:
    """The version of a release's tag, None for prereleases and other tags."""
    match = RELEASE_TAG.fullmatch(tag)
    if match is None or PRERELEASE.search(match[2]):
        return None
    return numbers(match[1])


def between(version: tuple[int, ...], old: tuple[int, ...] | None, new: tuple[int, ...]) -> bool:
    """old < version <= new. A version of one or two numbers stands for its
    whole line, as a floating tag does: 9.3 covers 9.3.1."""
    def pad(v: tuple[int, ...]) -> tuple[int, ...]:
        return v + (0,) * (6 - len(v))

    def covers(line: tuple[int, ...]) -> bool:
        return pad(version) == pad(line) or (len(line) < 3 and version[: len(line)] == line)

    if covers(new):
        return True
    if old is None or covers(old):
        return False
    return pad(old) < pad(version) <= pad(new)


def is_major(old: str, new: str) -> bool:
    """Another first number, unless it is a year (2026.12.23)."""
    a, b = version_in(old), version_in(new)
    return a is not None and b is not None and numbers(a)[0] != numbers(b)[0] and numbers(b)[0] < 1900


def dotted(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def expand(template: str, old: str, new: str) -> str | None:
    """Fill the placeholders of a URL; None if the tags lack one of them."""
    version = version_in(new) or ""
    parts = version.split(".") + ["", "", ""]
    hashes = [re.search(r"-([0-9a-f]{7,40})$", tag) for tag in (old, new)]
    values = {
        "old": old, "new": new, "version": version, "dashed": version.replace(".", "-"),
        "major": parts[0], "minor": parts[1], "patch": parts[2],
        "old_hash": hashes[0][1] if hashes[0] else "",
        "new_hash": hashes[1][1] if hashes[1] else "",
    }
    missing = [n for n in re.findall(r"\{(\w+)\}", template) if not values.get(n)]
    if missing:
        return None
    return re.sub(r"\{(\w+)\}", lambda m: values[m[1]], template)


# --- fetching ---------------------------------------------------------------

def fetch(url: str) -> str | None:
    """The text at a URL, None if there is nothing (404)."""
    headers = {"User-Agent": "freva-update-bot"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    # The token is for the API's rate limit only and goes nowhere else.
    api = url.startswith("https://api.github.com/")
    for auth in ([token, None] if api and token else [None]):
        request = urllib.request.Request(url, headers=headers)
        if auth:
            request.add_unredirected_header("Authorization", f"Bearer {auth}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read(30_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if auth and exc.code in (401, 403):
                continue  # an organisation may refuse the token: go without
            raise Unavailable(f"{url}: HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise Unavailable(f"{url}: {getattr(exc, 'reason', exc)}") from exc
    raise Unavailable(url)


def fetch_json(url: str) -> list | dict | None:
    text = fetch(url)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError as exc:
        raise Unavailable(f"{url}: not JSON") from exc


def github_notes(
    repo: str, old: tuple[int, ...] | None, new: tuple[int, ...]
) -> dict[tuple[int, ...], str]:
    """Version to notes, "" for a release without any text."""
    found: dict[tuple[int, ...], str] = {}
    for page in range(1, RELEASE_PAGES + 1):
        releases = fetch_json(f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}")
        if releases is None:
            raise Unavailable(f"github.com/{repo} does not exist (or is private)")
        reached_old = False
        for release in releases:
            version = release_version(release["tag_name"])
            if version is None or release.get("draft") or release.get("prerelease"):
                continue
            reached_old = reached_old or version == old
            if between(version, old, new):
                text = clean_markdown(release.get("body") or "", repo)
                found[version] = found.get(version) or text
        if reached_old or len(releases) < 100:
            break
    return found


# --- changelog files --------------------------------------------------------

HEADING_VERSION = re.compile(
    r"^(?:(?:Changes|What's new|Released?|Version)\b[A-Za-z ]*|[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*)?\s*"
    r"\[?v?(\d+(?:\.\d+)+)([^\s\])]*)"
)
TEXT_HEADING = re.compile(r"^(?:Changes (?:for|in|with \w+)|Version|[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*) v?\d+(?:\.\d+)+")


def headings(lines: list[str], markdown: bool) -> list[tuple[int, int, str, int]]:
    """(line, first line after it, title, level) of every heading."""
    found = []
    fenced = False
    for i, line in enumerate(lines):
        if markdown and re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
        if fenced:
            continue
        below = lines[i + 1] if i + 1 < len(lines) else ""
        atx = re.match(r"(#{1,6})\s+(.*?)\s*#*$", line) if markdown else None
        if atx:
            found.append((i, i + 1, atx[2], len(atx[1])))
        elif re.fullmatch(r"([=\-~^])\1{2,}\s*", below) and re.match(r"[\[\w]", line):
            found.append((i, i + 2, line.strip(), "=-~^".index(below[0]) + 1))
        elif not markdown and TEXT_HEADING.match(line):
            found.append((i, i + 1, line.strip(), 2))
    return found


def file_notes(
    text: str, url: str, old: tuple[int, ...] | None, new: tuple[int, ...], prereleases: bool = False
) -> dict[tuple[int, ...], str]:
    """Version to notes from a changelog file with a heading per version."""
    path = urllib.parse.urlsplit(url).path.lower()
    markdown = path.endswith((".md", ".markdown"))
    rst = path.endswith(".rst")
    lines = text.splitlines()
    marks = headings(lines, markdown)
    versions = {start: match for start, _, title, _ in marks
                if not title.lower().endswith("release notes") and (match := HEADING_VERSION.match(title))}
    if not versions:
        return {}
    level = min(mark[3] for mark in marks if mark[0] in versions)
    marks = [mark for mark in marks if mark[3] <= level]
    repo = re.match(r"https://raw\.githubusercontent\.com/([^/]+/[^/]+)/", url)
    found: dict[tuple[int, ...], str] = {}
    for n, (start, body, _, _) in enumerate(marks):
        match = versions.get(start)
        if match is None:
            continue
        candidate = bool(PRERELEASE.search(match[2]))
        if candidate and not prereleases:
            continue
        version = numbers(match[1])
        if not between(version, old, new):
            continue
        end = marks[n + 1][0] if n + 1 < len(marks) else len(lines)
        section = "\n".join(lines[body:end])
        if rst:
            section = rst_to_markdown(section)
        if markdown or rst:
            section = clean_markdown(section, repo[1] if repo else None)
        else:
            section = clean_text(section)
        if prereleases and section:
            found[version] = "\n\n".join(filter(None, [found.get(version), section]))
        else:
            found[version] = found.get(version) or section
    return found


def rst_to_markdown(text: str) -> str:
    """The few reST constructs that read badly as Markdown."""
    out: list[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.fullmatch(r"([=\-~^])\1{2,}\s*", line) and i and lines[i - 1].strip():
            out[-1] = "# " + out[-1]
            continue
        if re.match(r"\s*\.\. _[^:]+:\s*$", line):
            continue
        line = re.sub(r"^\s*\.\. (\w+)::\s*", lambda m: f"**{m[1].capitalize()}:** ", line)
        line = re.sub(r":\w+:`([^`<]+?)(?:\s*<[^>]*>)?`", r"\1", line)
        line = re.sub(r"`([^`<]+?)\s*<(https?://[^>]+)>`__?", r"[\1](\2)", line)
        out.append(line)
    return "\n".join(out)


# --- making foreign text safe -----------------------------------------------

LIVE = re.compile(
    r"(?P<url>https?://[^\s<>)\]]+)"
    r"|(?P<mention>(?<![\w`/.])@(?=[A-Za-z0-9]))"
    r"|(?P<ref>(?<![&\w])(?:[\w.-]+/[\w.-]+)?#(?=\d))"
    r"|(?P<gh>\bGH-(?=\d))"
)


def defuse(line: str) -> str:
    """No notifications and no back-links: mentions and issue numbers become
    plain text, links to GitHub go through its redirector."""
    def replace(match: re.Match[str]) -> str:
        if match["url"]:
            return re.sub(r"^https?://(?:www\.)?github\.com/", "https://redirect.github.com/", match["url"])
        return match[0] + ZWSP

    return LIVE.sub(replace, line)


def clean_markdown(text: str, repo: str | None = None) -> str:
    """Foreign Markdown that can sit inside a PR or WHATS_NEW.md."""
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).replace("<!--", "&lt;!--")
    text = text.replace("](/", f"](https://redirect.github.com/{repo}/blob/HEAD/") if repo else text
    out: list[str] = []
    fence = None
    for line in text.splitlines():
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and (fence is None or line.strip().startswith(fence)):
            fence = mark[1] if fence is None else None
        elif fence is None:
            # Below the headings of WHATS_NEW.md ("## " starts an entry).
            line = re.sub(r"^\s{0,3}(#{1,6})(?=\s)", lambda m: "#" * min(len(m[1]) + 4, 6), line)
        out.append(defuse(line).rstrip())
    return close("\n".join(out)).strip()


def clean_text(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    # The ruler above the next version belongs to that one.
    while lines and (not lines[-1] or re.fullmatch(r"([=\-])\1{2,}", lines[-1])):
        lines.pop()
    while lines and (not lines[0] or re.fullmatch(r"([=\-])\1{2,}", lines[0])):
        lines.pop(0)
    if not lines:
        return ""
    body = "\n".join(lines).replace("~~~", "~ ~ ~")
    return f"~~~text\n{body}\n~~~"


def close(text: str) -> str:
    """Close what is still open, so the text cannot swallow what follows."""
    fence = None
    plain = []
    for line in text.splitlines():
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and (fence is None or line.strip().startswith(fence)):
            fence = mark[1] if fence is None else None
        elif fence is None:
            plain.append(line)
    if fence:
        text += f"\n{fence}"
    opened = len(re.findall(r"<details\b", "\n".join(plain), re.IGNORECASE))
    closed = len(re.findall(r"</details\s*>", "\n".join(plain), re.IGNORECASE))
    if closed > opened:
        text = re.sub(r"</?details\b[^>]*>", "", text, flags=re.IGNORECASE)
    elif opened > closed:
        text += "\n" + "\n</details>" * (opened - closed)
    return text


def clip(text: str, limit: int) -> str:
    """At most about *limit* bytes, cut at a line."""
    if len(text.encode()) <= limit:
        return text
    kept, size = [], 0
    for line in text.splitlines():
        size += len(line.encode()) + 1
        if size > limit:
            break
        kept.append(line)
    return close("\n".join(kept)) + "\n\n*Cut here, the notes are longer.*"


# --- putting it together ----------------------------------------------------

class ConfigError(Exception):
    """The configuration says something this script does not understand."""


@dataclass
class Config:
    maintainers: list[str] = field(default_factory=list)
    reviewers: dict[str, list[str]] = field(default_factory=dict)  # by service
    sources: dict[str, dict[str, str]] = field(default_factory=dict)  # by package or image

    def ask(self, *services: str) -> list[str]:
        """The maintainers, then the reviewers of the services, once each."""
        people = [*self.maintainers, *(p for s in services for p in self.reviewers.get(s, []))]
        return list({person.lower(): person for person in reversed(people)}.values())[::-1]


def people_in(value: object, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and USER.fullmatch(v) for v in value):
        raise ConfigError(f"{where}: not a list of GitHub user names (teams do not work)")
    return value


def sources_in(value: object, where: str) -> dict[str, dict[str, str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: not a mapping of names to sources")
    for name, source in value.items():
        if not isinstance(source, dict) or not source:
            raise ConfigError(f"{where}: {name}: needs one of {', '.join(sorted(KEYS))}")
        if unknown := set(source) - KEYS:
            raise ConfigError(f"{where}: {name}: unknown {', '.join(map(str, unknown))}; use {', '.join(sorted(KEYS))}")
        if not all(isinstance(v, bool if k == "prereleases" else str) for k, v in source.items()):
            raise ConfigError(f"{where}: {name}: prereleases is true or false, the others are text")
    return value


def read_config(root: pathlib.Path) -> Config:
    import yaml  # here, so that what needs no configuration needs no PyYAML

    def load(path: pathlib.Path, allowed: set[str]) -> dict:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path.relative_to(root)}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path.relative_to(root)}: not a mapping")
        if unknown := set(data) - allowed:
            raise ConfigError(f"{path.relative_to(root)}: unknown {', '.join(map(str, unknown))}")
        return data

    entries: list[tuple[str, str, dict]] = []  # service, where it is set, its keys
    if (root / "services.yml").is_file():
        top = load(root / "services.yml", {"maintainers", "services"})
        where = "services.yml"
        entries = [(e["name"], f"services.yml: {e['name']}", e) for e in top.get("services") or []]
    else:
        where = "config.yaml"
        top = load(root / where, {"maintainers"}) if (root / where).is_file() else {}
        for path in sorted(root.glob("**/requirements.txt")):
            file = path.with_name("config.yaml")
            if file.is_file() and file.parent != root:
                name = file.parent.relative_to(root).as_posix()
                entries.append((name, f"{name}/config.yaml", load(file, {"reviewers", "changelog"})))
    config = Config(people_in(top.get("maintainers"), f"{where}: maintainers"))
    for service, where, entry in entries:
        config.reviewers[service] = people_in(entry.get("reviewers"), f"{where}: reviewers")
        for name, source in sources_in(entry.get("changelog"), f"{where}: changelog").items():
            if config.sources.setdefault(name, source) != source:
                raise ConfigError(f"{where}: changelog: {name} has another source elsewhere; keep one")
    return config


def lookup(name: str, old: str, new: str, source: dict[str, str] | None) -> Notes:
    """The notes of every version after *old* up to *new*."""
    notes = Notes(f"{name} {old} → {new}" + (" (major)" if is_major(old, new) else ""))
    if not source:
        notes.problems.append(f"No changelog source configured for `{name}`.")
        return notes
    if "url" in source:
        notes.url = expand(source["url"], old, new)
    new_text, old_text = version_in(new), version_in(old)
    if new_text is None:
        notes.problems.append(f"`{new}` has no version to look up.")
        return notes
    new_v = numbers(new_text)
    old_v = numbers(old_text) if old_text else None
    found: dict[tuple[int, ...], str] = {}
    try:
        if "github" in source:
            notes.url = notes.url or f"https://github.com/{source['github']}/releases"
            found = github_notes(source["github"], old_v, new_v)
    except Unavailable as exc:
        notes.failed = True
        notes.problems.append(f"Lookup failed: {exc}")
    complete = found and all(found.values()) and any(v[: len(new_v)] == new_v for v in found)
    if "file" in source and not complete:
        try:
            url = expand(source["file"], old, new)
            text = fetch(url) if url else None
            if text is None:
                notes.problems.append(f"The changelog file {url or source['file']} does not exist.")
            else:
                notes.url = notes.url or url
                candidates = bool(source.get("prereleases"))
                for version, section in file_notes(text, url or "", old_v, new_v, candidates).items():
                    found[version] = found.get(version) or section
        except Unavailable as exc:
            notes.failed = True
            notes.problems.append(f"Lookup failed: {exc}")

    looked = "github" in source or "file" in source
    if looked and not notes.failed and not any(v[: len(new_v)] == new_v or new_v[: len(v)] == v for v in found):
        found[new_v] = ""
    if missing := [dotted(v) for v in sorted(found) if not found[v]]:
        notes.problems.append(f"No release notes found for {', '.join(missing)}.")
    if not looked and notes.url is None:
        notes.problems.append(f"No release notes: the `url` of `{name}` does not fit these tags.")
    sections = [f"#### {dotted(v)}\n\n{found[v]}" for v in sorted(found, reverse=True) if found[v]]
    notes.body = clip("\n\n".join(sections), ENTRY_BYTES)
    return notes


def built_from(repo: str, tag: str) -> str:
    """The commit a dated tag was built from: the last one on main by then."""
    match = re.search(r"-(\d{12})$", tag)
    if match is None:
        raise Unavailable(f"`{tag}` has no build date")
    at = datetime.datetime.strptime(match[1], "%Y%m%d%H%M").strftime("%Y-%m-%dT%H:%M:59Z")
    commits = fetch_json(f"https://api.github.com/repos/{repo}/commits?per_page=1&until={at}")
    if not commits:
        raise Unavailable(f"no commit of {repo} for `{tag}`")
    return str(commits[0]["sha"])


def split_entries(text: str) -> dict[str, str]:
    """Heading ("2026-12-17: patroni 4.1.6 → 5.0.0") to body."""
    parts = ENTRY.split(text)[1:]
    return {title.strip(): body.strip() for title, body in zip(parts[::2], parts[1::2])}


def built_notes(name: str, old: str, new: str, where: str) -> list[Notes]:
    """The WHATS_NEW.md entries added between two builds of our own image."""
    owner, project, service = where.split("/", 2)
    repo = f"{owner}/{project}"
    summary = Notes(
        f"{name} {old} → {new}", url=f"https://github.com/{repo}/commits/main/{service}", link="All commits"
    )
    try:
        before, after = built_from(repo, old), built_from(repo, new)
        summary.url = f"https://github.com/{repo}/compare/{before[:12]}...{after[:12]}"
        raw = f"https://raw.githubusercontent.com/{repo}/{{}}/{service}/{FILE}"
        past, now = fetch(raw.format(before)), fetch(raw.format(after))
    except Unavailable as exc:
        summary.failed = True
        summary.problems.append(f"Lookup failed: {exc}")
        return [summary]
    known = split_entries(past or "")
    entries = [Notes(title, body) for title, body in split_entries(now or "").items() if title not in known]
    if not entries:
        summary.problems.append(f"No new entry in `{service}/{FILE}`: a rebuild, or a change nobody wrote down.")
    return [*entries, summary]


def for_bump(name: str, old: str, new: str, sources: dict[str, dict[str, str]]) -> list[Notes]:
    source = sources.get(name)
    if source and "whats_new" in source:
        return built_notes(name, old, new, source["whats_new"])
    return [lookup(name, old, new, source)]


def needs_a_look(notes: list[Notes]) -> str | None:
    """Why an update of an image we build must not merge itself, or None. Its
    tag does not show a major version inside, only WHATS_NEW.md does."""
    if major := [n.title for n in notes if n.title.endswith("(major)")]:
        return "it contains a major version: " + "; ".join(major)
    if any(n.failed for n in notes):
        return "what it contains could not be looked up"
    return None


def warnings(notes: list[Notes]) -> None:
    for note in notes:
        for problem in note.problems:
            text = f"{note.title}: {problem}".replace("%", "%25").replace("\n", " ")
            print(f"::warning::{text}" if os.environ.get("GITHUB_ACTIONS") else f"⚠️  {text}", file=sys.stderr)


def section(notes: list[Notes]) -> str:
    """The part of a pull request's text, between markers that let a later
    run find and replace it."""
    state = "incomplete" if any(n.failed for n in notes) else "ok"
    out = [f"<!-- changelog:{state} -->", "### What changed upstream", ""]
    budget = SECTION_BYTES
    for note in notes:
        lines = [f"⚠️ {defuse(problem)}" for problem in note.problems]
        if note.url:
            lines.append(f"[{note.link}]({note.url})")
        if note.body and budget > 1000:
            body = clip(note.body, budget)
            budget -= len(body.encode())
            out += ["<details>", f"<summary><b>{note.title}</b></summary>", "", body, "", "</details>", ""]
        else:
            if note.body:
                lines.append("Left out here, the pull request is long enough.")
            out += [f"**{note.title}**", ""]
        out += ["  \n".join(lines), ""] if lines else []
    return "\n".join([*out, END])


def reviewers_mark(people: list[str]) -> str:
    """Whom to ask, kept in a pull request's text for the workflow that finds
    out later that it cannot merge it."""
    return f"<!-- reviewers: {' '.join(people)} -->"


def put_section(body: str, new: str) -> str:
    """A pull request's text with its changelog section replaced or added."""
    start = BEGIN.search(body)
    end = body.find(END, start.end()) if start else -1
    if start and end >= 0:
        return body[: start.start()] + new + body[end + len(END):]
    return f"{body.rstrip()}\n\n{new}\n"


def add_entries(path: pathlib.Path, notes: list[Notes], date: str) -> None:
    old = path.read_text(encoding="utf-8") if path.is_file() else HEADER
    first = ENTRY.search(old)
    head = (old[: first.start()] if first else old).rstrip()
    entries = []
    for note in notes:
        body = [note.body] if note.body else []
        body += [f"⚠️ {defuse(problem)}" for problem in note.problems]
        body += [f"[{note.link}]({note.url})"] if note.url else []
        entries.append(f"## {date}: {note.title}\n\n" + "\n\n".join(body))
    entries += [f"## {title}\n\n{body}" for title, body in split_entries(old).items()]
    path.write_text("\n\n".join([head, *entries[:KEEP_ENTRIES]]) + "\n", encoding="utf-8")


def pin_source(path: pathlib.Path, name: str) -> dict[str, str] | None:
    """The repository of a "# update: ... from github:owner/repo" comment."""
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(rf"\s*{re.escape(name)}\s*=.*#\s*update:.*\bfrom\s+github:(\S+/\S+)", line)
        if match:
            return {"github": match[1]}
    return None


def missing(root: pathlib.Path, config: Config) -> list[str]:
    """What the configuration should say but does not. Only "check" complains:
    an update never waits for it."""
    problems = []
    if not config.maintainers:
        file = "services.yml" if (root / "services.yml").is_file() else "config.yaml"
        problems.append(f"{file}: no maintainers, so nobody is asked for a review")
    if (root / "services.yml").is_file():
        return problems  # docs.py checks the entries, update-images.py --list the images
    for requirements in sorted(root.glob("**/requirements.txt")):
        directory = requirements.parent.relative_to(root).as_posix()
        if not requirements.with_name("config.yaml").is_file():
            problems.append(f"{directory}/config.yaml is missing (reviewers and changelog, see the README)")
        for file, name in updated_pins(requirements.parent):
            if name not in config.sources and pin_source(file, name) is None:
                problems.append(f"{directory}/config.yaml: no changelog source for {name}, which the bot updates")
    return problems


def updated_pins(service: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    """The pins of a service that .find-updates.py moves, by its own rules."""
    path = pathlib.Path(__file__).with_name(".find-updates.py")
    if not path.is_file():
        return []
    spec = importlib.util.spec_from_file_location("find_updates", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["find_updates"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    pins = module.read_pins(service / "requirements.txt", "conda")
    pins += module.read_pins(service / "pip-requirements.txt", "pip")
    return [(pin.file, pin.name) for pin in pins if pin.rule != "no"]


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("show", help="print the notes between two versions")
    show.add_argument("name")
    show.add_argument("old")
    show.add_argument("new")
    whats_new = commands.add_parser("whats-new", help=f"add entries to SERVICE/{FILE}")
    whats_new.add_argument("service", type=pathlib.Path)
    reviewers = commands.add_parser("reviewers", help="whom to ask for a review")
    reviewers.add_argument("service", type=pathlib.Path)
    commands.add_parser("check", help="is the configuration valid and complete?")
    args = parser.parse_args()

    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], check=False, capture_output=True, text=True
    ).stdout.strip()
    root = pathlib.Path(top or ".")
    mark = "::error::" if os.environ.get("GITHUB_ACTIONS") else "❌ "
    try:
        config = read_config(root)
    except ConfigError as exc:
        print(f"{mark}{exc}".replace("\n", " "), file=sys.stderr)
        return 1
    if args.command == "check":
        if problems := missing(root, config):
            print("\n".join(mark + problem for problem in problems), file=sys.stderr)
            return 1
        print(f"✅ {len(config.sources)} changelog sources, maintainers: {', '.join(config.maintainers) or 'nobody'}")
        return 0
    if args.command == "reviewers":
        print(" ".join(config.ask(args.service.as_posix())))
        return 0
    sources = config.sources
    if args.command == "show":
        notes = for_bump(args.name, args.old, args.new, sources)
    else:
        notes = []
        for line in sys.stdin.read().splitlines():
            if not line.strip():
                continue
            file, name, old, new = line.split("\t")
            source = sources.get(name) or pin_source(pathlib.Path(file), name)
            notes.append(lookup(name, old, new, source))
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        add_entries(args.service / FILE, notes, today)
    warnings(notes)
    print(section(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
