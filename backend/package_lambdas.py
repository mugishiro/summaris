"""Build deployable Lambda ZIPs from current sources, independent of host CPU."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
LAMBDAS = BACKEND / "lambdas"
DEPLOYABLE = ("content_api", "dispatcher", "monitor", "queue_worker", "summarizer")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", choices=DEPLOYABLE)
    args = parser.parse_args()
    sources = [
        LAMBDAS / name / "handler.py" for name in DEPLOYABLE if not args.only or name in args.only
    ]
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="news-lambda-") as temporary:
        dependencies = Path(temporary) / "dependencies"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--platform",
                "manylinux2014_x86_64",
                "--python-version",
                "3.11",
                "--only-binary=:all:",
                "--target",
                str(dependencies),
                "-r",
                str(ROOT / "backend" / "requirements-poc.txt"),
            ],
            check=True,
        )
        for source in sources:
            staging = Path(temporary) / source.parent.name
            shutil.copytree(
                dependencies, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "bin")
            )
            shutil.copy2(source, staging / "handler.py")
            # Preserve the same package imports in tests and in Lambda.
            package = staging / "backend"
            package.mkdir()
            shutil.copy2(BACKEND / "__init__.py", package)
            shutil.copy2(ROOT / "sources.json", staging)
            # Only package the helpers that belong to this handler.
            for helper in source.parent.glob("*.py"):
                if helper != source:
                    folder = package / "lambdas" / source.parent.name
                    folder.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(helper, folder)
            modules = (
                ("shared", "services")
                if source.parent.name in {"queue_worker", "summarizer"}
                else ("shared",)
            )
            for module in modules:
                shutil.copytree(
                    BACKEND / module,
                    package / module,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
            target = output / f"{source.parent.name}.zip"
            pending = target.with_suffix(".zip.tmp")
            with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(staging.rglob("*")):
                    if path.is_file():
                        info = zipfile.ZipInfo(path.relative_to(staging).as_posix())
                        info.external_attr = 0o100644 << 16
                        archive.writestr(
                            info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED
                        )
            pending.replace(target)
            print(f"Built {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
