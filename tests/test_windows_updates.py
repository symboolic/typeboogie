"""Windows update trust, package routing and upgrade handoff contracts."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from keypiano import updater
from keypiano import updater_windows as windows


class WindowsUpdateTests(unittest.TestCase):
    def update(self):
        return updater.Update('99.0.0', '', 1, 'KeyPiano-99.0.0-windows-x64-setup.exe', 4, '0'*64)

    def test_release_selects_only_the_native_installer(self):
        release = {'tag_name': 'v99.0.0', 'assets': [
            {'id': 1, 'name': 'KeyPiano-99.0.0-macOS-arm64.zip'},
            {'id': 2, 'name': self.update().asset_name, 'digest': 'sha256:'+'a'*64, 'size': 4},
        ]}
        with (patch.object(updater.sys, 'platform', 'win32'),
              patch.object(updater, '_get', return_value=io.StringIO(json.dumps(release)))):
            self.assertEqual(updater.check().asset_id, 2)

    def test_rebranded_packages_route_to_the_same_platform(self):
        for platform, suffix in (("win32", "windows-x64-setup.exe"), ("darwin", "macOS-arm64.zip")):
            for brand in ("Typeboogie", "KeyPiano"):
                name = f"{brand}-99.0.0-{suffix}"
                release = {"tag_name": "v99.0.0", "assets": [{"id": 42, "name": name, "size": 4,
                                                              "digest": "sha256:" + "a" * 64}]}
                with (self.subTest(platform=platform, brand=brand),
                      patch.object(updater.sys, "platform", platform),
                      patch.object(updater, "_get", return_value=io.StringIO(json.dumps(release)))):
                    self.assertEqual(updater.check().asset_name, name)

    def test_branded_windows_upgrade_prepares_a_verified_installer(self):
        with tempfile.TemporaryDirectory() as folder:
            app, work = self.prepare(folder)
            update = self.update()
            update.asset_name = update.asset_name.replace("KeyPiano", "Typeboogie")
            with (patch.object(windows, "current_app", return_value=app),
                  patch.object(windows, "_identity", return_value={"signer": "same", "version": "99.0.0"}),
                  patch.object(windows.tempfile, "mkdtemp", return_value=str(work)),
                  patch.object(updater, "_download")):
                self.assertTrue(windows.install(update).is_file())

    def test_unsigned_installed_app_never_downloads_or_launches_an_update(self):
        with (patch.object(windows, 'current_app', return_value=Path('keypiano.exe')),
              patch.object(windows.os, 'access', return_value=True),
              patch.object(windows, '_identity', side_effect=updater.UpdateError('unsigned')),
              patch.object(updater, '_download') as download,
              self.assertRaises(updater.UpdateError)):
            windows.install(self.update())
        download.assert_not_called()

    def test_bad_package_version_or_name_is_rejected_before_trust_check(self):
        for version, name in [('0.0.1', self.update().asset_name),
                              ('99.0.0', 'KeyPiano-99.0.0-macOS-arm64.zip'),
                              ('99.0.1', self.update().asset_name)]:
            update = self.update()
            update.version, update.asset_name = version, name
            with patch.object(windows, '_identity') as identity, self.assertRaises(updater.UpdateError):
                windows.install(update)
            identity.assert_not_called()

    def prepare(self, folder):
        app = Path(folder) / "user's app é" / 'keypiano.exe'
        app.parent.mkdir()
        app.touch()
        work = Path(folder) / "update's directory"
        work.mkdir()
        return app, work

    def test_different_signer_or_wrong_installer_version_cleans_staging(self):
        for candidate in ({'signer': 'other', 'version': '99.0.0'},
                          {'signer': 'same', 'version': '98.0.0'}):
            with tempfile.TemporaryDirectory() as folder:
                app, work = self.prepare(folder)
                with (patch.object(windows, 'current_app', return_value=app),
                      patch.object(windows, '_identity', side_effect=[{'signer': 'same'}, candidate]),
                      patch.object(windows.tempfile, 'mkdtemp', return_value=str(work)),
                      patch.object(updater, '_download'), self.assertRaises(updater.UpdateError)):
                    windows.install(self.update())
                self.assertFalse(work.exists())

    def test_verified_upgrade_keeps_paths_as_data_and_waits_for_both_processes(self):
        with tempfile.TemporaryDirectory() as folder:
            app, work = self.prepare(folder)
            with (patch.object(windows, 'current_app', return_value=app),
                  patch.object(windows, '_identity', return_value={'signer': 'same', 'version': '99.0.0'}),
                  patch.object(windows.tempfile, 'mkdtemp', return_value=str(work)),
                  patch.object(windows.os, 'getpid', return_value=456),
                  patch.dict(windows.os.environ, {'KEYPIANO_APP_PID': '123'}),
                  patch.object(updater, '_download')):
                script = windows.install(self.update(), relaunch=False)
            config = json.loads((work / 'update.json').read_text())
            self.assertEqual(config['app'], str(app))
            self.assertEqual(config['pids'], [123, 456])
            self.assertFalse(config['relaunch'])
            self.assertNotIn(str(app), script.read_text(encoding='utf-8-sig'))
            self.assertIn("('/S', ('/D=' + $target))", script.read_text(encoding='utf-8-sig'))

    def test_signature_failure_is_a_closed_failure(self):
        with (patch.object(windows.subprocess, 'run', return_value=Mock(returncode=1)),
              self.assertRaises(updater.UpdateError)):
            windows._identity(Path('unsigned.exe'))

    def test_windows_install_and_launch_dispatch_do_not_run_zsh(self):
        with (patch.object(updater.sys, 'platform', 'win32'),
              patch.object(windows, 'install', return_value=Path('install.ps1')) as install,
              patch.object(windows, 'launch_swap') as launch):
            script = updater.install(self.update())
            updater.launch_swap(script)
            install.assert_called_once()
            launch.assert_called_once_with(script)


if __name__ == '__main__':
    unittest.main()
