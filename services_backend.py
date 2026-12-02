"""Package-scoped systemd discovery and control. No UI dependencies."""
from dataclasses import dataclass, asdict
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event
import configparser
import json
import os
import re
import subprocess
import time

VERSION = '0.2.3'
READ_TIMEOUT = 30.0
CATALOG_TIMEOUT = 60.0
ACTION_TIMEOUT = 60.0
SYSTEMCTL = '/usr/bin/systemctl'
HELPER = '/usr/lib/cp0-services/control'
PROTECTED = {'applaunch.service', 'cp0-services.service'}
UNIT_RE = re.compile(r'[A-Za-z0-9_:@.\\-]+\.service\Z')
PROPERTIES = ('Id', 'Names', 'LoadState', 'ActiveState', 'SubState',
              'UnitFileState', 'MainPID', 'Description', 'FragmentPath',
              'ControlGroup', 'TriggeredBy', 'User', 'Job')
ENV = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C',
       'SYSTEMD_COLORS': '0', 'SYSTEMD_PAGER': 'cat'}


class ServiceError(RuntimeError):
    pass


class ScanCancelled(ServiceError):
    pass


def command_label(argv):
    program = Path(argv[0]).name
    operations = ('show', 'list-units', 'list-unit-files', 'start', 'stop',
                  'restart', 'enable', 'disable', '-W', '-S')
    operation = next((arg for arg in argv[1:] if arg in operations), '')
    scope = ' --user' if '--user' in argv else ''
    return (program + scope + ' ' + operation).strip()


def run(argv, timeout=READ_TIMEOUT, cancel_event=None):
    env = os.environ.copy()
    env.update(ENV)
    try:
        if cancel_event is None:
            result = subprocess.run(argv, capture_output=True, text=True,
                                    errors='replace', timeout=timeout, env=env)
        else:
            # Only read workers receive a cancellation event. Killing this
            # subprocess cancels an inspection, never a service or its job.
            if cancel_event.is_set():
                raise ScanCancelled('Refresh cancelled.')
            deadline = time.monotonic() + timeout if timeout is not None else None
            with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, errors='replace', env=env) as process:
                try:
                    while True:
                        if cancel_event.is_set():
                            raise ScanCancelled('Refresh cancelled.')
                        remaining = deadline - time.monotonic() if deadline is not None else 0.1
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(argv, timeout)
                        try:
                            stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                            result = subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
    except subprocess.TimeoutExpired as e:
        raise ServiceError(f'{command_label(argv)} timed out after {timeout:g}s. Press U to refresh.') from e
    except OSError as e:
        raise ServiceError(str(e)) from e
    if result.returncode:
        message = result.stderr.strip() or result.stdout.strip()
        raise ServiceError(message or f'Command failed ({result.returncode})')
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
        self._stamp = None

    def fingerprint(self):
        values = []
        for path in ('var/lib/dpkg/status', 'var/lib/dpkg/info',
                     'usr/share/APPLaunch/applications'):
            try:
                stat = (self.root / path).stat()
                values.append((stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
            except FileNotFoundError:
                values.append(None)
        return tuple(values)

    def refresh(self, force=False):
        stamp = self.fingerprint()
        if not force and stamp == self._stamp:
            return self
        # Find app packages first instead of reading every installed .list file.
        desktop_dir = self.root / 'usr/share/APPLaunch/applications'
        if not any(desktop_dir.glob('*.desktop')):
            self.apps, self.units, self._stamp = {}, {}, stamp
            return self
        output = self.runner(['/usr/bin/dpkg-query', '-W',
                              '-f=${binary:Package}\t${db:Status-Status}\n'], timeout=CATALOG_TIMEOUT)
        installed = {p for line in output.splitlines()
                     for p, sep, state in [line.partition('\t')]
                     if sep and state == 'installed'}
        ownership = self.runner(['/usr/bin/dpkg-query', '-S', '--',
                            '/usr/share/APPLaunch/applications/*.desktop'], timeout=CATALOG_TIMEOUT)
        candidates = set()
        for line in ownership.splitlines():
            owners, sep, path = line.partition(': ')
            if sep and str(Path(path).parent) == '/usr/share/APPLaunch/applications' and path.endswith('.desktop'):
                candidates.update(p.strip() for p in owners.split(','))
        apps, units = {}, {}
        info = self.root / 'var/lib/dpkg/info'
        for package in sorted(candidates & installed):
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
        self._stamp = stamp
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
    return {'enabled': 'On', 'disabled': 'Off', 'enabled-runtime': 'Temp',
            'masked': 'Masked', 'masked-runtime': 'Masked', 'static': 'Static',
            'indirect': 'Indirect', 'alias': 'Alias', 'linked': 'Linked',
            'linked-runtime': 'Temp', 'generated': 'Auto',
            'transient': 'Temp'}.get(state, 'N/A')


def active_label(active, sub):
    if sub == 'running':
        return 'Started'
    if active == 'failed':
        return 'Failed'
    if active == 'active' and sub == 'exited':
        return 'Completed'
    return {'inactive': 'Stopped', 'activating': 'Starting', 'deactivating': 'Stopping',
            'reloading': 'Reloading', 'active': 'Started'}.get(active, 'Unknown')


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
    job: str = ''
    stale: bool = False

    @property
    def key(self):
        return self.scope, self.name

    @property
    def status(self):
        if self.stale:
            return 'Unknown'
        return active_label(self.active, self.sub)

    @property
    def boot_text(self):
        if self.stale:
            return '?'
        return boot_label(self.boot)

    @property
    def boot_action(self):
        if self.stale:
            return None
        if self.boot in ('enabled', 'enabled-runtime'):
            return 'disable'
        if self.boot == 'disabled':
            return 'enable'
        return None

    @property
    def running(self):
        return self.active in ('active', 'activating', 'reloading', 'deactivating')

    @property
    def changing(self):
        return (self.active in ('activating', 'deactivating', 'reloading') or
                bool(self.job and self.job.split()[0] != '0'))


@dataclass(frozen=True)
class ScanResult:
    services: list
    warnings: tuple = ()
    failed_scopes: frozenset = frozenset()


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
        raise ServiceError('Invalid service scope')
    return [SYSTEMCTL] + (['--user'] if scope == 'user' else []) + ['--no-pager', '--no-ask-password']


class Manager:
    def __init__(self, index=None, runner=run):
        self.runner = runner
        self._scan_cancel = Event()
        self.reader = partial(run, cancel_event=self._scan_cancel) if runner is run else runner
        self.index = index or PackageIndex(runner=self.reader)
        self.warnings = []
        self.app_count = 0

    def cancel_scan(self):
        self._scan_cancel.set()

    def prepare_scan(self):
        # Called before the worker is submitted, so an immediate refresh/exit
        # cannot have its cancellation cleared later by a queued scan.
        self._scan_cancel.clear()

    def _records(self, scope, names):
        records = []
        for offset in range(0, len(names), 64):
            records.extend(parse_show(self.reader(ctl(scope) + [
                'show', '--all', '--property=' + ','.join(PROPERTIES), '--',
                *names[offset:offset + 64]], timeout=READ_TIMEOUT)))
        return records

    def _scope_services(self, scope):
        owned = {name for s, name in self.index.units if s == scope}
        if not owned:
            return []
        names = {name for name in owned if not name.endswith('@.service')}
        templates = {name for name in owned if name.endswith('@.service')}
        if templates:
            patterns = sorted(name.replace('@.service', '@*.service') for name in templates)
            # Include active and inactive concrete instances; never query all OS units.
            for verb in ('list-units', 'list-unit-files'):
                listing = self.reader(ctl(scope) + [verb, '--all', '--plain',
                    '--no-legend', '--type=service', '--', *patterns], timeout=READ_TIMEOUT)
                for line in listing.splitlines():
                    words = line.split()
                    if words:
                        name = words[0]
                        template = name.split('@', 1)[0] + '@.service'
                        if unit_valid(name) and '@' in name and template in templates:
                            if not name.endswith('@.service'):
                                names.add(name)
        services = {}
        for rec in self._records(scope, sorted(names)):
            name = rec.get('Id', '')
            fragment = rec.get('FragmentPath', '')
            app = self.index.owner(scope, name, fragment)
            # Show masked package units without offering control or unmasking.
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
                rec.get('LoadState', ''), rec.get('Job', ''))
            services[svc.key] = svc
        return list(services.values())

    def discover(self, refresh_packages=True, force_packages=False):
        self.warnings = []
        self.failed_scopes = set()
        if refresh_packages:
            try:
                self.index.refresh(force=force_packages)
            except (ServiceError, OSError) as exc:
                self.warnings.append('App catalog: ' + str(exc))
                self.failed_scopes.update(('system', 'user'))
                return []
        self.app_count = len(self.index.apps)
        services = []
        # An unavailable user bus must not delay the system scope or vice versa.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {scope: pool.submit(self._scope_services, scope)
                       for scope in ('system', 'user')}
            for scope, future in futures.items():
                try:
                    services.extend(future.result())
                except (ServiceError, OSError) as exc:
                    self.failed_scopes.add(scope)
                    self.warnings.append(f'{scope}: {exc}')
        return sorted(services, key=lambda s: (s.app.casefold(), s.name, s.scope))

    def scan(self, force_packages=False):
        services = self.discover(force_packages=force_packages)
        return ScanResult(services, tuple(self.warnings), frozenset(self.failed_scopes))

    def validate(self, action, scope, name):
        if action not in ('start', 'stop', 'restart', 'enable', 'disable'):
            raise ServiceError('Invalid service action')
        if not unit_valid(name) or name.lower() in PROTECTED or name.endswith('@.service'):
            raise ServiceError('This service cannot be managed')
        self.index.refresh(force=True)
        recs = self._records(scope, [name])
        rec = next((r for r in recs if r.get('Id') == name), {})
        app = self.index.owner(scope, name, rec.get('FragmentPath', ''))
        if not app or rec.get('LoadState') != 'loaded':
            raise ServiceError('The service is not loaded or does not belong to an installed app')
        if action in ('enable', 'disable'):
            state = rec.get('UnitFileState', '')
            allowed = ('disabled',) if action == 'enable' else ('enabled', 'enabled-runtime')
            if state not in allowed:
                raise ServiceError('Autostart cannot be changed in this state: ' + state)
        return rec

    def local_action(self, action, scope, name):
        rec = self.validate(action, scope, name)
        argv = ctl(scope)
        # A runtime enable needs its runtime links removed as well as the
        # persistent links. enable/disable never implicitly start/stop a unit.
        if action == 'disable' and rec.get('UnitFileState') == 'enabled-runtime':
            self.runner(argv + ['--runtime', 'disable', '--', name], timeout=ACTION_TIMEOUT)
        output = self.runner(argv + (['--no-block'] if action in ('start', 'stop', 'restart') else []) + [action, '--', name], timeout=ACTION_TIMEOUT)
        if action in ('enable', 'disable'):
            records = self._records(scope, [name])
            state = next((r.get('UnitFileState', '') for r in records
                          if r.get('Id') == name), '')
            expected = 'enabled' if action == 'enable' else 'disabled'
            if state != expected:
                raise ServiceError('Autostart is still ' + (state or 'unknown') +
                    '; check global enablement or dependencies.')
        return output

    def action(self, action, scope, name):
        if scope == 'system' and os.geteuid() != 0:
            # The root helper repeats ownership checks independently. It never
            # accepts paths, commands or package data from the caller.
            return self.runner(['/usr/bin/sudo', '-n', '--', HELPER,
                                action, scope, name], timeout=None)
        # Keep action validation separate from the background reader's index.
        worker = Manager(PackageIndex(self.index.root, self.runner), self.runner)
        return worker.local_action(action, scope, name)


def helper_main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else argv
    try:
        if os.geteuid() != 0 or len(argv) != 3 or argv[1] != 'system':
            raise ServiceError('This helper only controls system services')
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
