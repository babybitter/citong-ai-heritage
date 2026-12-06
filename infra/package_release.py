import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TREES = (
    "backend/src",
    "backend/migrations",
    "frontend/dist",
    "frontend/LICENSES",
    "infra",
    "packages/contracts/src",
)
FILES = (
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/alembic.ini",
    "backend/logging.json",
    "frontend/package.json",
    "frontend/pnpm-lock.yaml",
    "packages/contracts/openapi.json",
    "README.md",
)


def sources():
    paths = {ROOT / p for p in FILES}
    for p in TREES:
        tree = ROOT / p
        if not tree.is_dir() or tree.resolve() != tree:
            raise ValueError(f"missing or linked release tree: {p}")
        for parent, dirs, files in tree.walk():
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for child in dirs:
                item = parent / child
                if item.is_symlink() or item.is_junction():
                    raise ValueError("linked release directory")
            for name in files:
                q = parent / name
                if name.startswith(".") or q.suffix.lower() in {
                    ".pyc",
                    ".pyo",
                    ".zip",
                    ".env",
                    ".key",
                    ".pem",
                }:
                    continue
                if q.is_symlink() or q.is_junction() or not q.is_file():
                    raise ValueError("linked or non-regular release file")
                paths.add(q)
    if any(p.resolve() != p or not p.is_file() for p in paths):
        raise ValueError("missing or linked release file")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise ValueError("build the frontend first")
    return sorted(paths, key=lambda p: p.relative_to(ROOT).as_posix())


def check_destination(path):
    resolved = path.resolve()
    if any(resolved.is_relative_to((ROOT / p).resolve()) for p in TREES) or resolved in {
        ROOT / p for p in FILES
    }:
        raise ValueError("release output must be outside the packaged inputs")


def package(archive):
    check_destination(archive)
    if archive.exists():
        raise FileExistsError(archive)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        staged = Path(temp) / "payload.zip"
        result = build(staged)
        with staged.open("rb") as source, archive.open("xb") as output:
            try:
                shutil.copyfileobj(source, output)
                output.flush()
            except BaseException:
                output.close()
                archive.unlink()
                raise
        return {**result, "archive": archive.name}


def build(archive):
    files = []
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "x") as stream:
        for path in sources():
            name = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            stream.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
            files.append(
                {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            )
    with zipfile.ZipFile(archive) as stream:
        if stream.testzip():
            raise ValueError("corrupt archive")
        for row in files:
            if hashlib.sha256(stream.read(row["path"])).hexdigest() != row["sha256"]:
                raise ValueError("archive member differs")
    with archive.open("rb") as content:
        archive_digest = hashlib.file_digest(content, "sha256").hexdigest()
    return {
        "base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_basis": "working-tree file fingerprints; includes uncommitted source",
        "archive": archive.name,
        "archive_sha256": archive_digest,
        "bytes": archive.stat().st_size,
        "files": files,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description='Assemble and verify a deterministic handoff bundle from checked local sources and dist.')
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    args = p.parse_args()
    if args.manifest.exists():
        p.error("use a new output manifest")
    check_destination(args.manifest)
    if args.archive.resolve() == args.manifest.resolve():
        p.error("release archive and manifest require distinct paths")
    result = package(args.archive)
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    with args.manifest.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps({"files": len(result["files"]), "sha256": result["archive_sha256"]}))
