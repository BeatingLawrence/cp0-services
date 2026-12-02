"""Check the installable package's authorization and source contents."""
import contextlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_deb
from services_backend import VERSION


def deb_members(content):
    """Read the standard ar container independently of the builder."""
    if content[:8] != b'!<arch>\n':
        raise ValueError('Missing ar signature')
    members = {}
    offset = 8
    while offset < len(content):
        header = content[offset:offset + 60]
        if len(header) != 60 or header[58:60] != b'`\n':
            raise ValueError('Invalid ar header')
        size = int(header[48:58])
        name = header[:16].decode('ascii').strip().rstrip('/')
        offset += 60
        members[name] = content[offset:offset + size]
        offset += size + size % 2
    return members


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.output_dir = Path(cls.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            cls.output = build_deb.build(output_dir=cls.output_dir)
        cls.content = cls.output.read_bytes()
        members = deb_members(cls.content)
        cls.control_tar = tarfile.open(fileobj=io.BytesIO(members['control.tar.gz']), mode='r:gz')
        cls.data_tar = tarfile.open(fileobj=io.BytesIO(members['data.tar.gz']), mode='r:gz')
        cls.addClassCleanup(cls.control_tar.close)
        cls.addClassCleanup(cls.data_tar.close)
        cls.controls = {m.name.removeprefix('./'): m for m in cls.control_tar.getmembers() if m.isfile()}
        cls.data = {m.name.removeprefix('./'): m for m in cls.data_tar.getmembers() if m.isfile()}

    def test_package_does_not_install_sudo_policy_or_run_setup_scripts(self):
        self.assertFalse(any(name.startswith('etc/') for name in self.data))
        self.assertEqual(set(self.controls), {'control', 'conffiles'})

    def test_upgrade_retires_only_the_old_package_owned_rule(self):
        marker = self.control_tar.extractfile(self.controls['conffiles']).read().decode()
        self.assertEqual(marker, 'remove-on-upgrade /etc/sudoers.d/cp0-services\n')
        control = self.control_tar.extractfile(self.controls['control']).read().decode()
        self.assertIn('Pre-Depends: dpkg (>= 1.20.6)\n', control)
        self.assertIn(f'Version: {VERSION}\n', control)

    def test_helper_remains_installed_with_root_owned_sources(self):
        for path in ('usr/lib/cp0-services/control', 'usr/bin/cp0-services'):
            member = self.data[path]
            self.assertEqual((member.mode, member.uid, member.gid), (0o755, 0, 0))
        for name in ('services.py', 'services_backend.py'):
            member = self.data['usr/share/cp0-services/' + name]
            self.assertEqual(self.data_tar.extractfile(member).read(), (build_deb.HERE / name).read_bytes())
        helper = self.data_tar.extractfile(self.data['usr/lib/cp0-services/control']).read().decode()
        self.assertIn('/usr/bin/python3 -I -B /usr/share/cp0-services/control.py', helper)

    def test_existing_package_output_is_preserved(self):
        with self.assertRaisesRegex(SystemExit, 'Release already exists'):
            build_deb.build(output_dir=self.output_dir)
        self.assertEqual(self.output.read_bytes(), self.content)


if __name__ == '__main__':
    unittest.main()
