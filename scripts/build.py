"""Build review.yml, or check with --check that it is up to date."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build():
    commit = (ROOT / "engine.txt").read_text(encoding="utf-8").split()[0]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("engine.txt must start with a full commit identifier.")
    script = (ROOT / "scripts" / "review.py").read_text(encoding="utf-8")
    # Azure Pipelines would replace these inside the script.
    if "$(" in script or "${{" in script or "$[" in script or "ANDESOPS_REVIEW" in script:
        raise SystemExit("review.py contains text that Azure Pipelines or the shell would change.")
    script = "\n".join(f"      {line}" if line else "" for line in script.splitlines())
    template = (ROOT / "scripts" / "template.yml").read_text(encoding="utf-8")
    return template.replace("@COMMIT@", commit).replace("@SCRIPT@", script)


if __name__ == "__main__":
    target = ROOT / "review.yml"
    if sys.argv[1:] == ["--check"]:
        if not target.exists() or target.read_text(encoding="utf-8") != build():
            raise SystemExit("review.yml is out of date; run python3 scripts/build.py")
    else:
        target.write_text(build(), encoding="utf-8")
