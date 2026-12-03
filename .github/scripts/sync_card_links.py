"""Update only the five known profile-card URLs to an immutable source commit."""
import re
import sys
from pathlib import Path

commit = sys.argv[1]
if not re.fullmatch(r"[0-9a-f]{40}", commit):
    raise SystemExit("Invalid source commit")
path = Path("README.md")
original = path.read_text(encoding="utf-8")
pattern = re.compile(r"(https://raw\.githubusercontent\.com/stefanobang/stefanobang123/)(?:master|[0-9a-f]{40})(/profile-summary-card-output/nord_bright/(?:0-profile-details|1-languages-by-code|2-repository-overview|3-authored-stats|4-authored-monthly-activity)\.svg)(?:\?[^)\s]*)?")
updated, count = pattern.subn(lambda m: m.group(1) + commit + m.group(2), original)
if count != 5:
    raise SystemExit("Expected exactly five existing card URLs")
if updated != original:
    path.write_text(updated, encoding="utf-8")
print(f"Verified {count} card URLs at immutable source commit {commit}")
