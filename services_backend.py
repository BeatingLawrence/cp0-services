"""Package-scoped systemd discovery and control. No UI dependencies."""
from dataclasses import dataclass, asdict
from pathlib import Path
import configparser
import json
import os
import re
import subprocess

VERSION = '0.1.0'
SYSTEMCTL = '/usr/bin/systemctl'
HELPER = '/usr/lib/cp0-services/control'
PROTECTED = {'applaunch.service', 'cp0-services.service'}
UNIT_RE = re.compile(r'[A-Za-z0-9_:@.\\-]+\.service\Z')
PROPERTIES = ('Id', 'Names', 'LoadState', 'ActiveState', 'SubState',
              'UnitFileState', 'MainPID', 'Description', 'FragmentPath',
              'ControlGroup', 'TriggeredBy', 'User')
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C',
       'SYSTEMD_COLORS': '0', 'SYSTEMD_PAGER': 'cat'}


class ServiceError(RuntimeError):
    pass


def run(argv, timeout=12):
    env = os.environ.copy()
    env.update(ENV)
    try:
        result = subprocess.run(argv, capture_output=True, text=True,
                                errors='replace', timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        raise ServiceError('Tempo scaduto; aggiorna lo stato prima di riprovare.') from e
    except OSError as e:
        raise ServiceError(str(e)) from e
    if result.returncode:
        message = result.stderr.strip() or result.stdout.strip()
        raise ServiceError(message or f'Comando fallito ({result.returncode})')
    return result.stdout


def unit_valid(name):
    return bool(UNIT_RE.fullmatch(name)) and not name.startswith('-') and len(name) <= 255


def canonical(path):
    # Debian usrmerge treats /lib and /usr/lib as one location, also in fixtures.
    return str(path).replace('/lib/systemd/', '/usr/lib/systemd/', 1) if str(path).startswith('/lib/') else str(path)


def unit_path(path):
    p = Path(canonical(path))
    if str(p.parent) == '/usr/lib/systemd/system':
        return 'system'
    if str(p.parent) == '/usr/lib/systemd/user':
        return 'user'
    # /etc units shipped by an app package are also supported.
    if str(p.parent) == '/etc/systemd/system':
        return 'system'
    if str(p.parent) == '/etc/systemd/user':
        return 'user'
    return None


def desktop_name(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        parser.read(path, encoding='utf-8')
        return parser['Desktop Entry'].get('Name', '').strip()
    except (OSError, configparser.Error, KeyError):
        return ''


@dataclass(frozen=True)
class App:
    package: str
    title: str


class PackageIndex:
    """Use dpkg ownership, never a package prefix or an executable basename."""
    def __init__(self, root=Path('/'), runner=run):
        self.root = Path(root)
        self.runner = runner
        self.apps = {}
        self.units = {}  # (scope, unit name) -> (App, package path)

    def refresh(self):
        output = self.runner(['/usr/bin/dpkg-query', '-W',
                              '-f=${binary:Package}\t${db:Status-Status}\n'])
        installed = {p for line in output.splitlines()
                     for p, sep, state in [line.partition('\t')]
                     if sep and state == 'installed'}
        apps, units = {}, {}
        info = self.root / 'var/lib/dpkg/info'
        for package in sorted(installed):
            if package.split(':')[0] in ('cp0-services', 'applaunch', 'm5stack-applaunch'):
                continue
            listing = info / (package + '.list')
            # dpkg may omit :arm64 on single-architecture .list files.
            if not listing.exists():
                listing = info / (package.split(':')[0] + '.list')
            try:
                paths = listing.read_text().splitlines()
            except FileNotFoundError:
                continue
            desktops = [p for p in paths if
                        str(Path(p).parent) == '/usr/share/APPLaunch/applications'
                        and p.endswith('.desktop') and
                        (self.root / p.lstrip('/')).is_file()]
            if not desktops:
                continue
            title = next((name for p in desktops
                          if (name := desktop_name(self.root / p.lstrip('/')))), package)
            app = App(package, title)
            apps[package] = app
            for path in paths:
                name = Path(path).name
                scope = unit_path(path)
                if scope and unit_valid(name) and name.lower() not in PROTECTED:
                    units[(scope, name)] = (app, path)
        self.apps, self.units = apps, units
        return self

    def owner(self, scope, name, fragment):
        if not unit_valid(name) or name.lower() in PROTECTED or not fragment:
            return None
        owned = self.units.get((scope, name))
        if not owned and '@' in name:
            template = name.split('@', 1)[0] + '@.service'
            owned = self.units.get((scope, template))
        if not owned:
            return None
        app, path = owned
        actual = self.root / fragment.lstrip('/')
        expected = self.root / path.lstrip('/')
        # A local override or alias must not make us control an unrelated unit.
        if canonical(fragment) != canonical(path):
            try:
                if not actual.samefile(expected):
                    return None
            except OSError:
                return None
        if not actual.is_file():
            return None
        # Reject symlinks to an unowned fragment, even if a package lists the alias.
        if actual.is_symlink():
            resolved = actual.resolve()
            try:
                relative = '/' + str(resolved.relative_to(self.root.resolve()))
            except ValueError:
                return None
            if canonical(relative) != canonical(path):
                return None
        return app


def boot_label(state):
    return {'enabled': 'SI', 'disabled': 'NO', 'enabled-runtime': 'TEMP',
            'masked': 'BLOCC.', 'masked-runtime': 'BLOCC.T', 'static': 'STATICO',
            'indirect': 'INDIR.', 'alias': 'ALIAS', 'linked': 'LINK',
            'linked-runtime': 'LINK T', 'generated': 'GENER.',
            'transient': 'TEMP'}.get(state, 'N/D')


def active_label(active, sub):
    if sub == 'running':
        return 'ATTIVO'
    if active == 'failed':
        return 'ERRORE'
    if active == 'active' and sub == 'exited':
        return 'ESEGUITO'
    return {'inactive': 'FERMO', 'activating': 'AVVIO', 'deactivating': 'STOP...',
            'reloading': 'RICARICA', 'active': 'ATTIVO'}.get(active, 'N/D')


@dataclass(frozen=True)
class Service:
    scope: str
    name: str
    package: str
    app: str
    active: str = 'unknown'
    sub: str = ''
    boot: str = ''
    pid: int = 0
    description: str = ''
    fragment: str = ''
    triggers: str = ''
    cgroup: str = ''
    load: str = ''

    @property
    def key(self):
        return self.scope, self.name

    @property
    def status(self):
        return active_label(self.active, self.sub)

    @property
    def boot_text(self):
        return boot_label(self.boot)

    @property
    def boot_action(self):
        if self.boot in ('enabled', 'enabled-runtime'):
            return 'disable'
        if self.boot == 'disabled':
            return 'enable'
        return None

    @property
    def running(self):
        return self.active in ('active', 'activating', 'reloading', 'deactivating')


def parse_show(output):
    blocks = []
    record = {}
    for line in output.splitlines() + ['']:
        if not line:
            if record:
                blocks.append(record)
                record = {}
        else:
            key, sep, value = line.partition('=')
            if sep:
                record[key] = value
    return blocks


def ctl(scope):
    if scope not in ('system', 'user'):
        raise ServiceError('Ambito non valido')
    return [SYSTEMCTL] + (['--user'] if scope == 'user' else []) + ['--no-pager', '--no-ask-password']


class Manager:
    def __init__(self, index=None, runner=run):
        self.runner = runner
        self.index = index or PackageIndex(runner=runner)
        self.warnings = []
        self.app_count = 0

    def _records(self, scope, names):
        records = []
        for offset in range(0, len(names), 64):
            records.extend(parse_show(self.runner(ctl(scope) + [
                'show', '--all', '--property=' + ','.join(PROPERTIES), '--',
                *names[offset:offset + 64]])))
        return records

    def discover(self, refresh_packages=True):
        if refresh_packages:
            self.index.refresh()
        self.warnings = []
        self.app_count = len(self.index.apps)
        services = {}
        for scope in ('system', 'user'):
            owned = {name for s, name in self.index.units if s == scope}
            if not owned:
                continue
            names = {name for name in owned if not name.endswith('@.service')}
            try:
                # Include inactive enabled instances as well as running ones.
                if any('@.service' in n for n in owned):
                    for verb in ('list-units', 'list-unit-files'):
                        listing = self.runner(ctl(scope) + [verb, '--all', '--plain',
                            '--no-legend', '--type=service'])
                        for line in listing.splitlines():
                            words = line.split()
                            if words:
                                name = words[0]
                                template = name.split('@', 1)[0] + '@.service'
                                if unit_valid(name) and '@' in name and template in owned:
                                    if not name.endswith('@.service'):
                                        names.add(name)
                for rec in self._records(scope, sorted(names)):
                    name = rec.get('Id', '')
                    fragment = rec.get('FragmentPath', '')
                    app = self.index.owner(scope, name, fragment)
                    # Masked units have no package fragment loaded. Show them, but
                    # offer no controls: unmask requires an administrator.
                    if not app and rec.get('LoadState') == 'masked' and name in owned:
                        app = self.index.units[(scope, name)][0]
                    if not app:
                        continue
                    pid = rec.get('MainPID', '0')
                    svc = Service(scope, name, app.package, app.title,
                        rec.get('ActiveState', 'unknown'), rec.get('SubState', ''),
                        rec.get('UnitFileState', ''), int(pid) if pid.isdigit() else 0,
                        rec.get('Description', ''), fragment,
                        rec.get('TriggeredBy', ''), rec.get('ControlGroup', ''),
                        rec.get('LoadState', ''))
                    services[svc.key] = svc
            except ServiceError as e:
                self.warnings.append(f'{scope}: {e}')
        return sorted(services.values(), key=lambda s: (s.app.casefold(), s.name, s.scope))

    def validate(self, action, scope, name):
        if action not in ('start', 'stop', 'restart', 'enable', 'disable'):
            raise ServiceError('Azione non valida')
        if not unit_valid(name) or name.lower() in PROTECTED or name.endswith('@.service'):
            raise ServiceError('Servizio non gestibile')
        self.index.refresh()
        recs = self._records(scope, [name])
        rec = next((r for r in recs if r.get('Id') == name), {})
        app = self.index.owner(scope, name, rec.get('FragmentPath', ''))
        if not app or rec.get('LoadState') != 'loaded':
            raise ServiceError('Il servizio non appartiene a un’app installata o non è caricato')
        if action in ('enable', 'disable'):
            state = rec.get('UnitFileState', '')
            allowed = ('disabled',) if action == 'enable' else ('enabled', 'enabled-runtime')
            if state not in allowed:
                raise ServiceError('Avvio automatico non modificabile in questo stato: ' + state)
        return rec

    def local_action(self, action, scope, name):
        rec = self.validate(action, scope, name)
        argv = ctl(scope)
        # A runtime enable needs its runtime links removed as well as the
        # persistent links. enable/disable never implicitly start/stop a unit.
        if action == 'disable' and rec.get('UnitFileState') == 'enabled-runtime':
            self.runner(argv + ['--runtime', 'disable', '--', name], timeout=100)
        output = self.runner(argv + [action, '--', name], timeout=100)
        if action in ('enable', 'disable'):
            records = self._records(scope, [name])
            state = next((r.get('UnitFileState', '') for r in records
                          if r.get('Id') == name), '')
            expected = 'enabled' if action == 'enable' else 'disabled'
            if state != expected:
                raise ServiceError('Configurazione boot ancora ' + (state or 'sconosciuta') +
                    '; potrebbe dipendere da un’abilitazione globale o da altre unità.')
        return output

    def action(self, action, scope, name):
        if scope == 'system' and os.geteuid() != 0:
            # The root helper repeats ownership checks independently. It never
            # accepts paths, commands or package data from the caller.
            return self.runner(['/usr/bin/sudo', '-n', '--', HELPER,
                                action, scope, name], timeout=110)
        return self.local_action(action, scope, name)


def helper_main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else argv
    try:
        if os.geteuid() != 0 or len(argv) != 3 or argv[1] != 'system':
            raise ServiceError('Helper riservato ai servizi di sistema')
        # No caller-controlled D-Bus address, executable search path or systemd
        # environment is used across the privilege boundary.
        os.environ.clear()
        os.environ.update(ENV)
        Manager().local_action(*argv)
        return 0
    except ServiceError as e:
        print(str(e), file=sys.stderr)
        return 1


def service_json(services):
    return [dict(asdict(s), status=s.status, boot_text=s.boot_text) for s in services]
