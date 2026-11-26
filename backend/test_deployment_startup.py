"""Synthetic startup-policy contracts; no application server is started."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class DeploymentStartupTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.backend = self.root / "backend"
        self.backend.mkdir()
        shutil.copyfile(Path(__file__).with_name("deployment_config.py"), self.backend / "deployment_config.py")
        shutil.copyfile(Path(__file__).resolve().parents[1] / "start_linux.sh", self.root / "start_linux.sh")
        self.env = dict(os.environ)
        self.env.pop("MANTIS_MODE", None)

    def tearDown(self):
        self.folder.cleanup()

    def run_policy(self, *args, mode=None):
        env = dict(self.env)
        if mode is not None:
            env["MANTIS_MODE"] = mode
        return subprocess.run([sys.executable, "deployment_config.py", *args], cwd=self.backend,
                              env=env, capture_output=True, text=True, timeout=15)

    def test_launcher_distinguishes_default_from_explicit_workstation(self):
        result = self.run_policy("--launcher-state")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "workstation default")
        result = self.run_policy("--launcher-state", mode="workstation")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "workstation configured")

    def test_application_and_launcher_share_env_file_syntax_and_precedence(self):
        for line in [" MANTIS_MODE = server\n", 'MANTIS_MODE="team_server"\n',
                     "MANTIS_MODE='HEADLESS'\n", "\tMANTIS_MODE\t=\tteam\n"]:
            with self.subTest(line=line):
                path = self.root / ".env"
                path.write_text("# synthetic\nOTHER=fixture\n" + line)
                before = path.read_bytes()
                state = self.run_policy("--launcher-state")
                self.assertEqual(state.returncode, 0, state.stderr)
                self.assertEqual(state.stdout.strip(), "server configured")
                restarted = self.run_policy("--launcher-state")
                self.assertEqual(restarted.stdout.strip(), "server configured")
                overridden = self.run_policy("--launcher-state", mode="workstation")
                self.assertEqual(overridden.returncode, 0, overridden.stderr)
                self.assertEqual(overridden.stdout.strip(), "workstation configured")
                self.assertEqual(path.read_bytes(), before)

    def test_config_without_mode_keeps_the_launcher_default_distinct(self):
        (self.root / ".env").write_text("# synthetic\nOTHER=fixture\n")
        state = self.run_policy("--launcher-state")
        self.assertEqual(state.returncode, 0, state.stderr)
        self.assertEqual(state.stdout.strip(), "workstation default")

    def test_explicit_invalid_setting_fails_without_writing(self):
        path = self.root / ".env"
        path.write_text("MANTIS_MODE=server\n")
        before = path.read_bytes()
        state = self.run_policy("--launcher-state", mode="")
        self.assertNotEqual(state.returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_explicit_local_selection_is_persisted_for_next_start(self):
        for mode in ["server", "workstation"]:
            saved = self.run_policy("--save-launcher-mode", mode=mode)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            restarted = self.run_policy("--launcher-state")
            self.assertEqual(restarted.returncode, 0, restarted.stderr)
            self.assertEqual(restarted.stdout.strip(), mode + " configured")

    def test_symlink_configuration_save_is_rejected_without_changes(self):
        target = self.root / "fixture.env"
        target.write_text("MANTIS_MODE=workstation\nOTHER=fixture\n")
        path = self.root / ".env"
        try:
            path.symlink_to(target)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows symlink creation privilege is unavailable")
            raise
        before = target.read_bytes()
        link = os.readlink(path)
        result = self.run_policy("--save-launcher-mode", mode="server")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Symbolic links and reparse points are not supported", result.stderr)
        self.assertTrue(path.is_symlink())
        self.assertEqual(os.readlink(path), link)
        self.assertEqual(target.read_bytes(), before)

    @unittest.skipUnless(os.name == "posix", "Linux launcher process contract")
    def test_linux_launcher_uses_shared_setting_without_application_traffic(self):
        tools = self.root / "fixture-bin"
        tools.mkdir()
        (self.backend / "venv/bin").mkdir(parents=True)
        (self.backend / "venv/bin/activate").write_text("# synthetic activation\n")
        (tools / "pip").write_text("#!/bin/sh\nexit 0\n")
        (tools / "uvicorn").write_text('#!/bin/sh\nprintf "%s\\n" "$MANTIS_MODE" > "$CTI13_MODE_RESULT"\n')
        for command in tools.iterdir():
            command.chmod(0o700)
        (self.root / "requirements.txt").write_text("# synthetic, pip is stubbed\n")
        env = dict(self.env, PATH=str(tools) + os.pathsep + self.env["PATH"],
                   CTI13_MODE_RESULT=str(self.root / "selected-mode"))
        for line, inherited, flags, expected in [
            (" MANTIS_MODE = server\n", None, [], "server"),
            ('MANTIS_MODE="team_server"\n', None, [], "server"),
            (" MANTIS_MODE = workstation\n", None, [], "workstation"),
            ("OTHER=fixture\n", None, [], "server"),
            ("MANTIS_MODE=server\n", "workstation", [], "workstation"),
            ("MANTIS_MODE=workstation\n", "workstation", ["--server"], "server"),
            ("MANTIS_MODE=server\n", "server", ["--workstation"], "workstation"),
            ("MANTIS_MODE=server\n", "server", ["--workstation", "--reconfigure"], "workstation"),
        ]:
            with self.subTest(line=line, inherited=inherited, flags=flags):
                (self.root / ".env").write_text(line)
                case_env = dict(env)
                if inherited is not None:
                    case_env["MANTIS_MODE"] = inherited
                result = subprocess.run(["bash", str(self.root / "start_linux.sh"), *flags],
                                        cwd=self.root, env=case_env, stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.root / "selected-mode").read_text().strip(), expected)
                restarted = self.run_policy("--launcher-state")
                self.assertEqual(restarted.stdout.strip(), expected + " configured")

    @unittest.skipUnless(os.name == "nt", "Windows launcher process contract")
    def test_windows_launcher_preserves_explicit_mode_priority(self):
        source = (Path(__file__).resolve().parents[1] / "run.bat").read_text()
        browser_lines = [line for line in source.splitlines() if line.strip().startswith('start "" /b cmd /c')]
        self.assertEqual(len(browser_lines), 1)
        source = source.replace(browser_lines[0], "    rem browser boundary stubbed in synthetic test")
        (self.root / "run.bat").write_text(source)
        (self.root / "uvicorn.py").write_text('import os\nfrom pathlib import Path\nPath(os.environ["CTI13_MODE_RESULT"]).write_text(os.environ["MANTIS_MODE"])\n')
        env = dict(self.env, MANTIS_SKIP_DEPS="1", USER_MODE_CHOICE="2",
                   CTI13_MODE_RESULT=str(self.root / "selected-mode"),
                   PATH=str(Path(sys.executable).parent) + os.pathsep + self.env["PATH"])
        env.pop("MANTIS_FORCE_DEPS", None)
        env.pop("MANTIS_RELOAD", None)
        for line, inherited, flags, reconfigure in [
            (" MANTIS_MODE = server\n", None, [], False),
            ('MANTIS_MODE="team_server"\n', None, [], False),
            ("MANTIS_MODE=workstation\n", "server", [], False),
            ("MANTIS_MODE=workstation\n", "workstation", ["--reconfigure", "--server"], False),
            ("MANTIS_MODE=workstation\n", "workstation", ["--server"], True),
        ]:
            with self.subTest(line=line, flags=flags, reconfigure=reconfigure):
                (self.root / ".env").write_text(line)
                case_env = dict(env)
                case_env.pop("MANTIS_RECONFIG", None)
                if inherited is not None:
                    case_env["MANTIS_MODE"] = inherited
                if reconfigure:
                    case_env["MANTIS_RECONFIG"] = "1"
                result = subprocess.run(["cmd.exe", "/d", "/c", "run.bat", *flags], cwd=self.root,
                                        env=case_env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
                self.assertNotIn(b"MANTIS Deployment Mode Selection", result.stdout)
                self.assertNotIn(b"The app will open in your default browser", result.stdout)
                self.assertEqual((self.root / "selected-mode").read_text(), "server")
                self.assertEqual(self.run_policy("--launcher-state").stdout.strip(), "server configured")


if __name__ == "__main__":
    unittest.main()
