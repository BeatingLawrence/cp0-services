#!/usr/bin/env python3
"""Services: keyboard-first 320 x 170 framebuffer app for Cardputer Zero."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
import os
from pathlib import Path
import select
import signal
import struct
import time

from services_backend import Manager, Service, ServiceError, VERSION, service_json

ESC_HOLD = 1.0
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


class UI:
    def __init__(self, manager=None, demo=False):
        self.manager = manager or Manager()
        self.demo = demo
        self.services = list(DEMO) if demo else []
        self.selected = 0
        self.page = 'list'
        self.confirm = None
        self.yes = False
        self.notice = 'Esempio: dati simulati' if demo else 'Ricerca servizi delle app...'
        self.errors = []
        self.last_failure = ''
        self.error_page = 0
        self.quit = False
        self.esc_since = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.operation = ''
        self.last_refresh = 0
        self.last_packages = 0
        self.revision = 0
        if not demo:
            self.refresh(True)

    @property
    def current(self):
        if self.services:
            return self.services[min(self.selected, len(self.services) - 1)]
        return None

    @property
    def busy(self):
        return self.future is not None

    def refresh(self, packages=False):
        if self.busy or self.demo:
            return
        self.operation = 'refresh'
        self.future = self.executor.submit(self.manager.discover, packages)
        self.last_refresh = time.monotonic()
        if packages:
            self.last_packages = self.last_refresh

    def tick(self, now=None):
        now = time.monotonic() if now is None else now
        if self.esc_since is not None and now - self.esc_since >= ESC_HOLD:
            if self.busy and self.operation != 'refresh':
                self.notice = 'Operazione in corso, attendi...'
            else:
                self.quit = True
        if self.future is not None and self.future.done():
            key = self.current.key if self.current else None
            operation = self.operation
            try:
                self.services = self.future.result()
                if operation != 'refresh':
                    self.last_failure = ''
                self.errors = ([self.last_failure] if self.last_failure else []) + list(self.manager.warnings)
                self.selected = next((i for i, s in enumerate(self.services) if s.key == key),
                                     min(self.selected, max(0, len(self.services) - 1)))
                if operation == 'refresh':
                    if self.errors:
                        self.notice = 'Lettura incompleta: I per diagnostica'
                    elif not self.services:
                        self.notice = 'Nessun servizio nelle app installate'
                    elif self.notice.startswith(('Ricerca', 'Lettura', 'Nessun')):
                        self.notice = 'Stato aggiornato ogni 2 secondi'
                else:
                    self.notice = operation + ': comando completato'
            except Exception as e:
                self.last_failure = str(e)
                self.errors = [self.last_failure]
                self.notice = 'Errore: I per leggere il dettaglio'
            finally:
                self.future = None
                self.revision += 1
                self.last_refresh = now
        if not self.demo and not self.busy and not self.confirm and now - self.last_refresh >= 2:
            self.refresh(now - self.last_packages >= 30)

    def escape_event(self, value, now=None):
        now = time.monotonic() if now is None else now
        if value == 1 and self.esc_since is None:
            self.esc_since = now
        elif value == 0 and self.esc_since is not None:
            self.tick(now)
            self.esc_since = None
            if not self.quit:
                self.key('KEY_ESC')

    def request(self, action):
        svc = self.current
        if not svc or self.busy:
            return
        if action in ('enable', 'disable') and not svc.boot_action:
            self.notice = 'Boot non modificabile: ' + svc.boot_text
            return
        if svc.load == 'masked' or svc.boot.startswith('masked'):
            self.notice = 'Servizio mascherato: serve un amministratore'
            return
        self.confirm = (action, svc)
        self.yes = False

    def perform(self, action, svc):
        if self.demo:
            self.notice = 'Anteprima: nessun comando eseguito'
            return
        self.operation = {'start': 'Avvio', 'stop': 'Stop', 'restart': 'Riavvio',
                          'enable': 'Boot abilitato', 'disable': 'Boot disabilitato'}[action]
        self.notice = self.operation + ' in corso...'
        def work():
            self.manager.action(action, svc.scope, svc.name)
            return self.manager.discover(True)
        self.future = self.executor.submit(work)

    def key(self, key):
        key = {'KEY_F': 'KEY_UP', 'KEY_X': 'KEY_DOWN',
               'KEY_Z': 'KEY_LEFT', 'KEY_C': 'KEY_RIGHT'}.get(key, key)
        self.revision += 1
        if self.confirm:
            if key == 'KEY_ESC':
                self.confirm = None
            elif key in ('KEY_LEFT', 'KEY_RIGHT', 'KEY_TAB'):
                self.yes = not self.yes
            elif key == 'KEY_ENTER':
                pending = self.confirm
                self.confirm = None
                if self.yes:
                    self.perform(*pending)
            return
        if key == 'KEY_ESC':
            self.page = 'list'
            return
        if key == 'KEY_H':
            self.page = 'list' if self.page == 'help' else 'help'
            return
        if key == 'KEY_I':
            self.page = 'errors' if self.errors else 'detail'
            self.error_page = 0
            return
        if self.page == 'errors':
            if key == 'KEY_DOWN':
                self.error_page += 1
            elif key == 'KEY_UP':
                self.error_page = max(0, self.error_page - 1)
            return
        if self.page == 'help':
            return
        if key == 'KEY_UP':
            self.selected = (self.selected - 1) % max(1, len(self.services))
        elif key == 'KEY_DOWN':
            self.selected = (self.selected + 1) % max(1, len(self.services))
        elif key == 'KEY_ENTER':
            self.page = 'list' if self.page == 'detail' else 'detail'
        elif key == 'KEY_U':
            self.refresh(True)
        elif key in ('KEY_S', 'KEY_R', 'KEY_A'):
            self.request({'KEY_S': 'stop', 'KEY_R': 'restart', 'KEY_A': 'start'}[key])
        elif key == 'KEY_B' and self.current:
            action = self.current.boot_action
            if action:
                self.request(action)
            else:
                self.notice = 'Boot non modificabile: ' + self.current.boot_text

    def render(self):
        from PIL import Image, ImageDraw
        im = Image.new('RGB', (320, 170), '#0e1721')
        d = ImageDraw.Draw(im)
        normal, small, bold = font(11), font(10), font(16, True)
        muted, ink, green, yellow = '#91a4b7', '#eef5fa', '#5ce5b5', '#ffd28a'
        def text(x, y, value, color=ink, face=normal):
            d.text((x, y), str(value), fill=color, font=face)
        def crop(value, width, face=normal):
            value = str(value)
            if d.textlength(value, font=face) <= width:
                return value
            while value and d.textlength(value + '…', font=face) > width:
                value = value[:-1]
            return value + '…'
        text(9, 4, 'Services', face=bold)
        suffix = 'DEMO' if self.demo else ('ATTENDI' if self.busy else f'{len(self.services)} servizi')
        text(310 - d.textlength(suffix, font=small), 10, suffix, green if not self.busy else yellow, small)
        d.line((8, 28, 312, 28), fill='#293b4b')
        if self.page == 'help':
            for i, line in enumerate([
                'F/X o frecce: seleziona  ENTER: dettagli',
                'A: avvia  S: stop  R: riavvia',
                'B: abilita/disabilita avvio automatico',
                'U: aggiorna app  I: dettagli / errori',
                'Boot SI/NO: configurazione persistente.',
                'STATICO/INDIR.: attivato da altre unita.',
                'Boot utente: alla sessione; al boot se linger.',
                'Stop e Boot sono indipendenti.',
            ]):
                text(9, 33 + i * 12, line, ink if i < 4 else muted, small)
        elif self.page == 'errors':
            text(9, 32, 'DIAGNOSTICA', yellow)
            wrapped = []
            for paragraph in '\n'.join(self.errors).splitlines():
                line = ''
                for character in paragraph:
                    if d.textlength(line + character, font=small) > 299:
                        wrapped.append(line)
                        line = ''
                    line += character
                wrapped.append(line)
            start = min(self.error_page, max(0, len(wrapped) - 7))
            for i, line in enumerate(wrapped[start:start + 7]):
                text(9, 49 + i * 11, line, ink, small)
            text(9, 129, 'F/X scorri  ESC torna alla lista', muted, small)
        elif self.page == 'detail' and self.current:
            s = self.current
            text(9, 32, crop(s.app, 301), green)
            text(9, 47, crop(s.name, 301), face=small)
            text(9, 62, crop('Pacchetto: ' + s.package, 301, small), muted, small)
            text(9, 77, f'{"Sistema" if s.scope == "system" else "Utente"}   PID: {s.pid or "-"}   {s.status}', face=small)
            text(9, 92, f'Boot: {s.boot_text} ({s.boot or "sconosciuto"})', yellow, small)
            note = ('Sessione utente; al boot solo con linger' if s.scope == 'user'
                    else 'Disabilitare il boot non ferma il servizio')
            text(9, 107, note, muted, small)
            text(9, 120, crop(('Attivato da: ' + s.triggers) if s.triggers else s.description, 301, small), muted, small)
            text(9, 130, crop(self.notice, 301, small), yellow, small)
        else:
            text(9, 32, 'APP / SERVIZIO', muted, small)
            text(187, 32, 'STATO', muted, small)
            text(271, 32, 'BOOT', muted, small)
            start = max(0, min(self.selected - 1, len(self.services) - 3))
            for row, s in enumerate(self.services[start:start + 3]):
                y = 47 + row * 26
                chosen = start + row == self.selected
                if chosen:
                    d.rounded_rectangle((5, y - 1, 314, y + 24), 4, fill='#203c50')
                text(10, y, crop(s.app, 166), green if chosen else ink)
                text(10, y + 13, crop(s.name.removesuffix('.service'), 166, small), muted, small)
                color = green if s.sub == 'running' else '#ff827a' if s.active == 'failed' else muted
                text(187, y + 6, s.status, color, small)
                text(268, y + 6, s.boot_text, yellow if s.boot == 'enabled' else muted, small)
            if not self.services:
                text(9, 61, 'Ricerca...' if self.busy else 'Nessun servizio trovato', muted)
                text(9, 81, 'Solo servizi delle app APPLaunch.', muted, small)
                text(9, 95, 'Le app senza servizi non compaiono.', muted, small)
            text(9, 127, crop(self.notice, 301, small), yellow, small)
        d.line((8, 142, 312, 142), fill='#293b4b')
        text(9, 145, 'F/X scegli  A avvia  S stop  R riavvia  B boot', face=small)
        text(9, 157, 'ENTER dettagli  H guida  ESC lungo esce', muted, small)
        if self.confirm:
            action, s = self.confirm
            labels = {'start': 'Avviare il servizio?', 'stop': 'Fermare il servizio?',
                      'restart': 'Riavviare il servizio?', 'enable': 'Abilitare avvio al boot?',
                      'disable': 'Disabilitare avvio al boot?'}
            d.rounded_rectangle((12, 35, 308, 136), 7, fill='#182a3a', outline='#5ce5b5', width=1)
            text(23, 44, labels[action], green)
            text(23, 63, crop(s.app, 274))
            text(23, 78, crop(s.name, 274, small), muted, small)
            text(23, 93, 'Z/C scegli  ENTER conferma  ESC annulla', face=small)
            for x, label, chosen in [(60, 'Annulla', not self.yes), (197, 'Conferma', self.yes)]:
                if chosen:
                    d.rounded_rectangle((x - 10, 112, x + 72, 131), 3, fill='#31576a')
                text(x, 114, label, green if chosen else muted, small)
        return im

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)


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
                raise ServiceError('LCD non supportato: richiesto 320x170 RGB565')
            buf = bytearray(C.sizeof(Fix))
            fcntl.ioctl(self.fd, 0x4602, buf, True)
            fix = Fix.from_buffer_copy(buf)
            self.stride = fix.line_length
            if self.stride < (self.x + self.w) * 2 or (self.y + self.h - 1) * self.stride + (self.x + self.w) * 2 > fix.smem_len:
                raise ServiceError('Dimensioni framebuffer non valide')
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
        raise ServiceError('Tastiera non trovata; usa --keyboard /dev/input/eventN')
    candidates.sort(key=lambda d: ('cardputer' not in d.name.lower() and 'picocalc' not in d.name.lower(), d.path))
    for dev in candidates[1:]:
        dev.close()
    return candidates[0]


def main():
    import json
    parser = argparse.ArgumentParser(description='Services per Cardputer Zero')
    parser.add_argument('--fb')
    parser.add_argument('--keyboard')
    parser.add_argument('--list', action='store_true', help='Elenco JSON senza interfaccia')
    parser.add_argument('--preview', type=Path, help='PNG con dati dimostrativi; nessun controllo di servizi')
    parser.add_argument('--screen', choices=['list', 'detail', 'help', 'errors', 'confirm', 'empty'], default='list')
    args = parser.parse_args()
    if args.list:
        manager = Manager()
        services = manager.discover()
        print(json.dumps({'version': VERSION, 'services': service_json(services),
                          'warnings': manager.warnings}, ensure_ascii=False, indent=2))
        return 1 if manager.warnings else 0
    ui = UI(demo=bool(args.preview))
    if args.preview:
        ui.page = args.screen if args.screen in ('list', 'detail', 'help', 'errors') else 'list'
        if args.screen == 'confirm':
            ui.request('disable')
        if args.screen == 'empty':
            ui.services = []
            ui.notice = 'Nessun servizio nelle app installate'
        ui.errors = ['Esempio: permessi insufficienti. Il servizio non e stato modificato.']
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
            state = (ui.revision, ui.busy, ui.notice)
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
