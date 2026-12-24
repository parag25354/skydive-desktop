"""Manual Linux install, isolated from the real user's paths and display."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Setup(unittest.TestCase):
    def test_setup_and_reinstall(self):
        with TemporaryDirectory() as temp:
            home = Path(temp) / 'User with spaces'
            env = dict(os.environ, HOME=str(home), XDG_RUNTIME_DIR=temp, SKYDIVE_RUNTIME=sys.executable)
            cmd = home / ".local/bin/skydive"
            cmd.parent.mkdir(parents=True)
            cmd.write_text("old launcher")
            for _ in range(2):
                subprocess.run([sys.executable, "-I", "-B", "setup_linux.py"], cwd=ROOT, env=env,
                               check=True, capture_output=True)
            backup = home / ".local/share/skydive/skydive.previous"
            self.assertEqual(backup.read_text(), "old launcher")
            self.assertTrue(os.access(cmd, os.X_OK))
            entry = home / ".local/share/applications/skydive.desktop"
            self.assertIn(f'Exec="{cmd}"', entry.read_text())
            self.assertNotIn('X-GNOME-Autostart',entry.read_text())
            output = subprocess.run([str(cmd), "status"],env=env,cwd=temp,
                                    text=True,capture_output=True,timeout=5)
            self.assertIn("Sharing is off", output.stderr)
            self.assertFalse(list(home.rglob("*.cmd")))
            self.assertFalse(list(home.rglob("*.exe")))

    def test_linux_only(self):
        for path in ("install-windows.cmd", "install_windows.py", "Skydive.cmd", "test-cursor.cmd"):
            self.assertFalse((ROOT / path).exists())
        for name in ("windows.py", "windows_pipe.py", "*.cmd", "*.exe"):
            self.assertFalse(list((ROOT / "plugins").rglob(name)))
        for script in ("install.sh", "skydive"):
            subprocess.run(["bash", "-n", str(ROOT/script)], check=True)
