"""Check local Markdown links in the maintained repository entry documents.

Run from any directory. Uses only the Python standard library; never writes files
or requests network resources. Historical reports are intentionally outside scope.
"""
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ('README.md', 'CONTRIBUTING.md', 'SECURITY.md', 'docs/README.md', 'docs/GETTING_STARTED.md', 'docs/ARCHITECTURE.md', 'docs/TESTING.md', 'docs/REPOSITORY_STRUCTURE.md', 'docs/FILE_ORGANIZATION.md', 'docs/SHOWCASE_EVIDENCE.md', 'docs/LABFLOW_RECOVERY.md', 'assets/README.md', 'scripts/README.md')
LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+[^)]*)?\)")


def main():
    errors = []
    checked = 0
    for relative in DOCUMENTS:
        source = ROOT / relative
        if not source.is_file():
            errors.append(f"{relative}: document missing")
            continue
        # Ignore fenced examples, where Markdown syntax is literal.
        content = re.sub(r"```.*?```", "", source.read_text(encoding="utf-8"), flags=re.S)
        for match in LINK.finditer(content):
            target = match.group(1).strip("<>")
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            checked += 1
            destination = source.parent / unquote(parsed.path)
            if not destination.exists():
                line = content.count("\n", 0, match.start()) + 1
                errors.append(f"{relative}:{line}: missing {target}")
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Checked {len(DOCUMENTS)} documents and {checked} local links; {len(errors)} errors.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
