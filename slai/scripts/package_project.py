"""Create a portable source archive with an explicit allowlist."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "dist" / "SLAI-project.zip"
FILES = ["README.md", "run.py", "start.bat", "start.ps1", "requirements.txt",
         "environment.yml", ".env.example", ".gitignore", "runtime/.gitkeep"]
FOLDERS = ["slai", "data", "docs", "tests", "scripts"]


def main():
    OUTPUT.parent.mkdir(exist_ok=True)
    files = [ROOT / name for name in FILES]
    for folder in FOLDERS:
        files.extend(path for path in (ROOT / folder).rglob("*")
                     if path.is_file() and "__pycache__" not in path.parts
                     and path.suffix in (".py", ".json", ".md"))
    with ZipFile(OUTPUT, "w", ZIP_DEFLATED) as archive:
        for path in sorted(files):
            archive.write(path, Path("SLAI") / path.relative_to(ROOT))
    with ZipFile(OUTPUT) as archive:
        assert archive.testzip() is None
        assert not any(name.endswith((".sqlite3", "/.env", ".pyc")) for name in archive.namelist())
    print(f"Packaged {len(files)} files: {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
