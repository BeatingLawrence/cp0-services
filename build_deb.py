#!/usr/bin/env python3
"""Build a portable Debian archive using Python + Pillow, also on macOS."""
from pathlib import Path
import argparse
import gzip
import io
import tarfile
from PIL import Image, ImageDraw
from services_backend import VERSION

HERE = Path(__file__).resolve().parent
PACKAGE = 'cp0-services'


def tar_bytes(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w', format=tarfile.GNU_FORMAT) as archive:
        dirs = set()
        for path, (content, mode) in sorted(files.items()):
            for parent in reversed(Path(path).parents):
                if str(parent) == '.' or str(parent) in dirs:
                    continue
                entry = tarfile.TarInfo('./' + str(parent))
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
                entry.uid = entry.gid = 0
                entry.uname = entry.gname = 'root'
                archive.addfile(entry)
                dirs.add(str(parent))
            entry = tarfile.TarInfo('./' + path)
            entry.size = len(content)
            entry.mode = mode
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = 'root'
            archive.addfile(entry, io.BytesIO(content))
    return gzip.compress(buffer.getvalue(), mtime=0)


def ar_member(name, content):
    header = f'{name:<16}{0:<12}{0:<6}{0:<6}{"100644":<8}{len(content):<10}`\n'
    assert len(header) == 60
    return header.encode('ascii') + content + (b'\n' if len(content) % 2 else b'')


def build(replace=False, output_dir=None):
    destination = Path(output_dir) if output_dir is not None else HERE / 'build'
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / f'{PACKAGE}_{VERSION}_all.deb'
    if output.exists() and not replace:
        raise SystemExit('Release already exists. Increment VERSION, or explicitly use --replace for a rebuild.')
    files = {}
    def put(path, content, mode=0o644):
        files[path] = (content.encode() if isinstance(content, str) else content, mode)
    for name in ('services.py', 'services_backend.py'):
        put('usr/share/cp0-services/' + name, (HERE / name).read_bytes())
    bootstrap = '''import sys
sys.path.insert(0, '/usr/share/cp0-services')
'''
    put('usr/share/cp0-services/launch.py', bootstrap + 'from services import main\nraise SystemExit(main())\n')
    put('usr/share/cp0-services/control.py', bootstrap + 'from services_backend import helper_main\nraise SystemExit(helper_main())\n')
    put('usr/bin/cp0-services', '#!/bin/sh\nexec /usr/bin/python3 -I -B /usr/share/cp0-services/launch.py "$@"\n', 0o755)
    put('usr/lib/cp0-services/control', '#!/bin/sh\nexec /usr/bin/python3 -I -B /usr/share/cp0-services/control.py "$@"\n', 0o755)
    # Only the administrative sudo group can invoke the package-scoped helper.
    # No shell, systemctl wildcard or caller-supplied executable is permitted.
    put('etc/sudoers.d/cp0-services',
        '# Services: helper validates the action and dpkg ownership of each app unit.\n'
        '%sudo ALL=(root) NOPASSWD: /usr/lib/cp0-services/control\n', 0o440)
    put('usr/share/APPLaunch/applications/cp0-services.desktop', '''[Desktop Entry]
Type=Application
Name=Services
Comment=Manage installed app services and autostart
Exec=/usr/bin/cp0-services
Icon=share/images/cp0-services.png
Terminal=false
Sysplause=true
Categories=System;Settings;
StartupNotify=false
''')
    put('usr/share/doc/cp0-services/README.md', (HERE / 'README.md').read_bytes())
    put('usr/share/doc/cp0-services/CHANGELOG.md', (HERE / 'CHANGELOG.md').read_bytes())
    put('usr/share/doc/cp0-services/LICENSE', (HERE / 'LICENSE').read_bytes())
    put('usr/share/doc/cp0-services/copyright', '''Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Services
Source: Local project

Files: *
Copyright: 2026 Services contributors
License: MIT
 Permission is hereby granted, free of charge, to any person obtaining a copy
 of this software and associated documentation files (the "Software"), to deal
 in the Software without restriction, including without limitation the rights
 to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies
 of the Software, and to permit persons to whom the Software is furnished to
 do so, subject to the following conditions:
 .
 The above copyright notice and this permission notice shall be included in
 all copies or substantial portions of the Software.
 .
 THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
 THE SOFTWARE.
''')
    icon = Image.new('RGBA', (400, 400), '#0e1721')
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((13, 13, 387, 387), 80, fill='#182a3a', outline='#31576a', width=8)
    for i, on in enumerate((True, False, True)):
        y = 93 + i * 87
        draw.rounded_rectangle((69, y, 331, y + 51), 24, fill='#31576a')
        draw.ellipse((269 if on else 79, y + 9, 302 if on else 112, y + 42),
                     fill='#5ce5b5' if on else '#91a4b7')
        draw.rounded_rectangle((93 if on else 143, y + 22, 234 if on else 282, y + 28), 3, fill='#eef5fa')
    for suffix, size in (('', 100), ('_100', 100), ('_80', 80)):
        buf = io.BytesIO()
        icon.resize((size, size), Image.Resampling.LANCZOS).save(buf, format='PNG')
        put('usr/share/APPLaunch/share/images/cp0-services' + suffix + '.png', buf.getvalue())
    installed_size = (sum(len(value[0]) for value in files.values()) + 1023) // 1024
    control = f'''Package: {PACKAGE}
Version: {VERSION}
Architecture: all
Section: admin
Priority: optional
Maintainer: BeatingLawrence <49538614+BeatingLawrence@users.noreply.github.com>
Depends: python3 (>= 3.9), python3-pil, python3-evdev, fonts-dejavu-core, systemd, sudo, dpkg
Installed-Size: {installed_size}
Description: Cardputer Zero app service manager
 Keyboard-driven 320x170 framebuffer UI for package-owned systemd services.
 Shows state and PID, starts/stops/restarts services, and manages autostart.
'''
    conffiles = 'etc/sudoers.d/cp0-services\n'
    control_files = {'control': (control.encode(), 0o644),
                     'conffiles': (('/' + conffiles).encode(), 0o644)}
    output.write_bytes(b'!<arch>\n' + ar_member('debian-binary', b'2.0\n') +
                       ar_member('control.tar.gz', tar_bytes(control_files)) +
                       ar_member('data.tar.gz', tar_bytes(files)))
    print(output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replace', action='store_true', help='Explicitly replace this same version during a rebuild')
    parser.add_argument('--output-dir', type=Path, help='Package destination (default: build/)')
    args = parser.parse_args()
    build(args.replace, args.output_dir)
