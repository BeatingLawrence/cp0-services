#!/usr/bin/env python3
"""Services: keyboard-first 320 x 170 framebuffer app for Cardputer Zero."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import lru_cache
import ctypes as C
import os
from pathlib import Path
import select
import signal
import struct
import time

from services_backend import Manager, Service, ServiceError, ScanResult, VERSION, service_json

ESC_HOLD = 1.0
REFRESH_INTERVAL = 5.0
VISIBLE_ROWS = 4
DEMO = [
    Service('system', 'filesync.service', 'example-filesync', 'File Sync',
            'active', 'running', 'enabled', 1432, 'File synchronization'),
    Service('system', 'usbbridge.service', 'example-usbbridge', 'USB Bridge',
            'inactive', 'dead', 'disabled', 0, 'USB connection service'),
    Service('user', 'notifier.service', 'example-notifier', 'Notifier',
            'failed', 'failed', 'enabled', 0, 'Notification worker'),
    Service('system', 'indexer.service', 'example-indexer', 'Indexer',
            'active', 'exited', 'static', 0, 'One-shot index update'),
]


@lru_cache(maxsize=8)
def font(size, bold=False):
    from PIL import ImageFont
    names = [
        '/usr/share/fonts/truetype/dejavu/DejaVuSans' + ('-Bold' if bold else '') + '.ttf',
        '/usr/share/APPLaunch/share/font/DejaVuSans.ttf',
        '/System/Library/Fonts/Supplemental/Arial' + (' Bold' if bold else '') + '.ttf',
    ]
    for path in names:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


@dataclass
class PendingAction:
    action: str
    service: Service
    future: object
    requested_at: float
    accepted_epoch: int = -1


class UI:
    def __init__(self, manager=None, demo=False, clock=time.monotonic):
        self.manager = manager or Manager()
        self.demo = demo
        self.clock = clock
        self.services = list(DEMO) if demo else []
        self.selected = 0
        self.page = 'list'
        self.errors = []
        self.scan_warnings = ()
        self.last_failure = ''
        self.error_page = 0
        self.quit = False
        self.esc_since = None
        self.scan_executor = ThreadPoolExecutor(max_workers=1)
        self.action_executor = ThreadPoolExecutor(max_workers=2)
        self.scan_future = None
        self.scan_epoch = 0
        self.scan_forced = False
        self.discard_scan = False
        self.epoch = 0
        self.pending = {}
        self.next_scan_at = 0.0
        self.loaded = demo
        self.revision = 0
        self.force_scan = False
        if not demo:
            self.refresh()

    @property
    def current(self):
        if self.services:
            return self.services[min(self.selected, len(self.services) - 1)]
        return None

    def refresh(self, force=False):
        if self.demo:
            return
        self.force_scan = self.force_scan or force
        if self.scan_future is not None:
            if force:
                # Abort only the read-only inspection. Service commands use
                # independent workers and must never be cancelled by refresh.
                self.discard_scan = True
                cancel = getattr(self.manager, 'cancel_scan', None)
                if cancel:
                    cancel()
            return
        self.scan_epoch = self.epoch
        self.scan_forced = self.force_scan
        self.discard_scan = False
        prepare = getattr(self.manager, 'prepare_scan', None)
        if prepare:
            prepare()
        self.scan_future = self.scan_executor.submit(self.manager.scan, self.force_scan)
        self.force_scan = False
        self.next_scan_at = self.clock() + REFRESH_INTERVAL

    def _error(self, message):
        self.last_failure = message
        self.errors = [message, *self.scan_warnings]
        self.error_page = 0
        self.page = 'errors'
        self.revision += 1

    def _apply_scan(self, result, epoch):
        key = self.current.key if self.current else None
        before = (self.services, self.scan_warnings, self.loaded)
        services = {s.key: s for s in result.services}
        # Preserve failed scopes as unknown instead of dropping rows or claiming
        # that a service stopped when its manager is temporarily unreachable.
        for old in self.services:
            if old.scope in result.failed_scopes:
                services[old.key] = replace(old, stale=True)
        self.services = sorted(services.values(), key=lambda s: (s.app.casefold(), s.name, s.scope))
        self.selected = next((i for i, s in enumerate(self.services) if s.key == key),
                             min(self.selected, max(0, len(self.services) - 1)))
        self.loaded = True
        self.scan_warnings = result.warnings
        self.errors = ([self.last_failure] if self.last_failure else []) + list(result.warnings)
        if before != (self.services, self.scan_warnings, self.loaded):
            self.revision += 1
        for key, pending in list(self.pending.items()):
            # A scan already in flight when a command was sent cannot confirm
            # its result. Only accept snapshots started after command acceptance.
            if pending.accepted_epoch < 0 or epoch < pending.accepted_epoch:
                continue
            if pending.service.scope in result.failed_scopes:
                continue
            svc = services.get(key)
            if svc is None:
                del self.pending[key]
                self._error(pending.service.name + ': the service is no longer available.')
            elif pending.action in ('enable', 'disable'):
                expected = 'enabled' if pending.action == 'enable' else 'disabled'
                del self.pending[key]
                self.revision += 1
                if svc.boot != expected:
                    self._error(svc.name + ': autostart is ' + (svc.boot or 'unknown') + '.')
            elif not svc.changing and svc.active in ('active', 'inactive', 'failed'):
                del self.pending[key]
                self.revision += 1

    def tick(self, now=None):
        now = self.clock() if now is None else now
        if self.esc_since is not None and now - self.esc_since >= ESC_HOLD:
            self.quit = True
        # Collect command results before scan results so an older snapshot cannot
        # overwrite the transition as soon as the command has been enqueued.
        for key, pending in list(self.pending.items()):
            future = pending.future
            if future is not None and future.done():
                try:
                    future.result()
                except Exception as exc:
                    del self.pending[key]
                    self._error(pending.service.name + ': ' + str(exc))
                else:
                    pending.future = None
                    self.epoch += 1
                    pending.accepted_epoch = self.epoch
                    self.next_scan_at = now
                self.revision += 1
        if self.scan_future is not None and self.scan_future.done():
            future, epoch = self.scan_future, self.scan_epoch
            self.scan_future = None
            try:
                result = future.result()
            except Exception as exc:
                result = ScanResult([], (str(exc),), frozenset(('system', 'user')))
            if not self.discard_scan:
                if self.scan_forced and not result.warnings:
                    if self.last_failure:
                        self.revision += 1
                    self.last_failure = ''
                self._apply_scan(result, epoch)
            self.next_scan_at = now if epoch < self.epoch or self.force_scan or self.discard_scan else max(self.next_scan_at, now)
        if not self.demo and not self.quit and self.scan_future is None and now >= self.next_scan_at:
            self.refresh()

    def escape_event(self, value, now=None):
        now = self.clock() if now is None else now
        if value == 1 and self.esc_since is None:
            self.esc_since = now
        elif value == 0 and self.esc_since is not None:
            if now - self.esc_since >= ESC_HOLD:
                self.quit = True
            self.esc_since = None
            if not self.quit:
                self.key('KEY_ESC')

    def request(self, action):
        svc = self.current
        if not svc or svc.key in self.pending:
            return
        if self.demo:
            return
        if svc.stale:
            self._error(svc.name + ': state unavailable. Refresh before sending a command.')
            return
        if svc.load == 'masked' or svc.boot.startswith('masked'):
            self._error(svc.name + ': this service is masked. An administrator must unmask it first.')
            return
        if action in ('enable', 'disable') and not svc.boot_action:
            self._error(svc.name + ': autostart cannot be toggled (' + svc.boot_text + ').')
            return
        future = self.action_executor.submit(self.manager.action, action, svc.scope, svc.name)
        self.pending[svc.key] = PendingAction(action, svc, future, self.clock())
        self.last_failure = ''
        self.errors = list(self.scan_warnings)
        self.revision += 1

    def display_status(self, svc):
        pending = self.pending.get(svc.key)
        if pending:
            return {'start': 'Starting', 'stop': 'Stopping', 'restart': 'Restarting'}.get(pending.action, svc.status)
        return svc.status

    def display_boot(self, svc):
        pending = self.pending.get(svc.key)
        if pending and pending.action in ('enable', 'disable'):
            return 'On...' if pending.action == 'enable' else 'Off...'
        return svc.boot_text

    def key(self, key):
        key = {'KEY_F': 'KEY_UP', 'KEY_X': 'KEY_DOWN',
               'KEY_Z': 'KEY_LEFT', 'KEY_C': 'KEY_RIGHT'}.get(key, key)
        self.revision += 1
        if key == 'KEY_ESC':
            self.page = 'list'
            return
        if key == 'KEY_U':
            self.page = 'list'
            self.next_scan_at = self.clock()
            self.refresh(force=True)
            return
        if key == 'KEY_I':
            self.page = 'errors' if self.errors else 'detail'
            self.error_page = 0
            return
        if self.page == 'errors':
            if key == 'KEY_ENTER':
                self.page = 'list'
            elif key == 'KEY_DOWN':
                self.error_page += 1
            elif key == 'KEY_UP':
                self.error_page = max(0, self.error_page - 1)
            return
        if key == 'KEY_UP':
            self.selected = (self.selected - 1) % max(1, len(self.services))
        elif key == 'KEY_DOWN':
            self.selected = (self.selected + 1) % max(1, len(self.services))
        elif key == 'KEY_ENTER':
            self.page = 'list' if self.page == 'detail' else 'detail'
        elif key == 'KEY_S' and self.current:
            self.request('stop' if self.current.running else 'start')
        elif key == 'KEY_R':
            self.request('restart')
        elif key == 'KEY_B' and self.current:
            self.request(self.current.boot_action or 'enable')

    def render(self):
        from PIL import Image, ImageDraw
        im = Image.new('RGB', (320, 170), '#0e1721')
        d = ImageDraw.Draw(im)
        normal, small, bold = font(11), font(10), font(16, True)
        muted, ink, green, yellow, red = '#91a4b7', '#eef5fa', '#5ce5b5', '#ffd28a', '#ff827a'
        def text(x, y, value, color=ink, face=normal):
            d.text((x, y), str(value), fill=color, font=face)
        def crop(value, width, face=normal):
            value = str(value)
            if d.textlength(value, font=face) <= width:
                return value
            while value and d.textlength(value + '…', font=face) > width:
                value = value[:-1]
            return value + '…'
        text(9, 3, 'Services', face=bold)
        suffix = 'DEMO' if self.demo else f'{len(self.services)} services'
        right = 293 if self.errors else 310
        text(right - d.textlength(suffix, font=small), 9, suffix, muted, small)
        if self.errors:
            text(303, 7, '!', red)
        d.line((8, 26, 312, 26), fill='#293b4b')
        if self.page == 'errors':
            text(9, 30, 'Error details', red)
            wrapped = []
            for paragraph in '\n'.join(self.errors).splitlines():
                line = ''
                for character in paragraph:
                    if d.textlength(line + character, font=small) > 299:
                        wrapped.append(line)
                        line = ''
                    line += character
                wrapped.append(line)
            start = min(self.error_page, max(0, len(wrapped) - 8))
            for i, line in enumerate(wrapped[start:start + 8]):
                text(9, 48 + i * 12, line, ink, small)
        elif self.page == 'detail' and self.current:
            s = self.current
            text(9, 31, crop(s.app, 301), green)
            text(9, 49, crop(s.name, 301), face=small)
            text(9, 65, crop('Package: ' + s.package, 301, small), muted, small)
            text(9, 81, f'{s.scope.title()}   PID: {s.pid or "-"}   {self.display_status(s)}', face=small)
            text(9, 97, f'Boot: {self.display_boot(s)} ({s.boot or "unknown"})', yellow, small)
            note = ('User session; boot requires linger' if s.scope == 'user'
                    else 'Boot changes do not start or stop the service')
            text(9, 113, crop(note, 301, small), muted, small)
            text(9, 129, crop(('Triggers: ' + s.triggers) if s.triggers else s.description, 301, small), muted, small)
        else:
            text(9, 30, 'APP / SERVICE', muted, small)
            text(179, 30, 'STATUS', muted, small)
            text(272, 30, 'BOOT', muted, small)
            start = max(0, min(self.selected - 1, len(self.services) - VISIBLE_ROWS))
            for row, s in enumerate(self.services[start:start + VISIBLE_ROWS]):
                y = 44 + row * 26
                chosen = start + row == self.selected
                if chosen:
                    d.rounded_rectangle((5, y - 1, 314, y + 24), 4, fill='#203c50')
                text(10, y, crop(s.app, 159), green if chosen else ink)
                text(10, y + 13, crop(s.name.removesuffix('.service'), 159, small), muted, small)
                status = self.display_status(s)
                color = yellow if status in ('Starting', 'Stopping', 'Restarting', 'Reloading') else (
                    red if status == 'Failed' else green if status == 'Started' else muted)
                text(179, y + 6, status, color, small)
                text(269, y + 6, self.display_boot(s), yellow if s.boot == 'enabled' else muted, small)
            if not self.services:
                label = 'Loading services...' if not self.loaded else (
                    'Service list unavailable' if self.errors else 'No app services found')
                text(9, 64, label, muted)
                text(9, 85, 'Only installed APPLaunch app services appear.', muted, small)
                if self.errors:
                    text(9, 107, 'Press I for error details.', red, small)
        d.line((8, 152, 312, 152), fill='#293b4b')
        if self.page == 'errors':
            text(9, 156, 'F/X Scroll   Enter Close   U Refresh', muted, small)
        else:
            footer = 'S Start/Stop   R Restart   B Boot   U Refresh'
            text((320 - d.textlength(footer, font=normal)) / 2, 155, footer)
        return im

    def close(self):
        cancel = getattr(self.manager, 'cancel_scan', None)
        if cancel:
            cancel()
        self.scan_executor.shutdown(wait=True, cancel_futures=True)
        self.action_executor.shutdown(wait=True, cancel_futures=True)

class Fix(C.Structure):
    _fields_ = [('id', C.c_char * 16), ('smem_start', C.c_ulong),
        ('smem_len', C.c_uint32), ('type', C.c_uint32), ('type_aux', C.c_uint32),
        ('visual', C.c_uint32), ('xpanstep', C.c_uint16), ('ypanstep', C.c_uint16),
        ('ywrapstep', C.c_uint16), ('line_length', C.c_uint32),
        ('mmio_start', C.c_ulong), ('mmio_len', C.c_uint32), ('accel', C.c_uint32),
        ('capabilities', C.c_uint16), ('reserved', C.c_uint16 * 2)]


class FB:
    def __init__(self, path):
        import fcntl
        import mmap
        self.fd = os.open(path, os.O_RDWR)
        self.mm = None
        try:
            var = bytearray(160)
            fcntl.ioctl(self.fd, 0x4600, var, True)
            v = struct.unpack('40I', var)
            self.w, self.h = v[:2]
            self.x, self.y = v[4:6]
            if (self.w, self.h, v[6]) != (320, 170, 16) or tuple(v[8:17]) != (11, 5, 0, 5, 6, 0, 0, 5, 0):
                raise ServiceError('Unsupported LCD: 320x170 RGB565 required')
            buf = bytearray(C.sizeof(Fix))
            fcntl.ioctl(self.fd, 0x4602, buf, True)
            fix = Fix.from_buffer_copy(buf)
            self.stride = fix.line_length
            if self.stride < (self.x + self.w) * 2 or (self.y + self.h - 1) * self.stride + (self.x + self.w) * 2 > fix.smem_len:
                raise ServiceError('Invalid framebuffer dimensions')
            self.mm = mmap.mmap(self.fd, fix.smem_len)
        except BaseException:
            self.close()
            raise

    def show(self, im):
        # 54,400 pixels at a few frames per second: avoid a numpy dependency.
        from array import array
        import sys
        pixels = array('H', (((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                             for r, g, b in im.convert('RGB').getdata()))
        if sys.byteorder != 'little':
            pixels.byteswap()
        data = pixels.tobytes()
        for y in range(self.h):
            offset = (self.y + y) * self.stride + self.x * 2
            self.mm[offset:offset + self.w * 2] = data[y * self.w * 2:(y + 1) * self.w * 2]

    def close(self):
        if self.mm is not None:
            self.mm.close()
            self.mm = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def keyboard(path=None):
    import evdev
    from evdev import ecodes as e
    path = path or os.environ.get('LV_LINUX_KEYBOARD_DEVICE')
    if path:
        return evdev.InputDevice(path)
    candidates = []
    for path in sorted(evdev.list_devices()):
        try:
            dev = evdev.InputDevice(path)
            keys = dev.capabilities().get(e.EV_KEY, [])
            if all(key in keys for key in (e.KEY_F, e.KEY_X, e.KEY_ENTER, e.KEY_ESC)):
                candidates.append(dev)
            else:
                dev.close()
        except OSError:
            continue
    if not candidates:
        raise ServiceError('Keyboard not found; use --keyboard /dev/input/eventN')
    candidates.sort(key=lambda d: ('cardputer' not in d.name.lower() and 'picocalc' not in d.name.lower(), d.path))
    for dev in candidates[1:]:
        dev.close()
    return candidates[0]


def main():
    import json
    parser = argparse.ArgumentParser(description='Services for Cardputer Zero')
    parser.add_argument('--fb')
    parser.add_argument('--keyboard')
    parser.add_argument('--list', action='store_true', help='List services as JSON without opening the UI')
    parser.add_argument('--preview', type=Path, help='Render a PNG with demo data; never control real services')
    parser.add_argument('--screen', choices=['list', 'detail', 'errors', 'transitions', 'empty'], default='list')
    args = parser.parse_args()
    if args.list:
        manager = Manager()
        services = manager.discover()
        print(json.dumps({'version': VERSION, 'services': service_json(services),
                          'warnings': manager.warnings}, ensure_ascii=False, indent=2))
        return 1 if manager.warnings else 0
    ui = UI(demo=bool(args.preview))
    if args.preview:
        ui.page = args.screen if args.screen in ('list', 'detail', 'errors') else 'list'
        if args.screen == 'transitions':
            for svc, action in zip(ui.services, ('stop', 'start', 'restart')):
                ui.pending[svc.key] = PendingAction(action, svc, None, ui.clock())
        if args.screen == 'empty':
            ui.services = []
        if args.screen == 'errors':
            ui.errors = ['example.service: Permission denied. The command could not be sent.']
        ui.render().save(args.preview)
        ui.close()
        return 0
    fb = kb = None
    def quit_signal(*_):
        ui.quit = True
    signal.signal(signal.SIGTERM, quit_signal)
    signal.signal(signal.SIGINT, quit_signal)
    try:
        import evdev
        fb = FB(args.fb or os.environ.get('LV_LINUX_FBDEV_DEVICE') or
                ('/dev/fb_lcd' if Path('/dev/fb_lcd').exists() else '/dev/fb0'))
        kb = keyboard(args.keyboard)
        kb.grab()
        previous = None
        while not ui.quit:
            ui.tick()
            state = ui.revision
            if state != previous:
                fb.show(ui.render())
                previous = state
            if select.select([kb.fd], [], [], 0.1)[0]:
                for event in kb.read():
                    if event.type != evdev.ecodes.EV_KEY:
                        continue
                    key = evdev.ecodes.KEY.get(event.code, '')
                    if isinstance(key, list):
                        key = key[0]
                    if key == 'KEY_ESC':
                        ui.escape_event(event.value)
                    elif event.value == 1 or (event.value == 2 and key in
                            ('KEY_F', 'KEY_X', 'KEY_UP', 'KEY_DOWN')):
                        ui.key(key)
    finally:
        if kb:
            try:
                kb.ungrab()
            except OSError:
                pass
            kb.close()
        if fb:
            fb.close()
        ui.close()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ServiceError, OSError) as exc:
        import sys
        print(f'Services: {exc}', file=sys.stderr)
        raise SystemExit(1)
