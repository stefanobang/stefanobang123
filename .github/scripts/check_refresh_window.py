"""Decide whether the latest KST update window already has published cards."""
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

KST = timezone(timedelta(hours=9))
SVG = "{http://www.w3.org/2000/svg}"
CARD_DIR = Path("profile-summary-card-output/nord_bright")
FILES = ("0-profile-details.svg", "1-languages-by-code.svg",
         "2-repository-overview.svg", "3-authored-stats.svg",
         "4-authored-monthly-activity.svg")
FOOTER = re.compile(r"Last updated: (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) KST")

def latest_slot(now):
    now = now.astimezone(KST)
    morning = now.replace(hour=9, minute=7, second=0, microsecond=0)
    evening = now.replace(hour=22, minute=7, second=0, microsecond=0)
    if now >= evening:
        return evening
    if now >= morning:
        return morning
    return evening - timedelta(days=1)

def published_time(directory):
    try:
        overview = None
        for index, name in enumerate(FILES):
            root = ET.parse(directory / name).getroot()
            expected = "0 0 700 200" if index == 0 else "0 0 340 200"
            if root.tag != SVG + "svg" or root.get("viewBox") != expected:
                return None
            if index == 2:
                overview = root
        stamps = [FOOTER.fullmatch("".join(node.itertext()).strip())
                  for node in overview.iter(SVG + "text")]
        matches = [match for match in stamps if match]
        if len(matches) != 1:
            return None
        return datetime.strptime(matches[0].group(1), "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    except (OSError, ET.ParseError, ValueError):
        return None

def needs_generation(event, now, stamp):
    if event != "schedule":
        return True
    return stamp is None or not latest_slot(now) <= stamp <= now

class GuardTests(unittest.TestCase):
    def test_windows(self):
        def t(s):
            return datetime.fromisoformat(s).replace(tzinfo=KST)
        for now, stamp, expected in (
            ("2026-12-04T09:07", "2026-12-03T22:08", True),
            ("2026-12-04T10:37", "2026-12-04T09:10", False),
            ("2026-12-04T10:37", "2026-12-03T22:08", True),
            ("2026-12-04T22:07", "2026-12-04T10:38", True),
            ("2026-12-04T23:37", "2026-12-04T22:12", False),
            ("2026-12-05T00:30", "2026-12-04T23:38", False),
            ("2026-12-05T00:30", "2026-12-04T10:38", True),
            ("2026-12-04T10:37", "2026-12-04T11:00", True),
        ):
            with self.subTest(now=now, stamp=stamp):
                self.assertEqual(needs_generation("schedule", t(now), t(stamp)), expected)
        self.assertTrue(needs_generation("schedule", t("2026-12-04T10:37"), None))
        for event in ("push", "workflow_dispatch"):
            self.assertTrue(needs_generation(event, t("2026-12-04T10:37"), t("2026-12-04T09:10")))

    def test_svg(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            for index, name in enumerate(FILES):
                viewbox = "0 0 700 200" if index == 0 else "0 0 340 200"
                footer = "<text>Last updated: 2026-12-04 09:10 KST</text>" if index == 2 else ""
                (directory / name).write_text(
                    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{viewbox}">{footer}</svg>',
                    encoding="utf-8")
            self.assertEqual(published_time(directory), datetime(2026, 12, 4, 9, 10, tzinfo=KST))
            (directory / FILES[1]).write_text("invalid", encoding="utf-8")
            self.assertIsNone(published_time(directory))
            (directory / FILES[1]).unlink()
            self.assertIsNone(published_time(directory))

def main():
    now = datetime.now(KST)
    event = os.environ["GITHUB_EVENT_NAME"]
    stamp = published_time(CARD_DIR)
    generate = needs_generation(event, now, stamp)
    print(f"Event={event}; current window={latest_slot(now)}; last published={stamp}; generate={generate}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"generate={str(generate).lower()}\n")

if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        unittest.main(argv=[sys.argv[0]], verbosity=2)
    else:
        main()
