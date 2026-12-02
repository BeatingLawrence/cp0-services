import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import Future, ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services_backend import (PackageIndex, Manager, ServiceError, Service, ScanResult, SYSTEMCTL,
                              HELPER, helper_main, boot_label, parse_show, run, READ_TIMEOUT, CATALOG_TIMEOUT, ScanCancelled)
from services import UI, DEMO, PendingAction, REFRESH_INTERVAL
from dataclasses import replace
from threading import Event
import subprocess
import time


class Fixture:
    def __init__(self, root):
        self.root = root
        self.packages = []
        self.records = {}
        self.calls = []
        self.fail_scope = None
        self.keep_boot = False

    def put(self, path, text):
        p = self.root / path.lstrip('/')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def package(self, name, files, desktop=True, title='Demo'):
        self.packages.append(name)
        if desktop:
            path = f'/usr/share/APPLaunch/applications/{name.split(":")[0]}.desktop'
            self.put(path, '[Desktop Entry]\nName=' + title + '\nExec=/usr/bin/example\n')
            files = [path] + list(files)
        for path in files:
            if path.endswith('.service'):
                self.put(path, '[Service]\nExecStart=/usr/bin/example\n')
        self.put('/var/lib/dpkg/info/' + name + '.list', '\n'.join(files) + '\n')

    def service(self, name, scope='system', fragment=None, **changes):
        r = {'Id': name, 'FragmentPath': fragment or f'/usr/lib/systemd/{scope}/{name}',
             'LoadState': 'loaded', 'ActiveState': 'active', 'SubState': 'running',
             'UnitFileState': 'enabled', 'MainPID': '123', 'Description': 'Demo worker'}
        r.update(changes)
        self.records[(scope, name)] = r
        return r

    def run(self, args, timeout=12):
        self.calls.append(args)
        if args[0].endswith('dpkg-query'):
            if '-S' in args:
                lines = []
                for listing in (self.root / 'var/lib/dpkg/info').glob('*.list'):
                    for path in listing.read_text().splitlines():
                        if path.endswith('.desktop'):
                            lines.append(listing.stem + ': ' + path)
                return '\n'.join(lines)
            return ''.join(p + '\tinstalled\n' for p in self.packages)
        if args[0] != SYSTEMCTL:
            raise AssertionError(args)
        scope = 'user' if '--user' in args else 'system'
        if scope == self.fail_scope:
            raise ServiceError('Failed to connect to bus')
        if 'show' in args:
            names = args[args.index('--') + 1:]
            return '\n\n'.join('\n'.join(k + '=' + v for k, v in self.records[(scope, n)].items())
                                for n in names if (scope, n) in self.records) + '\n'
        if 'list-units' in args or 'list-unit-files' in args:
            return '\n'.join(name + ' loaded active running Demo' for s, name in self.records if s == scope)
        if 'enable' in args or 'disable' in args:
            name = args[-1]
            if not self.keep_boot:
                self.records[(scope, name)]['UnitFileState'] = 'enabled' if 'enable' in args else 'disabled'
            return ''
        if any(verb in args for verb in ('start', 'stop', 'restart')):
            return ''
        raise AssertionError(args)


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fx = Fixture(self.root)
        self.fx.package('store-app:arm64', ['/lib/systemd/system/worker.service'], title='Store App')
        self.fx.service('worker.service', fragment='/lib/systemd/system/worker.service')
        self.fx.package('os-core', ['/lib/systemd/system/ssh.service'], desktop=False)
        self.fx.service('ssh.service', fragment='/lib/systemd/system/ssh.service')
        self.index = PackageIndex(self.root, self.fx.run)
        self.manager = Manager(self.index, self.fx.run)

    def tearDown(self):
        self.temp.cleanup()

    def mutations(self):
        return [c for c in self.fx.calls if any(a in c for a in ('start', 'stop', 'restart', 'enable', 'disable'))]

    def test_only_app_owned_units_and_installed_packages(self):
        self.fx.package('removed', ['/lib/systemd/system/gone.service'])
        self.fx.packages.remove('removed')
        self.fx.service('gone.service', fragment='/lib/systemd/system/gone.service')
        self.fx.package('cp0-services', ['/lib/systemd/system/cp0-services.service'])
        self.fx.service('cp0-services.service', fragment='/lib/systemd/system/cp0-services.service')
        services = self.manager.discover()
        self.assertEqual([s.name for s in services], ['worker.service'])
        self.assertEqual(services[0].app, 'Store App')
        self.assertEqual(services[0].pid, 123)
        self.assertEqual(self.mutations(), [])

    def test_inactive_and_user_services_visible(self):
        self.fx.package('other-app', ['/usr/lib/systemd/user/notifier.service'])
        self.fx.service('notifier.service', scope='user', ActiveState='inactive', SubState='dead', MainPID='0', UnitFileState='disabled')
        services = self.manager.discover()
        user = next(s for s in services if s.scope == 'user')
        self.assertEqual((user.status, user.boot_text, user.boot_action), ('Stopped', 'Off', 'enable'))

    def test_templates_include_concrete_inactive_instances(self):
        self.fx.package('workers', ['/usr/lib/systemd/system/job@.service'])
        self.fx.service('job@demo.service', fragment='/usr/lib/systemd/system/job@.service', ActiveState='inactive')
        names = {s.name for s in self.manager.discover()}
        self.assertIn('job@demo.service', names)
        self.assertNotIn('job@.service', names)

    def test_missing_user_bus_does_not_hide_system_services(self):
        self.fx.package('other-app', ['/usr/lib/systemd/user/notifier.service'])
        self.fx.fail_scope = 'user'
        self.assertEqual([s.name for s in self.manager.discover()], ['worker.service'])
        self.assertIn('user:', self.manager.warnings[0])

    def test_overridden_unit_is_rejected(self):
        self.fx.put('/etc/systemd/system/worker.service', '[Service]\nExecStart=/usr/sbin/sshd\n')
        self.fx.records[('system', 'worker.service')]['FragmentPath'] = '/etc/systemd/system/worker.service'
        self.assertEqual(self.manager.discover(), [])
        with self.assertRaises(ServiceError):
            self.manager.local_action('stop', 'system', 'worker.service')
        self.assertEqual(self.mutations(), [])

    def test_symlink_alias_to_unrelated_service_is_rejected(self):
        link = self.root / 'lib/systemd/system/worker.service'
        link.unlink()
        link.symlink_to(link.with_name('ssh.service'))
        self.assertEqual(self.manager.discover(), [])
        with self.assertRaises(ServiceError):
            self.manager.local_action('restart', 'system', 'worker.service')
        self.assertEqual(self.mutations(), [])

    def test_package_removed_before_action_is_rechecked(self):
        self.manager.discover()
        self.fx.packages.remove('store-app:arm64')
        with self.assertRaises(ServiceError):
            self.manager.local_action('stop', 'system', 'worker.service')
        self.assertEqual(self.mutations(), [])

    def test_stop_restart_and_enable_have_one_literal_target(self):
        for action in ('stop', 'restart', 'disable', 'enable'):
            self.manager.local_action(action, 'system', 'worker.service')
            command = self.mutations()[-1]
            self.assertEqual(command[-3:], [action, '--', 'worker.service'])
            self.assertNotIn('--now', command)
            self.assertNotIn('--user', command)

    def test_enabled_runtime_is_not_reported_as_boot_enabled(self):
        rec = self.fx.records[('system', 'worker.service')]
        rec['UnitFileState'] = 'enabled-runtime'
        self.assertEqual(self.manager.discover()[0].boot_text, 'Temp')
        self.manager.local_action('disable', 'system', 'worker.service')
        self.assertIn('--runtime', self.mutations()[0])
        self.assertEqual(len(self.mutations()), 2)

    def test_global_enable_does_not_report_disable_success(self):
        self.fx.keep_boot = True
        with self.assertRaisesRegex(ServiceError, 'still enabled'):
            self.manager.local_action('disable', 'system', 'worker.service')

    def test_static_and_masked_are_not_toggleable(self):
        rec = self.fx.records[('system', 'worker.service')]
        for state in ('static', 'indirect', 'masked', 'generated', 'transient'):
            rec['UnitFileState'] = state
            with self.assertRaises(ServiceError):
                self.manager.local_action('enable', 'system', 'worker.service')
        rec.update(LoadState='masked', FragmentPath='/dev/null', UnitFileState='masked')
        service = self.manager.discover()[0]
        self.assertEqual(service.boot_text, 'Masked')
        self.assertIsNone(service.boot_action)
        with self.assertRaises(ServiceError):
            self.manager.local_action('start', 'system', 'worker.service')
        self.assertEqual(self.mutations(), [])

    def test_injection_and_unrelated_services_rejected(self):
        for name in ('ssh.service', 'APPLaunch.service', '--all', '*.service',
                     'worker.service;reboot', 'worker.service\nssh.service',
                     '../worker.service', 'job@.service'):
            with self.subTest(name=name), self.assertRaises(ServiceError):
                self.manager.local_action('stop', 'system', name)
        for action in ('reboot', 'daemon-reload', 'unmask', 'edit', 'stop --all'):
            with self.assertRaises(ServiceError):
                self.manager.local_action(action, 'system', 'worker.service')
        self.assertEqual(self.mutations(), [])

    def test_user_commands_remain_user_scoped(self):
        self.fx.package('other-app', ['/usr/lib/systemd/user/notifier.service'])
        self.fx.service('notifier.service', scope='user')
        with patch('os.geteuid', return_value=1000):
            self.manager.action('restart', 'user', 'notifier.service')
        self.assertIn('--user', self.mutations()[-1])

    def test_system_actions_use_only_the_restricted_helper(self):
        captured = []
        manager = Manager(runner=lambda args, timeout: captured.append(args))
        with patch('os.geteuid', return_value=1000):
            manager.action('stop', 'system', 'worker.service')
        self.assertEqual(captured, [['/usr/bin/sudo', '-n', '--', HELPER, 'stop', 'system', 'worker.service']])

    def test_denied_system_action_does_not_fall_back_to_direct_control(self):
        calls = []
        def denied(args, timeout):
            calls.append(args)
            raise ServiceError('sudo: a password is required')
        manager = Manager(runner=denied)
        with patch('os.geteuid', return_value=1000), patch.object(manager, 'local_action') as direct:
            with self.assertRaisesRegex(ServiceError, 'password is required'):
                manager.action('stop', 'system', 'worker.service')
        direct.assert_not_called()
        self.assertEqual(calls, [['/usr/bin/sudo', '-n', '--', HELPER, 'stop', 'system', 'worker.service']])

    def test_helper_clears_caller_environment(self):
        with patch.dict(os.environ, {'DBUS_SYSTEM_BUS_ADDRESS': 'untrusted', 'PYTHONPATH': '/tmp/untrusted'}), \
             patch('os.geteuid', return_value=0), patch('services_backend.Manager') as mock:
            self.assertEqual(helper_main(['stop', 'system', 'worker.service']), 0)
            self.assertNotIn('DBUS_SYSTEM_BUS_ADDRESS', os.environ)
            self.assertNotIn('PYTHONPATH', os.environ)
            mock.return_value.local_action.assert_called_once_with('stop', 'system', 'worker.service')

    def test_helper_rejects_wrong_scope_and_argument_count(self):
        with patch('os.geteuid', return_value=0), patch('services_backend.Manager') as mock:
            for args in ([], ['stop', 'user', 'worker.service'], ['stop', 'system', 'worker.service', 'ssh.service']):
                self.assertEqual(helper_main(args), 1)
            mock.assert_not_called()

    def test_exited_oneshot_not_shown_as_running_process(self):
        rec = self.fx.records[('system', 'worker.service')]
        rec.update(ActiveState='active', SubState='exited', MainPID='0')
        self.assertEqual(self.manager.discover()[0].status, 'Completed')

    def test_unchanged_catalog_is_cached_but_actions_revalidate(self):
        self.manager.discover()
        first = sum(c[0].endswith('dpkg-query') for c in self.fx.calls)
        self.manager.discover()
        self.assertEqual(sum(c[0].endswith('dpkg-query') for c in self.fx.calls), first)
        self.manager.local_action('stop', 'system', 'worker.service')
        self.assertGreater(sum(c[0].endswith('dpkg-query') for c in self.fx.calls), first)
        command = self.mutations()[-1]
        self.assertIn('--no-block', command)

    def test_only_app_package_file_lists_are_read(self):
        for number in range(25):
            self.fx.package('system-' + str(number), ['/usr/share/doc/system-' + str(number)], desktop=False)
        read = []
        original = Path.read_text
        def tracked(path, *args, **kwargs):
            # The fake dpkg search necessarily reads fixtures. Count only the
            # package-index caller, not our stand-in for the C dpkg database.
            import inspect
            if inspect.currentframe().f_back.f_code.co_filename.endswith('services_backend.py'):
                read.append(path.name)
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', tracked):
            self.manager.discover()
        self.assertEqual([p for p in read if p.endswith('.list')], ['store-app:arm64.list'])

    def test_slow_reads_have_no_short_shared_scope_deadline(self):
        self.fx.package('workers', ['/usr/lib/systemd/system/job@.service'])
        self.index.refresh()
        elapsed = [0.0]
        timeouts = []
        def slow_read(args, timeout):
            timeouts.append(timeout)
            elapsed[0] += 20
            return self.fx.run(args, timeout)
        self.manager.reader = slow_read
        with patch('services_backend.time.monotonic', side_effect=lambda: elapsed[0]):
            services = self.manager._scope_services('system')
        self.assertEqual([s.name for s in services], ['worker.service'])
        self.assertEqual(timeouts, [30, 30, 30])
        self.assertEqual(elapsed[0], 60)

    def test_slow_catalog_commands_have_independent_sixty_second_limits(self):
        elapsed = [0.0]
        timeouts = []
        def slow_catalog(args, timeout):
            timeouts.append(timeout)
            elapsed[0] += 40
            return self.fx.run(args, timeout)
        self.index.runner = slow_catalog
        with patch('services_backend.time.monotonic', side_effect=lambda: elapsed[0]):
            self.index.refresh()
        self.assertIn('store-app:arm64', self.index.apps)
        self.assertEqual(timeouts, [60, 60])

    def test_action_helper_is_not_cut_off_before_its_internal_checks_finish(self):
        calls = []
        def capture(args, timeout):
            calls.append((args, timeout))
            return ''
        manager = Manager(runner=capture)
        manager.cancel_scan()
        with patch('os.geteuid', return_value=1000):
            manager.action('stop', 'system', 'worker.service')
        self.assertEqual(calls[0][0][-3:], ['stop', 'system', 'worker.service'])
        self.assertIsNone(calls[0][1])

    def test_scan_timeout_identifies_the_command_and_refresh_key(self):
        self.assertEqual(READ_TIMEOUT, 30)
        self.assertEqual(CATALOG_TIMEOUT, 60)
        with patch('services_backend.subprocess.run', side_effect=subprocess.TimeoutExpired(['systemctl'], 30)):
            with self.assertRaisesRegex(ServiceError, r'systemctl --user show timed out after 30s.*Press U'):
                run([SYSTEMCTL, '--user', 'show', '--', 'worker.service'])

    def test_cancel_read_terminates_only_the_inspection_process(self):
        cancelled, started = Event(), Event()
        processes = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            processes.append(process)
            started.set()
            return process
        with ThreadPoolExecutor(max_workers=1) as pool, patch('services_backend.subprocess.Popen', side_effect=spawn):
            future = pool.submit(run, [sys.executable, '-c', 'import time; time.sleep(20)'], 30, cancelled)
            try:
                self.assertTrue(started.wait(2))
                cancelled.set()
                with self.assertRaises(ScanCancelled):
                    future.result(timeout=2)
                self.assertIsNotNone(processes[0].poll())
            finally:
                cancelled.set()

    def test_cancelled_scan_does_not_clear_its_own_cancellation(self):
        manager = Manager()
        manager.prepare_scan()
        manager.cancel_scan()
        with self.assertRaises(ScanCancelled):
            manager.reader([sys.executable, '-c', 'raise SystemExit(99)'])
        manager.prepare_scan()
        self.assertEqual(manager.reader([sys.executable, '-c', 'print("ready")']).strip(), 'ready')



class ManualExecutor:
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        future = Future()
        self.jobs.append((fn, args, future))
        return future

    def shutdown(self, **kwargs):
        for _, _, future in self.jobs:
            if not future.done():
                future.cancel()


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class UITests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.ui = UI(demo=True, clock=self.clock)
        self.ui.scan_executor.shutdown()
        self.ui.action_executor.shutdown()
        self.ui.scan_executor = ManualExecutor()
        self.ui.action_executor = ManualExecutor()
        self.ui.demo = False
        self.ui.loaded = True
        self.ui.next_scan_at = 105

    def tearDown(self):
        self.ui.close()

    def scan(self, services, warnings=(), failed=frozenset()):
        self.ui.refresh()
        self.ui.scan_future.set_result(ScanResult(services, warnings, failed))
        self.ui.tick()

    def accept_action(self, svc=DEMO[0]):
        self.ui.pending[svc.key].future.set_result('')
        self.ui.tick()

    def test_s_toggles_start_and_stop_immediately(self):
        self.ui.key('KEY_S')
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Stopping')
        fn, args, _ = self.ui.action_executor.jobs[0]
        self.assertEqual(args, ('stop', 'system', 'filesync.service'))
        self.ui.key('KEY_X')
        self.ui.key('KEY_S')
        self.assertEqual(self.ui.display_status(DEMO[1]), 'Starting')
        self.assertEqual(self.ui.action_executor.jobs[1][1], ('start', 'system', 'usbbridge.service'))
        self.assertEqual(self.ui.page, 'list')

    def test_stop_transition_waits_for_confirmed_systemd_result(self):
        self.ui.key('KEY_S')
        self.accept_action()
        stopping = replace(DEMO[0], active='deactivating', sub='stop-sigterm', job='42')
        self.scan([stopping, *DEMO[1:]])
        self.assertEqual(self.ui.display_status(stopping), 'Stopping')
        stopped = replace(DEMO[0], active='inactive', sub='dead', pid=0, job='0')
        self.scan([stopped, *DEMO[1:]])
        self.assertEqual(self.ui.display_status(stopped), 'Stopped')
        self.assertNotIn(DEMO[0].key, self.ui.pending)
        self.ui.key('KEY_S')
        self.assertEqual(self.ui.display_status(stopped), 'Starting')
        self.accept_action()
        self.scan(DEMO)
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Started')

    def test_restart_does_not_finish_while_systemd_job_is_queued(self):
        self.ui.key('KEY_R')
        self.accept_action()
        self.scan([replace(DEMO[0], job='77'), *DEMO[1:]])
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Restarting')
        self.scan([replace(DEMO[0], job='0'), *DEMO[1:]])
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Started')

    def test_scan_in_progress_does_not_disable_controls(self):
        self.ui.refresh()
        self.assertFalse(self.ui.scan_future.done())
        self.ui.key('KEY_S')
        self.assertEqual(self.ui.action_executor.jobs[0][1][0], 'stop')
        self.ui.key('KEY_X')
        self.assertEqual(self.ui.current.key, DEMO[1].key)
        self.ui.key('KEY_R')
        self.assertEqual(len(self.ui.action_executor.jobs), 2)

    def test_scan_started_before_command_cannot_clear_transition(self):
        self.ui.refresh()
        old_future = self.ui.scan_future
        self.ui.key('KEY_R')
        self.accept_action()
        old_future.set_result(ScanResult(DEMO))
        self.ui.tick()
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Restarting')
        self.assertIn(DEMO[0].key, self.ui.pending)
        self.assertIsNot(self.ui.scan_future, old_future)
        self.ui.scan_future.set_result(ScanResult(DEMO))
        self.ui.tick()
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Started')

    def test_polling_is_silent_and_uses_five_seconds(self):
        self.ui.services = sorted(DEMO, key=lambda s: (s.app.casefold(), s.name, s.scope))
        before = self.ui.render().tobytes()
        self.clock.now = 104.9
        self.ui.tick()
        self.assertIsNone(self.ui.scan_future)
        self.clock.now = 105
        self.ui.tick()
        self.assertIsNotNone(self.ui.scan_future)
        self.assertEqual(before, self.ui.render().tobytes())
        self.clock.now = 107
        self.ui.scan_future.set_result(ScanResult(DEMO))
        self.ui.tick()
        self.assertEqual(self.ui.next_scan_at, 110)
        self.assertEqual(before, self.ui.render().tobytes())
        self.assertEqual(REFRESH_INTERVAL, 5)

    def test_boot_changes_only_boot_column(self):
        self.ui.key('KEY_B')
        self.assertEqual(self.ui.display_boot(DEMO[0]), 'Off...')
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Started')
        self.accept_action()
        self.scan([replace(DEMO[0], boot='disabled'), *DEMO[1:]])
        self.assertEqual(self.ui.display_boot(self.ui.current), 'Off')
        self.assertEqual(self.ui.current.status, 'Started')
        self.ui.key('KEY_B')
        self.assertEqual(self.ui.action_executor.jobs[-1][1][0], 'enable')

    def test_static_boot_and_masked_service_show_real_errors(self):
        self.ui.selected = 3
        self.ui.key('KEY_B')
        self.assertEqual(self.ui.page, 'errors')
        self.assertIn('Static', self.ui.errors[0])
        self.assertFalse(self.ui.action_executor.jobs)
        self.ui.key('KEY_ESC')
        self.ui.services = [replace(DEMO[0], load='masked', boot='masked')]
        self.ui.selected = 0
        self.ui.key('KEY_S')
        self.assertIn('masked', self.ui.errors[0])
        self.assertFalse(self.ui.action_executor.jobs)

    def test_duplicate_keys_cannot_submit_same_operation_twice(self):
        self.ui.key('KEY_R')
        self.ui.key('KEY_R')
        self.ui.key('KEY_S')
        self.ui.key('KEY_B')
        self.assertEqual(len(self.ui.action_executor.jobs), 1)

    def test_failed_scope_preserves_rows_as_unknown(self):
        self.scan([DEMO[2]], ('system: timed out',), frozenset(('system',)))
        svc = next(s for s in self.ui.services if s.key == DEMO[0].key)
        self.assertTrue(svc.stale)
        self.assertEqual(svc.status, 'Unknown')
        self.assertEqual(svc.boot_text, '?')
        self.ui.key('KEY_S')
        self.assertIn('state unavailable', self.ui.errors[0])
        self.assertFalse(self.ui.action_executor.jobs)
        self.scan(DEMO)
        self.assertFalse(any(s.stale for s in self.ui.services))

    def test_failure_remains_readable_after_refresh(self):
        self.ui.key('KEY_S')
        self.ui.pending[DEMO[0].key].future.set_exception(ServiceError('sudo: a password is required'))
        self.ui.tick()
        self.assertEqual(self.ui.page, 'errors')
        self.scan(DEMO)
        self.assertIn('password', self.ui.errors[0])
        self.assertNotIn(DEMO[0].key, self.ui.pending)
        self.assertEqual(self.ui.display_status(DEMO[0]), 'Started')

    def test_slow_stop_is_not_failed_by_an_app_lifecycle_deadline(self):
        self.ui.key('KEY_S')
        self.accept_action()
        self.clock.now += 181
        stopping = replace(DEMO[0], active='deactivating', sub='stop-sigterm', job='42')
        self.scan([stopping, *DEMO[1:]])
        self.assertIn(DEMO[0].key, self.ui.pending)
        self.assertEqual(self.ui.display_status(stopping), 'Stopping')
        self.assertFalse(self.ui.errors)
        self.ui.key('KEY_X')
        self.assertNotEqual(self.ui.current.key, DEMO[0].key)
        stopped = replace(DEMO[0], active='inactive', sub='dead', pid=0, job='0')
        self.scan([stopped, *DEMO[1:]])
        self.assertNotIn(DEMO[0].key, self.ui.pending)
        self.assertEqual(self.ui.display_status(stopped), 'Stopped')

    def test_forced_refresh_is_available_from_error_page_and_clears_old_error_on_success(self):
        self.ui._error('Old timeout')
        self.ui.key('KEY_U')
        self.assertEqual(self.ui.page, 'list')
        self.assertTrue(self.ui.scan_executor.jobs[-1][1][0])
        revision = self.ui.revision
        self.ui.scan_future.set_result(ScanResult(DEMO))
        self.ui.tick()
        self.assertFalse(self.ui.errors)
        self.assertEqual(self.ui.last_failure, '')
        self.assertGreater(self.ui.revision, revision)

    def test_forced_refresh_cancels_only_old_scan_and_rebuilds_catalog(self):
        self.ui.refresh()
        old_future = self.ui.scan_future
        self.ui.key('KEY_R')
        action_future = self.ui.pending[DEMO[0].key].future
        before = list(self.ui.services)
        self.ui.key('KEY_U')
        self.ui.key('KEY_U')
        self.assertTrue(self.ui.manager._scan_cancel.is_set())
        self.assertFalse(action_future.cancelled())
        old_future.set_result(ScanResult([], ('Cancelled read',), frozenset(('system', 'user'))))
        self.ui.tick()
        self.assertEqual(self.ui.services, before)
        self.assertFalse(self.ui.errors)
        self.assertFalse(self.ui.manager._scan_cancel.is_set())
        self.assertEqual(len(self.ui.scan_executor.jobs), 2)
        self.assertTrue(self.ui.scan_executor.jobs[-1][1][0])
        self.assertIn(DEMO[0].key, self.ui.pending)
        self.assertFalse(action_future.cancelled())

    def test_failed_forced_refresh_preserves_actual_diagnostics(self):
        self.ui.key('KEY_U')
        self.ui.scan_future.set_result(ScanResult([], ('systemctl show timed out after 30s',), frozenset(('system', 'user'))))
        self.ui.tick()
        self.assertIn('30s', self.ui.errors[0])
        self.assertTrue(all(s.stale for s in self.ui.services))

    def test_refresh_preserves_selection_and_handles_removal(self):
        self.ui.selected = 1
        self.scan([DEMO[2], DEMO[1], DEMO[0]])
        self.assertEqual(self.ui.current.key, DEMO[1].key)
        self.scan([])
        self.assertIsNone(self.ui.current)
        self.ui.key('KEY_R')
        self.assertFalse(self.ui.pending)

    def test_escape_short_back_long_exit(self):
        self.ui.page = 'detail'
        self.ui.escape_event(1, 10)
        self.ui.escape_event(0, 10.1)
        self.assertEqual(self.ui.page, 'list')
        self.assertFalse(self.ui.quit)
        self.ui.escape_event(1, 20)
        self.ui.tick(21.1)
        self.assertTrue(self.ui.quit)

    def test_render_list_uses_four_rows_and_one_footer(self):
        import services
        drawn = []
        from PIL import ImageDraw
        real = ImageDraw.ImageDraw.text
        def capture(draw, xy, text, *args, **kwargs):
            drawn.append((xy, text))
            return real(draw, xy, text, *args, **kwargs)
        with patch.object(ImageDraw.ImageDraw, 'text', capture):
            self.ui.render()
        labels = [text for _, text in drawn]
        self.assertTrue(all(s.app in labels for s in DEMO))
        footer = [text for (_, y), text in drawn if y > 152]
        self.assertEqual(footer, ['S Start/Stop   R Restart   B Boot   U Refresh'])
        self.assertFalse(any('scan' in text.lower() or 'wait' in text.lower() for text in labels))

    def test_render_all_pages_at_native_resolution(self):
        for page in ('list', 'detail', 'errors'):
            self.ui.page = page
            self.ui.errors = ['x' * 400]
            self.assertEqual(self.ui.render().size, (320, 170))
        self.ui.page = 'list'
        self.ui.services = []
        self.assertEqual(self.ui.render().size, (320, 170))

    def test_real_background_scan_does_not_queue_commands_behind_it(self):
        read_started = Event()
        release_read = Event()
        command_sent = Event()
        class BlockingManager:
            def scan(self, force=False):
                read_started.set()
                if not release_read.wait(2):
                    raise AssertionError('Test did not release its scan')
                return ScanResult(DEMO)
            def action(self, *args):
                command_sent.set()
        ui = UI(BlockingManager())
        try:
            self.assertTrue(read_started.wait(1))
            ui.services = list(DEMO)
            ui.key('KEY_S')
            self.assertTrue(command_sent.wait(0.5), 'A read scan blocked a service command')
            self.assertFalse(ui.scan_future.done())
            self.assertEqual(ui.display_status(DEMO[0]), 'Stopping')
        finally:
            release_read.set()
            ui.close()



if __name__ == '__main__':
    unittest.main()
