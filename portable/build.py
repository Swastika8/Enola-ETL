"""Build and verify the portable ENOLA release on Windows x64."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile


PORTABLE = Path(__file__).resolve().parent
REPO = PORTABLE.parent
PYTHON_VERSION = "3.14.11"
# pythonembed-3.14-64 in Python's windows-3.14.11.json release manifest.
PYTHON_SHA256 = "516a66eb4ac3e0ae7d3ec16ae637f7857b4e7e50bfd7655a66a3c483cfbc8c47"
PACKAGE_NAME = "ENOLA-Windows-x64.zip"
APP_FILES = ("app.py", "etl.py", "generate_sample_data.py", "hosting.py", "imports.py", "sources.py", "validation.py", "workspace.css")


def output_directory(name: str) -> Path:
    directory = (PORTABLE / name).resolve()
    if directory.parent != PORTABLE:
        raise RuntimeError(f"Keep {name} inside the portable folder.")
    directory.mkdir(exist_ok=True)
    return directory


def bundle_runtime(runtime: Path, staging: Path) -> Path:
    archive_name = f"python-{PYTHON_VERSION}-embeddable-amd64.zip"
    source = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/{archive_name}"
    archive = staging / archive_name
    print(f"Downloading Python {PYTHON_VERSION} from python.org", flush=True)
    with urlopen(source, timeout=60) as response, archive.open("wb") as destination:
        shutil.copyfileobj(response, destination)

    with archive.open("rb") as downloaded:
        checksum = hashlib.file_digest(downloaded, "sha256").hexdigest()
    if checksum != PYTHON_SHA256:
        raise RuntimeError("The Python archive's SHA-256 differs from the Windows release manifest.")
    with ZipFile(archive) as release:
        release.extractall(runtime)

    site_packages = runtime / "Lib" / "site-packages"
    site_packages.mkdir(parents=True)
    (runtime / "python314._pth").write_text(
        "python314.zip\n.\nLib/site-packages\n../app\nimport site\n",
        encoding="ascii",
    )

    tools = staging / "tools"
    print("Installing Windows x64 dependencies into the bundle", flush=True)
    subprocess.run(
        [sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--no-deps",
         "--only-binary=:all:", "--dest", str(tools), "pip==26.2.2"],
        cwd=staging, check=True,
    )
    pip = next(tools.glob("pip-*.whl"))
    python = runtime / "python.exe"
    subprocess.run(
        [str(python), "-B", "-c", 'import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module("pip",run_name="__main__")',
         str(pip), "install", "--disable-pip-version-check", "--no-compile", "--only-binary=:all:",
         "--target", str(site_packages), "-r", str(REPO / "requirements.txt")],
        cwd=staging, check=True,
    )
    return python


def assemble(staging: Path) -> Path:
    root = staging / "ENOLA"
    app = root / "app"
    config = app / ".streamlit"
    config.mkdir(parents=True)
    for name in APP_FILES:
        shutil.copy2(REPO / name, app / name)
    shutil.copy2(REPO / ".streamlit" / "config.toml", config / "config.toml")
    shutil.copy2(PORTABLE / "START-HERE.txt", root / "START-HERE.txt")

    python = bundle_runtime(root / "runtime", staging)
    examples = root / "examples"
    examples.mkdir()
    subprocess.run([str(python), "-B", str(REPO / "generate_sample_data.py")], cwd=examples, check=True)

    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not compiler.is_file():
        raise RuntimeError("The Windows .NET Framework C# compiler is required to build ENOLA.exe.")
    subprocess.run(
        [str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/warnaserror+",
         "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
         f"/out:{root / 'ENOLA.exe'}", str(PORTABLE / "Launcher.cs")],
        cwd=staging, check=True,
    )
    return root


def verify_archive(archive: Path, extraction: Path) -> None:
    print("Extracting the ZIP for verification", flush=True)
    with ZipFile(archive) as package:
        package.extractall(extraction)
    root = extraction / "ENOLA"
    system_root = Path(os.environ["SystemRoot"])
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join((str(system_root / "System32"), str(system_root)))

    print("Starting the launcher from a fresh extraction", flush=True)
    result = subprocess.run(
        [str(root / "ENOLA.exe"), "--verify"], cwd=extraction, env=env,
        capture_output=True, text=True, errors="replace", timeout=45,
    )
    if result.returncode:
        log = root / "data" / "enola.log"
        details = log.read_text(encoding="utf-8-sig", errors="replace")[-3000:] if log.exists() else ""
        raise RuntimeError(f"Launcher smoke test failed.\n{result.stderr}\n{details}")

    print("Running the sample import with the extracted runtime", flush=True)
    subprocess.run(
        [str(root / "runtime" / "python.exe"), "-B", str(PORTABLE / "verify_import.py"), str(root)],
        cwd=root / "app", env=env, check=True, timeout=90,
    )


def main() -> None:
    if os.name != "nt" or platform.machine().upper() not in {"AMD64", "X86_64"}:
        raise SystemExit("Run the portable build on Windows x64.")

    build = output_directory("build")
    dist = output_directory("dist")
    with tempfile.TemporaryDirectory(prefix="ENOLA stage ", dir=build) as directory:
        staging = Path(directory).resolve()
        if staging.parent != build:
            raise RuntimeError("Build staging must be inside the portable build folder.")
        root = assemble(staging)
        print("Compressing ENOLA", flush=True)
        archive = staging / PACKAGE_NAME
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=3) as package:
            for file in sorted(root.rglob("*")):
                if file.is_file():
                    package.write(file, file.relative_to(staging))
        verify_archive(archive, staging / "Test extraction")
        output = dist / PACKAGE_NAME
        archive.replace(output)
    print(f"Verified ZIP: {output}")


if __name__ == "__main__":
    main()
