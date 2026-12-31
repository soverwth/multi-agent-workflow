"""Read-only repository inventory; reports contain paths and counts, never file contents."""
from pathlib import Path
from collections import Counter, defaultdict
from urllib.parse import urlsplit, unquote
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parents[1]
SKIP = {"node_modules", ".git", "__pycache__", ".venv", ".pytest_cache", "dist", "build", ".vite"}
LOCAL = {"work", "var", "audit-artifacts", "multi-agent-workflow-main"}
LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+[^)]*)?\)")


def audit():
    import os
    counts = Counter()
    hashes = defaultdict(list)
    broken = []
    modules = defaultdict(Counter)
    for directory, dirs, names in os.walk(ROOT):
        relative = Path(directory).relative_to(ROOT)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (relative == Path('.') and d in LOCAL))
        for name in sorted(names):
            path = Path(directory) / name
            rel = path.relative_to(ROOT).as_posix()
            suffix = path.suffix.lower()
            category = ('runtime_database' if suffix in {'.db', '.sqlite', '.sqlite3'} or suffix in {'.db-wal', '.db-shm'} else
                        'log' if suffix == '.log' else 'documentation' if suffix == '.md' else
                        'test' if name.startswith('test_') or '.test.' in name or 'tests' in path.parts else
                        'configuration' if suffix in {'.json', '.toml', '.yaml', '.yml', '.ini'} else 'other_source_or_asset')
            counts[category] += 1
            modules[path.relative_to(ROOT).parts[0]][category] += 1
            if suffix in {'.md', '.json', '.toml', '.yaml', '.yml', '.ini'} and path.stat().st_size < 2_000_000:
                hashes[hashlib.sha256(path.read_bytes()).hexdigest()].append(rel)
            if suffix == '.md':
                content = re.sub(r"```.*?```", '', path.read_text(encoding='utf-8-sig', errors='replace'), flags=re.S)
                for match in LINK.finditer(content):
                    target = match.group(1).strip('<>')
                    try:
                        parsed = urlsplit(target)
                    except ValueError:
                        continue
                    if parsed.scheme or parsed.netloc or not parsed.path:
                        continue
                    if not (path.parent / unquote(parsed.path)).exists():
                        broken.append({'source': rel, 'target': target})
    return {'scope': 'Current outer repository; local history and dependency/build trees excluded, not deleted',
            'excluded_local_roots': sorted(LOCAL), 'counts': dict(counts),
            'by_root': {k:dict(v) for k,v in sorted(modules.items())},
            'identical_document_or_config_groups': [v for v in hashes.values() if len(v)>1],
            'unresolved_markdown_path_candidates': broken,
            'limits': 'Path existence only; historical paths, snippets and generated links require manual classification. No remote URL or anchor validation.'}


if __name__ == '__main__':
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
