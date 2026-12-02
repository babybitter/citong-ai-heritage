"""Freeze reviewed frontend sources, exact T038 contracts and required licenses; no secrets/build outputs."""
import argparse
import hashlib
import json
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='New output directory inside repository')
    args = parser.parse_args()
    output = (ROOT / args.output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError('Output must be a new repository directory')
    source = {}
    allowed = {'.env.example', '.prettierrc.json', 'component-lab.html', 'index.html', 'package.json',
               'pnpm-lock.yaml', 'pnpm-workspace.yaml', 'tsconfig.json', 'vite.config.ts'}
    for path in (ROOT / 'frontend').rglob('*'):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT / 'frontend')
        if relative.parts[0] in {'src', 'scripts', 'tests', 'LICENSES'} or len(relative.parts) == 1 and path.name in allowed:
            source[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    for path in ['.node-version', 'docs/deliverables/T043/freeze-source.py']:
        source[path] = (ROOT / path).read_bytes()
    base = json.loads((ROOT / 'docs/deliverables/T038/source-manifest.json').read_text('utf-8'))
    for path in base['generated_package_files']:
        item = next(f for f in base['files'] if f['path'] == path)
        data = (ROOT / path).read_bytes()
        if sha(data) != item['sha256']:
            raise ValueError('Unaccepted contract changed: ' + path)
        source[path] = data
    previous = json.loads((ROOT / 'docs/deliverables/T042/source-manifest.json').read_text('utf-8'))
    for item in previous['files']:
        if item['path'].startswith('third_party/'):
            data = (ROOT / item['path']).read_bytes()
            if sha(data) != item['sha256']:
                raise ValueError('License/source changed: ' + item['path'])
            source[item['path']] = data
    old_test = next(f for f in previous['files'] if f['path'] == 'frontend/tests/workspace.test.mjs')
    assert sha(source[old_test['path']]) == old_test['sha256'], 'Original 18 tests changed'
    output.mkdir(parents=True)
    archive = output / 'source-snapshot.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as package:
        for path, data in sorted(source.items()):
            info = zipfile.ZipInfo(path, (2026, 12, 2, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(info, data)
    manifest = {'task_id': 'T043', 'frozen_at': datetime.now(timezone(timedelta(hours=8))).isoformat(),
                'author': 'Codex /root (FE)', 'scope': 'frontend shared layer; actual backend contract T038 only; independent review pending',
                'archive': {'path': archive.relative_to(ROOT).as_posix(), 'sha256': sha(archive.read_bytes())},
                'file_count': len(source), 'files': [{'path': p, 'sha256': sha(d), 'bytes': len(d)} for p, d in sorted(source.items())],
                'original_18_tests_unchanged': True,
                'excluded': ['node_modules', 'dist', 'credentials', 'T039/T040 unaccepted backend', 'runtime', 'generated screenshots']}
    (output / 'source-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', 'utf-8')
    print(json.dumps({'files': len(source), 'sha256': manifest['archive']['sha256'], 'path': manifest['archive']['path']}))


if __name__ == '__main__':
    main()
