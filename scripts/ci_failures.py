"""Print failing tests from a pytest junit file as GitHub annotations (so the reason shows without opening logs)."""

import sys
import xml.etree.ElementTree as ET


def main(path: str) -> int:
    shown = 0
    for case in ET.parse(path).getroot().iter("testcase"):
        bad = case.find("failure") if case.find("failure") is not None else case.find("error")
        if bad is None or shown >= 10:
            continue
        shown += 1
        text = " ".join((bad.get("message") or bad.text or "").split())[:400]
        print(f"::error title={case.get('classname')}.{case.get('name')}::{text}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
