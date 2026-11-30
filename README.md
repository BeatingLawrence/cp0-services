# Services 0.1.0 — Cardputer Zero

Gestore dei servizi systemd delle app installate, con interfaccia framebuffer
320×170 e controllo da tastiera. All'apertura cerca i servizi delle app e
mostra stato, avvio automatico e PID nei dettagli. Non avvia o ferma nulla
all'apertura o all'uscita.

## Installazione

Copia `cp0-services_0.1.0_all.deb` sul Cardputer Zero, poi:

```sh
sudo apt install ./cp0-services_0.1.0_all.deb
```

Apri **Services** dal launcher. Il pacchetto è `all` perché contiene Python:
è utilizzabile sul Cardputer Zero ARM64 senza compilazione.

## Controlli

- **F/X** oppure frecce su/giù: seleziona il servizio.
- **ENTER**: passa dalla lista ai dettagli (nome unità, pacchetto, ambito, PID).
- **A**: avvia; **S**: ferma; **R**: riavvia (avvia anche un servizio fermo).
- **B**: abilita/disabilita l'avvio automatico, senza avviare o fermare il servizio.
- Ogni modifica richiede conferma sul dispositivo: **Z/C** o frecce sinistra/destra
  scelgono Annulla/Conferma, **ENTER** esegue. Preselezionato: Annulla.
- **U**: ripete la ricerca delle app; **I**: dettagli o diagnostica completa.
- **H**: guida; **ESC breve**: annulla/torna alla lista; **ESC tenuto per 1 secondo**: esce.

Stato aggiornato ogni 2 secondi, elenco dei pacchetti ogni 30 secondi.
Durante i comandi l'interfaccia resta attiva; altre modifiche attendono la fine.
Non usa rete, telemetria, registrazioni o un proprio servizio al boot.

## Cosa compare nella lista

Il filtro usa i dati reali di `dpkg`: un pacchetto installato deve possedere
almeno un file `.desktop` in `/usr/share/APPLaunch/applications` **e** il file
`.service` gestito. Il frammento effettivamente caricato da systemd deve
corrispondere al file del pacchetto. Nessuna corrispondenza per prefisso del
nome del processo. Sono inclusi i servizi di sistema e quelli dell'utente
corrente, sia attivi sia fermi, e le istanze concrete di template installati.

Questo identifica le app nel formato del launcher/store, incluse le app
installate manualmente con `.deb` (come Voice FX). Non distingue la provenienza
storica Store/manuale e non si affida a `installed.json`, che può mancare o essere
obsoleto. APPLaunch e Services sono esclusi. Servizi generici come SSH,
NetworkManager e i servizi di sistema senza una propria app non compaiono.
Se una app usa un servizio di una dipendenza che non le appartiene, quel servizio
non viene esposto automaticamente.

**Ambito della 0.1:** gestisce i servizi systemd forniti dalle app, non tutti i
processi Linux. Processi liberi, worker avviati direttamente da una app e app
solo grafiche senza `.service` non compaiono. Non vengono creati servizi
artificiali per mettere al boot una app grafica. Un'app senza servizi può
quindi essere installata e non avere righe in Services.

## Stato e avvio automatico

- **ATTIVO**: servizio in esecuzione (o attivo secondo systemd); **FERMO**:
  inattivo; **ERRORE**: failed; **ESEGUITO**: oneshot terminato, stato active/exited.
- **SI**: enabled persistente; **NO**: disabled; **TEMP**: enabled-runtime,
  valido soltanto durante il boot corrente, eliminabile con B.
- **STATICO**, **INDIR.**, **ALIAS**, **LINK**, **GENER.**, **BLOCC.** e **N/D**:
  stato originale di systemd, non un semplice interruttore SI/NO.
  B è disponibile per enabled/disabled/enabled-runtime. Un servizio mascherato
  rimane visibile, ma deve essere sbloccato da un amministratore fuori dall'app.
- Per i servizi **utente**, enabled significa avvio alla sessione dell'utente.
  Per avviarli già al boot senza login serve il linger configurato sul dispositivo;
  Services non lo modifica automaticamente.
- Disabled non impedisce un avvio manuale o un'attivazione tramite dipendenze,
  socket/timer/path; i trigger disponibili compaiono nei dettagli. Statico può
  quindi partire al boot come dipendenza. Lo stato SI/NO è la configurazione di
  abilitazione, non una garanzia sull'ordine o sul successo del prossimo boot.

Stop non disabilita il boot; B non interrompe un servizio attivo. Chiudere
Services lascia i servizi nel loro stato corrente. Non c'è un comando globale
"ferma tutto".

## Permessi

La UI resta nell'utente del launcher. Per i servizi utente usa `systemctl --user`.
Per modificare servizi di sistema chiama `sudo -n` su un solo helper installato
in `/usr/lib/cp0-services/control`. Il pacchetto installa la regola
`/etc/sudoers.d/cp0-services` (0440) per il gruppo amministrativo **sudo**.
Non concede accesso diretto senza password a `systemctl` o alla shell.
L'helper accetta solo start/stop/restart/enable/disable su un singolo servizio
di sistema, ricostruisce il filtro dpkg e ricontrolla la proprietà del frammento
prima di ogni comando. Ignora l'ambiente del chiamante. Il codice Python è
caricato in modalità isolata da `/usr/share/cp0-services`, gestita da root.

Se l'utente del launcher non appartiene al gruppo sudo, la lettura rimane
possibile ma i comandi di sistema falliscono con il dettaglio in I. Non viene
chiesta una password nel framebuffer. Non avviare l'intera UI con sudo: si
perderebbe l'ambito dei servizi dell'utente del launcher.

## Diagnostica e sviluppo

```sh
cp0-services --list  # JSON: servizi, PID, stati e avvisi; non modifica servizi
cp0-services --fb /dev/fb_lcd --keyboard /dev/input/eventN
```

Rispetta `LV_LINUX_FBDEV_DEVICE` e `LV_LINUX_KEYBOARD_DEVICE`. Framebuffer
supportato: 320×170 RGB565 con stride e offset letti dal driver.

Per sviluppare, Python 3.9+ e Pillow; sul dispositivo servono anche evdev e systemd.

```sh
python3 -m unittest discover -s tests -v
python3 services.py --preview preview-list.png
python3 services.py --preview preview-detail.png --screen detail
python3 services.py --preview preview-confirm.png --screen confirm
python3 build_deb.py
```

Le anteprime usano **dati dimostrativi**: non cercano o modificano servizi reali.
Il builder genera il `.deb` e `Services-0.1.0.zip` anche su macOS, senza dpkg-deb.
I test usano pacchetti/unità simulati e verificano filtro, controllo dei permessi,
comandi, interazione e rendering. Il collaudo sul Cardputer Zero reale resta da fare:
nessun dispositivo era collegato durante questa build.

## Riferimenti di compatibilità

- Formato dei pacchetti APPLaunch:
  https://github.com/CardputerZero/AppBuilder#deb-package-structure
- Store e dati di installazione:
  https://github.com/CardputerZero/Store/blob/main/main/backend/appstore_native.cpp
- Stati e semantica dei comandi systemctl:
  https://www.freedesktop.org/software/systemd/man/latest/systemctl.html
