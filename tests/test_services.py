import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import Future

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services_backend import (PackageIndex, Manager, ServiceError, Service, SYSTEMCTL,
                              HELPER, helper_main, boot_label, parse_show)
from services import UI, DEMO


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
        self.assertEqual((user.status, user.boot_text, user.boot_action), ('FERMO', 'NO', 'enable'))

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
        self.assertEqual(self.manager.discover()[0].boot_text, 'TEMP')
        self.manager.local_action('disable', 'system', 'worker.service')
        self.assertIn('--runtime', self.mutations()[0])
        self.assertEqual(len(self.mutations()), 2)

    def test_global_enable_does_not_report_disable_success(self):
        self.fx.keep_boot = True
        with self.assertRaisesRegex(ServiceError, 'ancora enabled'):
            self.manager.local_action('disable', 'system', 'worker.service')

    def test_static_and_masked_are_not_toggleable(self):
        rec = self.fx.records[('system', 'worker.service')]
        for state in ('static', 'indirect', 'masked', 'generated', 'transient'):
            rec['UnitFileState'] = state
            with self.assertRaises(ServiceError):
                self.manager.local_action('enable', 'system', 'worker.service')
        rec.update(LoadState='masked', FragmentPath='/dev/null', UnitFileState='masked')
        service = self.manager.discover()[0]
        self.assertEqual(service.boot_text, 'BLOCC.')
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
        self.assertEqual(self.manager.discover()[0].status, 'ESEGUITO')


class UITests(unittest.TestCase):
    def setUp(self):
        self.ui = UI(demo=True)

    def tearDown(self):
        self.ui.close()

    def test_confirmation_defaults_to_cancel_and_is_bound_to_service(self):
        self.ui.key('KEY_S')
        self.assertFalse(self.ui.yes)
        self.assertEqual(self.ui.confirm[1], DEMO[0])
        with patch.object(self.ui, 'perform') as perform:
            self.ui.key('KEY_ENTER')
            perform.assert_not_called()
            self.ui.key('KEY_R')
            self.ui.key('KEY_C')
            self.ui.key('KEY_ENTER')
            perform.assert_called_once_with('restart', DEMO[0])

    def test_boot_control_is_separate_from_process_control(self):
        self.ui.key('KEY_B')
        self.assertEqual(self.ui.confirm[0], 'disable')
        self.ui.key('KEY_ESC')
        self.ui.key('KEY_X')
        self.ui.key('KEY_B')
        self.assertEqual(self.ui.confirm[0], 'enable')
        self.ui.key('KEY_ESC')
        self.ui.selected = 3
        self.ui.key('KEY_B')
        self.assertIsNone(self.ui.confirm)
        self.assertIn('STATICO', self.ui.notice)

    def test_escape_short_back_long_exit(self):
        self.ui.page = 'detail'
        self.ui.escape_event(1, 10)
        self.ui.escape_event(0, 10.1)
        self.assertEqual(self.ui.page, 'list')
        self.assertFalse(self.ui.quit)
        self.ui.escape_event(1, 20)
        self.ui.tick(21.1)
        self.assertTrue(self.ui.quit)

    def test_no_actions_during_background_operation(self):
        self.ui.future = Future()
        self.ui.request('stop')
        self.assertIsNone(self.ui.confirm)
        self.ui.future.cancel()
        self.ui.future = None

    def test_failure_remains_readable_after_refresh(self):
        self.ui.future = Future()
        self.ui.future.set_exception(ServiceError('sudo: a password is required'))
        self.ui.operation = 'Stop'
        self.ui.tick(10)
        self.ui.future = Future()
        self.ui.future.set_result(DEMO)
        self.ui.operation = 'refresh'
        self.ui.tick(11)
        self.assertIn('password', self.ui.errors[0])
        self.ui.key('KEY_I')
        self.assertEqual(self.ui.page, 'errors')

    def test_refresh_preserves_selection_and_handles_removal(self):
        self.ui.selected = 1
        self.ui.future = Future()
        self.ui.future.set_result([DEMO[2], DEMO[1], DEMO[0]])
        self.ui.tick(10)
        self.assertEqual(self.ui.current.key, DEMO[1].key)
        self.ui.future = Future()
        self.ui.future.set_result([])
        self.ui.tick(11)
        self.assertIsNone(self.ui.current)
        self.ui.key('KEY_R')
        self.assertIsNone(self.ui.confirm)

    def test_render_all_pages_at_native_resolution(self):
        for page in ('list', 'detail', 'help', 'errors'):
            self.ui.page = page
            self.ui.errors = ['x' * 400]
            im = self.ui.render()
            self.assertEqual(im.size, (320, 170))
        self.ui.page = 'list'
        self.ui.key('KEY_S')
        self.assertEqual(self.ui.render().size, (320, 170))
        self.ui.key('KEY_ESC')
        self.ui.services = []
        self.assertEqual(self.ui.render().size, (320, 170))


if __name__ == '__main__':
    unittest.main()
