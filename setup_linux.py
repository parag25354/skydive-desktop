"""Copy only the Skydive runtime to user-owned Linux directories."""
from pathlib import Path
import os
import shutil
import sys
import tempfile


def write(path, body, mode):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        tmp.write(body)
        os.fchmod(tmp.fileno(), mode)
    os.replace(tmp.name, path)


def install(home, python):
    root = Path(__file__).resolve().parent
    data = home / ".local/share/skydive"
    bin_dir = home / ".local/bin"
    apps = home / ".local/share/applications"
    for folder in (data, bin_dir, apps):
        folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    source = root / "plugins/skydive"
    launcher = bin_dir / "skydive"
    desktop = apps / "skydive.desktop"
    quoted = str(launcher).replace("%", "%%")
    for char in ('\\', '"', '$', chr(96)):
        quoted = quoted.replace(char, '\\' + char)
    escaped = quoted.replace('\\', '\\\\')
    files = {launcher: (root / "skydive").read_text(),
             desktop: (root / "skydive.desktop").read_text().replace("Exec=skydive", f'Exec="{escaped}"')}
    for path in files:
        if path.is_symlink() or path.exists() and path.read_bytes() != files[path].encode():
            backup = data / (path.name + ".previous")
            if backup.exists() or backup.is_symlink():
                raise SystemExit(f"Keep your existing {backup.name} and move the conflicting launcher aside first.")
            if not path.is_file():
                raise SystemExit(f"Unexpected file at {path}")
            shutil.copy2(path, backup)
    if not python.is_absolute() or not os.access(python, os.X_OK):
        raise SystemExit("Select an executable Python interpreter.")
    with tempfile.TemporaryDirectory(dir=data) as temp:
        target = Path(temp) / "plugins/skydive"
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.log"))
        (data / "plugins").mkdir(exist_ok=True)
        dest = data / "plugins/skydive"
        backup = Path(temp) / "previous"
        if dest.exists():
            dest.rename(backup)
        try:
            target.rename(dest)
        except OSError:
            if backup.exists():
                backup.rename(dest)
            raise
    write(data / "python-path", str(python) + "\n", 0o600)
    write(launcher, files[launcher], 0o755)
    write(desktop, files[desktop], 0o644)
    print("Installed the local Skydive launcher and desktop menu entry.")


if __name__ == "__main__":
    if sys.platform != "linux" or os.getuid() == 0:
        raise SystemExit("Run as a Linux desktop user.")
    install(Path.home(), Path(os.environ["SKYDIVE_RUNTIME"]).absolute())
