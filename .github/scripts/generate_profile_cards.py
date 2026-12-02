"""Generate aggregate, Nord Bright profile cards using authenticated GitHub API data.

No repository names, file contents, commit messages, email addresses, or tokens
are written to the generated cards or logs.
"""
import json
import math
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

API = "https://api.github.com"
KST = timezone(timedelta(hours=9))
OUT = Path("profile-summary-card-output/nord_bright")
BG, BORDER, TITLE, INK, MUTED = "#eceff4", "#e5e9f0", "#3b4252", "#2e3440", "#4c566a"
BLUE, CYAN, GRID = "#5e81ac", "#88c0d0", "#d8dee9"
COLORS = {"C#": "#178600", "Python": "#3572A5", "JavaScript": "#d9bd27",
          "TypeScript": "#3178c6", "HTML": "#e34c26", "CSS": "#563d7c",
          "C": "#555555", "C++": "#f34b7d", "Java": "#b07219",
          "Kotlin": "#a97bff", "Razor": "#512bd4", "Shell": "#89e051",
          "Solidity": "#AA6746", "Other": "#a3aab7"}
PALETTE = ["#5e81ac", "#88c0d0", "#b48ead", "#d08770", "#a3be8c", "#ebcb8b"]


def api(path, token, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(API + path, data=data, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "aggregate-profile-cards",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urlopen(request, timeout=45) as response:
            return json.load(response)
    except HTTPError as exc:
        # Do not print request URLs (they may contain private repository names).
        raise RuntimeError(f"GitHub API request failed: HTTP {exc.code}") from None


def pages(path, token, params):
    result = []
    for page in range(1, 1001):
        batch = api(path + "?" + urlencode({**params, "per_page": 100, "page": page}), token)
        if not isinstance(batch, list):
            raise RuntimeError("Unexpected repository list response")
        result.extend(batch)
        if len(batch) < 100:
            return result
    raise RuntimeError("Repository pagination limit exceeded")


def month_start(now, offset):
    index = now.year * 12 + now.month - 1 + offset
    year, month = divmod(index, 12)
    return datetime(year, month + 1, 1, tzinfo=KST)


def utc_iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def monthly_commits(owner, token, now):
    starts = [month_start(now, i) for i in range(-11, 1)]
    fields = []
    for i, start in enumerate(starts):
        end = min(now, month_start(start, 1) - timedelta(seconds=1))
        fields.append(f'm{i}: contributionsCollection(from: "{utc_iso(start)}", to: "{utc_iso(end)}") {{ totalCommitContributions }}')
    query = "query($login:String!) { user(login:$login) { " + " ".join(fields) + " } }"
    response = api("/graphql", token, {"query": query, "variables": {"login": owner}})
    if response.get("errors") or not response.get("data", {}).get("user"):
        raise RuntimeError("GitHub monthly contribution query failed")
    user = response["data"]["user"]
    values = [user[f"m{i}"]["totalCommitContributions"] for i in range(12)]
    if any(type(value) is not int or value < 0 for value in values):
        raise RuntimeError("Invalid monthly commit count")
    return [start.strftime("%y/%m") for start in starts], values


def txt(x, y, value, size=14, color=INK, anchor="start", weight="normal"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>')


def rect(x, y, w, h, color, rx=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{color}"/>'


def line(x1, y1, x2, y2, color=GRID):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1"/>'


def card(title, body, footer):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="340" height="200" viewBox="0 0 340 200" role="img">'
            f'<title>{escape(title)}</title>'
            '<style>* { font-family: "Segoe UI", Ubuntu, "Helvetica Neue", sans-serif; }</style>'
            f'<rect x="1" y="1" width="338" height="198" rx="5" fill="{BG}" stroke="{BORDER}"/>'
            + txt(30, 40, title, 22, TITLE) + "".join(body)
            + txt(170, 187, footer, 10, MUTED, "middle") + '</svg>\n')


def language_card(counts, repo_count, private_visible):
    total = sum(counts.values())
    if not total:
        return card("Languages by Code", [txt(170, 110, "No language data available", 14, MUTED, "middle")],
                    "Owned non-fork repositories · code bytes")
    ranked = sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
    shown = ranked[:5]
    if len(ranked) > 5:
        shown.append(("Other", sum(n for _, n in ranked[5:])))
    body, offset = [], 0.0
    for i, (name, amount) in enumerate(shown):
        color = COLORS.get(name, PALETTE[i % len(PALETTE)])
        pct = 100.0 * amount / total
        legend_name = name if len(name) <= 17 else name[:16] + "…"
        y = 61 + i * 18
        body.extend([rect(23, y - 11, 11, 11, color, 1), txt(39, y - 1, legend_name, 12),
                     txt(169, y - 1, f"{pct:.1f}%", 11, MUTED, "end"),
                     f'<circle cx="244" cy="110" r="48" fill="none" stroke="{color}" stroke-width="24" '
                     f'pathLength="100" stroke-dasharray="{pct:.8f} {max(0,100-pct):.8f}" '
                     f'stroke-dashoffset="{-offset:.8f}" transform="rotate(-90 244 110)"/>'])
        offset += pct
    scope = "accessible" if private_visible else "public"
    return card("Languages by Code", body, f"Code bytes · {repo_count} {scope} non-fork repos")


def repository_card(public, private, forks):
    total = public + private
    body = []
    for i, (label, value) in enumerate([("Visible Repositories", total), ("Public", public), ("Private", private if private else "Not visible"), ("Forks (included)", forks)]):
        y = 64 + i * 25
        body.extend([txt(30, y, label), txt(310, y, value, 16, TITLE, "end", "600")])
    if total:
        width = 280 * public / total
        body.extend([rect(30, 157, 280, 9, BLUE, 2), rect(30, 157, width, 9, CYAN, 2)])
    return card("Repository Overview", body, "Token-visible owned repositories only")


def monthly_card(labels, values):
    maximum = max(values)
    step = max(1, math.ceil(maximum / 4))
    top = max(4, step * 4)
    body = []
    for tick in range(0, top + 1, step):
        y = 151 - tick / top * 84
        body.extend([line(38, y, 318, y), txt(32, y + 3, tick, 10, MUTED, "end")])
    body.append(txt(310, 53, f"Total: {sum(values)}", 11, MUTED, "end"))
    for i, (label, value) in enumerate(zip(labels, values)):
        x = 43 + i * 22.8
        h = value / top * 84
        if value:
            body.extend([rect(x, 151 - h, 13, h, CYAN, 1),
                         txt(x + 6.5, 147 - h, value, 9, TITLE, "middle")])
        # Every other month, plus the current month.
        if i % 2 == 0 or i == 11:
            body.append(txt(x + 6.5, 165, label, 8, MUTED, "middle"))
    return card("Monthly Commit Activity", body, "Last 12 calendar months · KST · GitHub contributions")


def main():
    token = os.environ.get("GH_DATA_TOKEN", "")
    owner = os.environ["PROFILE_OWNER"]
    if not token:
        raise RuntimeError("Missing GitHub data token")
    if api("/user", token).get("login", "").casefold() != owner.casefold():
        raise RuntimeError("Data token must belong to the profile owner")
    repos = pages("/user/repos", token, {"affiliation": "owner", "visibility": "all"})
    # Public endpoint is authoritative for publicly visible repos; merge it
    # with the token's owned repository list to avoid fine-grained token gaps.
    public_repos = pages("/users/" + quote(owner, safe="") + "/repos", token, {"type": "owner"})
    owned = {r["id"]: r for r in repos + public_repos
             if r["owner"]["login"].casefold() == owner.casefold()}
    if not owned:
        raise RuntimeError("No owned repositories returned")
    public = sum(not r["private"] for r in owned.values())
    private = sum(r["private"] for r in owned.values())
    forks = sum(r["fork"] for r in owned.values())
    excluded = {owner.casefold(), (owner + "123").casefold()}
    code_repos = [r for r in owned.values() if not r["fork"] and r["name"].casefold() not in excluded]
    counts = Counter()
    for repo in code_repos:
        path = "/repos/" + "/".join(quote(part, safe="") for part in repo["full_name"].split("/")) + "/languages"
        data = api(path, token)
        if not isinstance(data, dict) or any(type(n) is not int or n < 0 for n in data.values()):
            raise RuntimeError("Invalid GitHub language byte response")
        counts.update(data)
    labels, monthly = monthly_commits(owner, token, datetime.now(KST))
    OUT.mkdir(parents=True, exist_ok=True)
    cards = {
        "1-languages-by-code.svg": language_card(counts, len(code_repos), private > 0),
        "2-repository-overview.svg": repository_card(public, private, forks),
        "4-monthly-commit-activity.svg": monthly_card(labels, monthly),
    }
    for name, svg in cards.items():
        root = ET.fromstring(svg)
        if root.attrib.get("viewBox") != "0 0 340 200":
            raise RuntimeError("Invalid SVG card dimensions")
        (OUT / name).write_text(svg, encoding="utf-8")
    print(f"Repository coverage: total={public + private}, public={public}, private={private}, forks={forks}")
    print(f"Language coverage: repositories={len(code_repos)}, languages={len(counts)}, bytes={sum(counts.values())}")
    print("Monthly commit counts (KST): " + ", ".join(f"{m}={n}" for m, n in zip(labels, monthly)))
    print(f"Verified {len(cards)} aggregate SVG cards; monthly total={sum(monthly)}")


if __name__ == "__main__":
    main()
