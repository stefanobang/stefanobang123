"""Generate aggregate, Nord Bright profile cards using authenticated GitHub API data.

No repository names, file contents, commit messages, email addresses, or tokens
are written to the generated cards or logs.
"""
import json
import hashlib
import math
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

# SVG structure adapted from github-profile-summary-cards (MIT, Casper).
# See .github/scripts/UPSTREAM-LICENSE.txt.
NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)

def tag(name):
    return f"{{{NS}}}{name}"

API = "https://api.github.com"
KST = timezone(timedelta(hours=9))
OUT = Path("profile-summary-card-output/nord_bright")
BG, BORDER, TITLE, INK, MUTED = "#eceff4", "#e5e9f0", "#3b4252", "#2e3440", "#4c566a"
BLUE, CYAN, GRID = "#5e81ac", "#88c0d0", "#d8dee9"
COLORS = {"C#": "#178600", "Python": "#3572A5", "JavaScript": "#f1e05a",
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


# Historical public author alias, stored as a digest so no email is printed.
PUBLIC_ALIAS_HASHES = {"0690a10eaece43298cca4aae94020179dc29a0f26d7ab5365d11473ea7344552"}
# Aggregate-only snapshot independently checked on 2026-12-02.
PRIVATE_SNAPSHOT = {"commits": 104, "repos": 17, "issues": 1, "prs": 0,
                    "months": {"2026-04": 9, "2026-11": 3, "2026-12": 2},
                    "date": "2026-12-02"}


def is_owner_commit(commit, owner, alias_hashes):
    author = commit.get("author")
    if author:
        return author.get("login", "").casefold() == owner.casefold()
    identity = commit.get("commit", {}).get("author") or {}
    email = (identity.get("email") or "").strip().casefold()
    return bool(email) and hashlib.sha256(email.encode()).hexdigest() in alias_hashes


def scan_commits(repos, token, owner, alias_hashes, seen=None):
    seen = set() if seen is None else seen
    months = Counter()
    contributing = 0
    total = 0
    for repo in repos:
        path = "/repos/" + "/".join(quote(part, safe="") for part in repo["full_name"].split("/")) + "/commits"
        try:
            commits = pages(path, token, {"sha": repo["default_branch"]})
        except RuntimeError as exc:
            if str(exc) == "GitHub API request failed: HTTP 409":
                continue
            raise
        matched = False
        for commit in commits:
            if not is_owner_commit(commit, owner, alias_hashes):
                continue
            matched = True
            sha = commit["sha"]
            if sha in seen:
                continue
            seen.add(sha)
            stamp = datetime.fromisoformat(commit["commit"]["author"]["date"].replace("Z", "+00:00")).astimezone(KST)
            months[stamp.strftime("%Y-%m")] += 1
            total += 1
        contributing += int(matched)
    return {"commits": total, "repos": contributing, "months": months}, seen


def authored_count(owner, token, kind, visibility):
    q = f"author:{owner} is:{kind} is:{visibility}"
    response = api("/search/issues?" + urlencode({"q":q, "per_page":1}), token)
    if response.get("incomplete_results") or type(response.get("total_count")) is not int:
        raise RuntimeError("Incomplete authored issue or PR count")
    return response["total_count"]


def activity_stats(owner, token, owned, now):
    alias_hashes = set(PUBLIC_ALIAS_HASHES)
    for email in os.environ.get("COMMIT_AUTHOR_EMAILS", "").replace(",", "\n").splitlines():
        if email.strip():
            alias_hashes.add(hashlib.sha256(email.strip().casefold().encode()).hexdigest())
    public_repos = [r for r in owned.values() if not r["private"]]
    public, seen = scan_commits(public_repos, token, owner, alias_hashes)
    public["issues"] = authored_count(owner, token, "issue", "public")
    public["prs"] = authored_count(owner, token, "pr", "public")
    private_token = os.environ.get("PRIVATE_STATS_TOKEN", "")
    if private_token:
        if api("/user", private_token).get("login","").casefold() != owner.casefold():
            raise RuntimeError("Private statistics token owner mismatch")
        repos = pages("/user/repos", private_token, {"affiliation":"owner","visibility":"private"})
        repos = [r for r in repos if r["private"] and r["owner"]["login"].casefold()==owner.casefold()]
        if len(repos) < PRIVATE_SNAPSHOT["repos"]:
            raise RuntimeError("Private statistics token does not cover all previously observed repositories")
        private, _ = scan_commits(repos, private_token, owner, alias_hashes, seen)
        private["issues"] = authored_count(owner, private_token, "issue", "private")
        private["prs"] = authored_count(owner, private_token, "pr", "private")
        snapshot = None
    else:
        private = PRIVATE_SNAPSHOT
        snapshot = private["date"]
    totals = {key: public[key] + private[key] for key in ("commits","repos","issues","prs")}
    months = Counter(public["months"])
    months.update(private["months"])
    starts = [month_start(now, i) for i in range(-11, 1)]
    labels = [start.strftime("%y/%m") for start in starts]
    values = [months[start.strftime("%Y-%m")] for start in starts]
    print(f"Authored public: commits={public['commits']}, repos={public['repos']}, issues={public['issues']}, prs={public['prs']}")
    print(f"Authored private aggregate: commits={private['commits']}, repos={private['repos']}, issues={private['issues']}, prs={private['prs']}, snapshot={snapshot or 'live'}")
    print(f"Authored total: commits={totals['commits']}, repos={totals['repos']}, issues={totals['issues']}, prs={totals['prs']}")
    if sum(values) > totals["commits"]:
        raise RuntimeError("Monthly total exceeds lifetime authored commits")
    return totals, labels, values, snapshot


def elem(parent, name, attrs=None, text=None):
    child = ET.SubElement(parent, tag(name), {k: str(v) for k, v in (attrs or {}).items()})
    if text is not None:
        child.text = str(text)
    return child


def native_card(filename, title):
    # Reuse the actual Nord Bright card generated by the upstream action.
    root = ET.parse(OUT / filename).getroot()
    frame = root.find(tag("g"))
    if frame is None or frame.attrib.get("class") != "gpsc-root":
        raise RuntimeError("Upstream SVG structure changed")
    heading = frame.find(tag("text"))
    heading.text = title
    body = next(child for child in frame if child.tag == tag("g"))
    return root, frame, body


def footer(frame, label):
    elem(frame, "text", {"x": 170, "y": 191, "text-anchor": "middle",
                         "style": f"fill: {INK}; font-size: 10px;"}, label)


def svg_text(root):
    return ET.tostring(root, encoding="unicode") + "\n"


def arc_path(start, end):
    def point(radius, angle):
        return f"{radius * math.sin(angle):.8f},{-radius * math.cos(angle):.8f}"
    if end - start >= 2 * math.pi - 1e-9:
        return ("M0,-60A60,60,0,1,1,0,60A60,60,0,1,1,0,-60"
                "M0,-35A35,35,0,1,0,0,35A35,35,0,1,0,0,-35Z")
    large = int(end - start > math.pi)
    return (f"M{point(60,start)}A60,60,0,{large},1,{point(60,end)}"
            f"L{point(35,end)}A35,35,0,{large},0,{point(35,start)}Z")


def language_card(counts, repo_count):
    root, frame, body = native_card("1-repos-per-language.svg", "Languages by Code")
    for child in list(body):
        body.remove(child)
    total = sum(counts.values())
    if not total:
        elem(body, "text", {"x":170,"y":65,"text-anchor":"middle",
                            "style":f"fill: {INK}; font-size: 14px;"}, "No language data")
    else:
        ranked = sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
        shown = ranked[:5] if len(ranked) <= 5 else ranked[:4] + [("Other", sum(n for _, n in ranked[4:]))]
        panel = elem(body, "g", {"transform": "translate(40,0)"})
        pie = elem(body, "g", {"transform": "translate( 230, 80 )"})
        offset = 0.0
        for i, (name, amount) in enumerate(shown):
            color = COLORS.get(name, PALETTE[i % len(PALETTE)])
            pct = 100 * amount / total
            y = 18 + i * 25.2
            elem(panel, "rect", {"y":y,"width":14,"height":14,"class":"gpsc-item",
                                "style":f"--gpsc-i: {i}; stroke-width: 1px;",
                                "fill":color,"stroke":BG})
            label = elem(panel, "text", {"x":16.8,"y":y+12,"class":"gpsc-item",
                       "style":f"--gpsc-i: {i}; fill: {INK}; font-size: 14px;"}, name)
            elem(label, "title", text=f"{name}: {pct:.1f}%")
            group = elem(pie, "g", {"class":"arc","style":f"--gpsc-i: {i};"})
            end = offset + 2 * math.pi * amount / total
            path = elem(group, "path", {"d":arc_path(offset,end),"stroke":BG,
                         "style":f"fill: {color}; stroke-width: 2px;"})
            elem(path, "title", text=f"{name}: {pct:.1f}%")
            offset = end
    footer(frame, "Public code bytes · excludes notebooks")
    return svg_text(root)


def profile_card(public):
    root = ET.parse(OUT / "0-profile-details.svg").getroot()
    contributions = [t for t in root.iter(tag("text")) if (t.text or "").endswith(" Contributions on GitHub")]
    repositories = [t for t in root.iter(tag("text")) if (t.text or "").endswith(" Public Repos")]
    if len(contributions) != 1 or len(repositories) != 1:
        raise RuntimeError("Upstream profile labels changed")
    contributions[0].text = contributions[0].text.replace(" Contributions on GitHub", " GitHub Contributions")
    repositories[0].text = f"{public} Public Repos"
    return svg_text(root)


def repository_card(public, private, snapshot_date, public_forks, updated_at):
    root, frame, body = native_card("3-stats.svg", "Repository Overview")
    panel = body.find(tag("g"))
    if panel is None:
        raise RuntimeError("Upstream stats layout changed")
    # Reuse native icons, row spacing, typography and GitHub logo.
    rows = [("Total Repos:", public + private), ("Public Repos:", public),
            ("Private Repos:", private), ("Public Forks:", public_forks)]
    icons = panel.findall(tag("g"))
    labels = [x for x in panel.findall(tag("text")) if x.get("x") == "21"]
    values = [x for x in panel.findall(tag("text")) if x.get("x") == "130"]
    if min(len(icons),len(labels),len(values)) < len(rows):
        raise RuntimeError("Upstream stats rows changed")
    for i, (label, value) in enumerate(rows):
        labels[i].text = label
        values[i].text = str(value)
        values[i].set("x", "140")
    for seq in (icons,labels,values):
        for child in seq[len(rows):]:
            panel.remove(child)
    if snapshot_date:
        elem(frame, "text", {"x": 170, "y": 179, "text-anchor": "middle",
                             "style": f"fill: {INK}; font-size: 9px;"},
             f"Private snapshot: {snapshot_date}")
    footer(frame, "Last updated: " + updated_at.strftime("%Y-%m-%d %H:%M KST"))
    return svg_text(root)


def stats_card(totals, snapshot):
    root, frame, body = native_card("3-stats.svg", "Stats")
    panel = body.find(tag("g"))
    labels = [x for x in panel.findall(tag("text")) if x.get("x") == "21"]
    values = [x for x in panel.findall(tag("text")) if x.get("x") == "130"]
    if len(labels) != 5 or len(values) != 5:
        raise RuntimeError("Upstream stats layout changed")
    rows = [(1, "Total Commits:", totals["commits"]),
            (2, "Total PRs:", totals["prs"]),
            (3, "Total Issues:", totals["issues"]),
            (4, "Commit Repos:", totals["repos"])]
    for i, label, value in rows:
        labels[i].text = label
        values[i].text = str(value)
    footer(frame, "Owned branches · private snapshot " + snapshot if snapshot else "Owned default branches · matched authors")
    return svg_text(root)


def monthly_card(labels, values, snapshot):
    root, frame, body = native_card("4-productive-time.svg", "Monthly Commit Activity")
    plot = body.find(tag("g"))
    if plot is None:
        raise RuntimeError("Upstream chart layout changed")
    for child in list(plot):
        plot.remove(child)
    step = max(1, math.ceil(max(values) / 4))
    top = step * 4
    xaxis = elem(plot,"g",{"color":INK,"transform":"translate(0,100)","fill":"none",
                            "font-size":10,"font-family":"sans-serif","text-anchor":"middle"})
    elem(xaxis,"path",{"class":"domain","stroke":"currentColor","d":"M0,0.5H280.5"})
    yaxis = elem(plot,"g",{"color":INK,"fill":"none","font-size":10,
                            "font-family":"sans-serif","text-anchor":"end"})
    elem(yaxis,"path",{"class":"domain","stroke":"currentColor","d":"M-6,100.5H0.5V0.5H-6"})
    for tick in range(0,top+1,step):
        group = elem(yaxis,"g",{"class":"tick","transform":f"translate(0,{100.5-tick/top*100})"})
        elem(group,"line",{"stroke":"currentColor","x2":-6})
        elem(group,"text",{"fill":"currentColor","x":-9,"dy":"0.32em"},tick)
    for i,(label,value) in enumerate(zip(labels,values)):
        center = (i + 0.5)*280/12
        h = value/top*100
        bar = elem(plot,"rect",{"class":"bar","style":f"--gpsc-i: {i};","fill":CYAN,
                                 "x":center-8.5,"y":100-h,"width":17,"height":h})
        elem(bar,"title",text=f"{label}: {value} commits")
        if i % 2 == 0 or i == 11:
            group = elem(xaxis,"g",{"class":"tick","transform":f"translate({center},0)"})
            elem(group,"line",{"stroke":"currentColor","y2":6})
            elem(group,"text",{"fill":"currentColor","y":9,"dy":"0.71em"},label)
    elem(plot,"text",{"x":280,"y":130,"text-anchor":"end",
                       "style":f"fill: {INK}; font-size: 10px;"}, "12 months · KST · private snapshot" if snapshot else "12 months · KST")
    return svg_text(root)


def private_count(owner, token, visible_private):
    # A separate fine-grained metadata-only token is preferred. Do not send
    # private repository names to the language endpoint or publish any details.
    count_token = os.environ.get("REPO_COUNT_TOKEN", "")
    if count_token:
        if api("/user",count_token).get("login","").casefold() != owner.casefold():
            raise RuntimeError("Repository count token owner mismatch")
        rows = pages("/user/repos",count_token,{"affiliation":"owner","visibility":"private"})
        count = len({r["id"] for r in rows if r["private"] and r["owner"]["login"].casefold()==owner.casefold()})
        if count < visible_private:
            raise RuntimeError("Repository count token has incomplete coverage")
        return count, None
    # Last independently verified count from the connected GitHub account.
    # Keep the date visible until a metadata-only token is configured.
    if visible_private > 17:
        return visible_private, None
    return 17, "2026-12-02"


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
    public_forks = sum(r["fork"] and not r["private"] for r in owned.values())
    private_total, snapshot_date = private_count(owner, token, private)
    excluded = {owner.casefold(), (owner + "123").casefold()}
    code_repos = [r for r in owned.values() if not r["private"] and not r["fork"] and r["name"].casefold() not in excluded]
    counts = Counter()
    for repo in code_repos:
        path = "/repos/" + "/".join(quote(part, safe="") for part in repo["full_name"].split("/")) + "/languages"
        data = api(path, token)
        if not isinstance(data, dict) or any(type(n) is not int or n < 0 for n in data.values()):
            raise RuntimeError("Invalid GitHub language byte response")
        counts.update({name: n for name, n in data.items() if name != "Jupyter Notebook" and n > 0})
    totals, labels, monthly, stats_snapshot = activity_stats(owner, token, owned, datetime.now(KST))
    updated_at = datetime.now(KST)
    OUT.mkdir(parents=True, exist_ok=True)
    cards = {
        "0-profile-details.svg": profile_card(public),
        "1-languages-by-code.svg": language_card(counts, len(code_repos)),
        "2-repository-overview.svg": repository_card(public, private_total, snapshot_date, public_forks, updated_at),
        "3-stats.svg": stats_card(totals, stats_snapshot),
        "4-monthly-commit-activity.svg": monthly_card(labels, monthly, stats_snapshot),
    }
    # Dedicated public filenames avoid stale upstream card images in GitHub Camo.
    cards["3-authored-stats.svg"] = cards["3-stats.svg"]
    cards["4-authored-monthly-activity.svg"] = cards["4-monthly-commit-activity.svg"]
    for name, svg in cards.items():
        root = ET.fromstring(svg)
        expected = "0 0 700 200" if name == "0-profile-details.svg" else "0 0 340 200"
        if root.attrib.get("viewBox") != expected:
            raise RuntimeError("Invalid SVG card dimensions")
        css = "".join(t.text or "" for t in root.iter(tag("style")))
        if "animation:gpsc-fade 1.2s" not in css or "prefers-reduced-motion" not in css:
            raise RuntimeError("Expected Nord Bright Load animation is missing")
        (OUT / name).write_text(svg, encoding="utf-8")
    print(f"Repository counts: public={public}, private={private_total}, snapshot={snapshot_date or 'live'}")
    print(f"Language coverage: repositories={len(code_repos)}, languages={len(counts)}, bytes={sum(counts.values())}")
    print("Monthly commit counts (KST): " + ", ".join(f"{m}={n}" for m, n in zip(labels, monthly)))
    print(f"Verified {len(cards)} aggregate SVG cards; monthly total={sum(monthly)}")


if __name__ == "__main__":
    main()
