# SoundHub --- Specifica tecnica e guida di implementazione per Codex

**Versione:** 1.0 --- 9 novembre 2026\
**Destinatario:** Codex, incaricato di implementare il progetto\
**Lingua dell'interfaccia:** italiano\
**Hardware disponibile:** Raspberry Pi 4 con Raspberry Pi OS 64 bit; due
vecchi telefoni Android per i test\
**Budget hardware futuro:** massimo 50 € complessivi per due
casse/ricevitori; preferenza per casse già assemblate, possibilmente a
batteria.

## 1. Obiettivo e vincoli

Costruire un'applicazione self-hosted chiamata **SoundHub** che
trasformi il Raspberry Pi 4 in un server audio domestico, controllabile
tramite browser, con interfaccia scura ispirata alla semplicità di
Spotify (senza copiarne marchi o asset).

Due modalità principali:

1.  **Natale / Multiroom:** playlist, ripetizione, riproduzione
    sincronizzata su due piani, volume globale e per zona, eventuale
    programmazione oraria.
2.  **Dungeon Master / D&D:** musica ambientale continua, soundboard di
    effetti sovrapponibili, scene salvabili (es. Taverna, Foresta,
    Caverna), fade/crossfade, effetti lanciati senza interrompere il
    sottofondo; in fase successiva routing per zona.

Il Raspberry Pi è il server centrale. I due Android sono **ricevitori
temporanei di collaudo**, non una dipendenza obbligatoria della
soluzione definitiva. Nessun acquisto finché non sono misurate latenza e
stabilità.

### Criteri di successo dell'MVP

-   Aprire `http://<IP-RASPBERRY>:8000` da un dispositivo sulla LAN.
-   Caricare file audio propri (MP3/WAV/OGG, almeno) e creare playlist.
-   Riprodurre musica in loop e attivare almeno 5 effetti senza
    interromperla.
-   Inviare l'audio misto a **Snapserver** e ascoltarlo su **due client
    Snapcast**.
-   Sincronizzazione udibile tra i due client dopo
    configurazione/calibrazione.
-   Riavvio automatico dei servizi dopo reboot.
-   Stato di riproduzione coerente fra più browser connessi.
-   Nessun accesso richiesto a servizi cloud.

### Non-obiettivi dell'MVP

-   Streaming diretto da Spotify o integrazione con account commerciali.
-   Controllo audio arbitrario degli Amazon Echo: non sono endpoint
    Snapcast standard.
-   Audio posizionale perfetto o sincronizzazione garantita su qualsiasi
    Bluetooth.
-   Acquisto immediato delle casse.
-   Generazione automatica di contenuti audio tramite IA.

## 2. Architettura proposta

``` text
Browser (desktop / smartphone)
    | HTTP + WebSocket
    v
FastAPI (API, libreria, playlist, scene, comandi)
    |
    v
Audio Engine (processo Python dedicato; mixer in tempo reale)
    |  PCM stereo 48 kHz, 16-bit little-endian
    v
FIFO / pipe audio (con gestione di backpressure e riconnessione)
    |
    v
Snapserver (server Snapcast)
    | rete locale Wi-Fi
    +--> Snapclient Android #1 --> Bluetooth --> cassa piano terra
    +--> Snapclient Android #2 --> Bluetooth --> cassa primo piano
```

**Nota tecnica fondamentale:** Snapcast sincronizza la riproduzione dei
client ma **non è un mixer**. Il mixer deve produrre un unico flusso PCM
già composto da musica + effetti. Il volume per client può essere
regolato tramite le API Snapserver, tenendo conto che i dispositivi
Bluetooth possono introdurre latenze variabili.

**Fase avanzata:** due bus di mix distinti (`zona_terra`, `zona_primo`)
e due stream Snapserver, con client assegnati ai rispettivi stream. Per
l'MVP utilizzare **un solo stream comune**: riduce i problemi e permette
di verificare la sincronizzazione.

## 3. Stack tecnologico

-   **Sistema operativo:** Raspberry Pi OS 64-bit già presente; rilevare
    release prima dell'installazione.
-   **Orchestrazione:** Docker Engine + plugin Docker Compose, se
    compatibili e disponibili.
-   **Backend:** Python 3.11+ e FastAPI; Pydantic per modelli e
    validazione.
-   **Frontend:** React + TypeScript + Vite, responsive, tema scuro;
    compilare asset statici in produzione.
-   **Persistenza:** SQLite con migrazioni (Alembic se SQLAlchemy) e
    volume persistente.
-   **Distribuzione audio:** Snapserver; versione fissata e verificata
    per ARM64.
-   **Elaborazione file:** FFmpeg / ffprobe per conversione e lettura
    metadati.
-   **Mixer:** processo Python dedicato con ring buffer e pipeline PCM,
    preferibilmente NumPy per somma/mix e clipping/limiter; scegliere
    una libreria di decoding stabile o conversione preliminare in PCM.
    Evitare di creare un processo FFmpeg per ogni click durante la
    riproduzione.
-   **Test:** pytest backend; Vitest o equivalente frontend; test di
    integrazione per la pipe PCM.

**Decisione d'implementazione da validare:** l'immagine Docker di
Snapserver deve supportare davvero `linux/arm64`. Se non esiste una
release affidabile, installare `snapserver` nativamente sul Raspberry e
mantenere FastAPI/mixer in container. Non inventare nomi di immagini
Docker né presumere disponibilità di pacchetti.

## 4. Preparazione del Raspberry

Codex deve prima proporre un **preflight non distruttivo**, documentando
l'output:

``` bash
cat /etc/os-release
uname -m
free -h
df -h
docker --version || true
docker compose version || true
ip -4 addr
```

Atteso: architettura `aarch64` per OS a 64 bit. Verificare disponibilità
di spazio su microSD/SSD, RAM e permessi. Installare Docker e Compose
**solo se mancanti**, usando fonti ufficiali compatibili con la release;
non sovrascrivere configurazioni esistenti. Definire una directory
progetto, per esempio `~/soundhub`.

Rete: Raspberry con IP stabile tramite prenotazione DHCP consigliata. I
client devono essere sulla stessa LAN e raggiungere il server; evitare
reti guest con isolamento dei client. Non aprire porte sul router verso
Internet.

## 5. Struttura del repository

``` text
soundhub/
  README.md
  SPEC.md
  .env.example
  .gitignore
  compose.yaml
  docs/
    setup-raspberry.md
    android-client.md
    audio-troubleshooting.md
    hardware-options.md
  backend/
    Dockerfile
    pyproject.toml
    app/
      main.py
      api/
      models/
      services/
        library.py
        playlists.py
        scenes.py
        snapcast.py
      audio/
        engine.py
        mixer.py
        decoder.py
        fifo_writer.py
    tests/
  frontend/
    package.json
    src/
      pages/
      components/
      api/
      styles/
  data/
    .gitkeep
  scripts/
    preflight.sh
    smoke-test.sh
```

La directory `data/` contiene libreria musicale, SQLite, cache e scene;
escludere dal Git. Segreti e impostazioni locali nel `.env`, mai
versionati.

## 6. Progettazione dell'audio engine

### Formato interno

-   Campionamento: **48.000 Hz**.
-   Canali: **stereo**.
-   Calcolo: **float32** interno, mix di più sorgenti.
-   Uscita Snapserver: **PCM signed 16-bit little-endian**, stereo, 48
    kHz.
-   Convertire tutti i file caricati in un formato decodificabile in
    modo uniforme (ad esempio PCM WAV/cache); normalizzare sample rate e
    canali.
-   Buffer audio a blocchi regolari (ad esempio 10--20 ms); nessuna
    operazione di disco o rete bloccante nel thread critico di mix.
-   Sommare musica e più effetti; applicare guadagni individuali,
    limiter e fade per evitare clipping.
-   I suoni one-shot possono sovrapporsi; prevedere limite di voci
    simultanee configurabile.
-   I loop ambientali possono essere avviati e arrestati con fade.
-   Quando non c'è musica, produrre silenzio PCM continuo se richiesto
    dal trasporto, evitando che la pipe si chiuda.

### Pipeline

1.  Decoder prepara buffer PCM e metadati.
2.  Scheduler audio riceve comandi `play`, `pause`, `seek`, `stop`,
    `trigger_sfx`, `set_gain`.
3.  Mixer produce blocchi con clock monotono.
4.  Writer serializza in PCM s16le e scrive sulla FIFO usata da
    Snapserver.
5.  Health check rileva underflow, blocco della FIFO, riavvio di
    Snapserver e ricrea il writer quando necessario.

**Attenzione a Docker e FIFO:** entrambi i processi devono condividere
la stessa pipe tramite volume/bind mount; coordinare creazione della
FIFO, utente/permissi, startup e ordine di avvio. L'apertura di una FIFO
può bloccare senza lettore; gestire questo caso con retry e shutdown
pulito. Il container non deve andare in crash loop perché Snapserver non
è ancora pronto.

### Snapserver

Definire esplicitamente lo stream PCM e il percorso della pipe,
verificando la sintassi con la **versione realmente installata**. Come
riferimento concettuale (non copiare senza verificare):

``` text
pipe:///run/soundhub/audio.pcm?name=SoundHub&sampleformat=48000:16:2
```

Usare le API JSON-RPC di Snapserver per elencare client, modificare
volume, mute, stream e nomi delle zone. Non esporre l'API di controllo
su Internet.

## 7. API backend (contratto iniziale)

Prefisso `/api/v1`. Usare risposte JSON consistenti, validazione, codici
HTTP corretti ed errori leggibili.

  -----------------------------------------------------------------------------------
  Metodo                  Endpoint                         Funzione
  ----------------------- -------------------------------- --------------------------
  GET                     `/health`                        Stato backend, mixer e
                                                           Snapserver

  GET                     `/api/v1/library`                Elenco file audio e
                                                           metadati

  POST                    `/api/v1/library/upload`         Upload audio validato

  DELETE                  `/api/v1/library/{id}`           Elimina elemento, con
                                                           controllo riferimenti

  GET/POST                `/api/v1/playlists`              Elenco e creazione
                                                           playlist

  GET/PUT/DELETE          `/api/v1/playlists/{id}`         Gestione playlist

  POST                    `/api/v1/player/play`            Riproduci brano o playlist

  POST                    `/api/v1/player/pause`           Pausa

  POST                    `/api/v1/player/stop`            Stop

  POST                    `/api/v1/player/seek`            Salta a posizione

  GET                     `/api/v1/player/state`           Stato corrente

  POST                    `/api/v1/sfx/{id}/trigger`       Riproduci effetto

  POST                    `/api/v1/sfx/stop-all`           Ferma effetti

  GET/POST                `/api/v1/scenes`                 Elenco e creazione scene

  POST                    `/api/v1/scenes/{id}/activate`   Attiva scena con fade

  GET                     `/api/v1/zones`                  Client Snapcast, zone e
                                                           stato

  PATCH                   `/api/v1/zones/{id}`             Volume/mute/assegnazione

  GET                     `/api/v1/system/status`          Stato diagnostico

  WS                      `/api/v1/ws`                     Eventi realtime player,
                                                           zone, scene
  -----------------------------------------------------------------------------------

Tutti gli endpoint mutanti devono avere modelli di input chiari. Upload:
dimensione massima configurabile, estensioni consentite, validazione
tramite ffprobe, nomi sanitizzati, protezione da path traversal. Per la
LAN prevedere almeno token amministratore o password; mai considerare la
LAN implicitamente sicura.

## 8. Modello dati minimo

**Track:** `id`, `title`, `artist`, `filename`, `duration_ms`,
`sample_rate`, `channels`, `kind` (`music|sfx|ambience`), `created_at`.

**Playlist:** `id`, `name`, `loop`, `shuffle`; relazione ordinata
`PlaylistTrack(position, track_id)`.

**Scene:** `id`, `name`, `description`, `background_track_id`,
`ambience_tracks[]`, `default_effects[]`, `fade_ms`, `target_zone`
(inizialmente `all`).

**Zone:** `id`, `name`, `snapclient_id`, `volume`, `muted`, `stream_id`.

**PlayerState:** `track_id`, `playlist_id`, `position_ms`, `playing`,
`loop`, `master_volume`, `updated_at`.

Gli stati effimeri del mixer sono in memoria; persistere soltanto ciò
che serve al riavvio. Evitare la ripartenza automatica della musica dopo
reboot senza una preferenza esplicita.

## 9. Interfaccia web: stile Spotify

Tema scuro, responsive e accessibile. Navigazione laterale su desktop e
inferiore su smartphone.

Pagine principali:

-   **Home:** modalità Natale / D&D e ultime playlist.
-   **Libreria:** upload, ricerca, filtro musica/effetti/ambiente.
-   **Playlist:** creazione, ordinamento, loop, shuffle.
-   **Player:** copertina, titolo, progress bar, play/pausa, prossimo
    brano, volume master.
-   **Soundboard:** griglia di pulsanti grandi, nome effetto, categoria,
    feedback visivo mentre suona, stop-all.
-   **Scene D&D:** schede «Taverna», «Foresta», «Caverna»,
    «Combattimento», «Boss», personalizzabili.
-   **Zone:** piano terra/primo piano, client online/offline,
    volume/mute.
-   **Impostazioni:** server, stream, buffer, log e diagnostica.

Aggiornare UI con WebSocket; fallback a polling. Tutti i controlli
devono funzionare anche con touch. Supportare tastiera per la soundboard
come miglioramento successivo.

## 10. Modalità Natale

-   Playlist con loop e shuffle.
-   Riproduzione sincronizzata dello stesso flusso su due zone.
-   Volume master e volume Snapclient per piano.
-   Timer e pianificazione oraria **fase 2**, timezone `Europe/Rome`,
    comportamento esplicito ai cambi d'ora.
-   Nessuna dipendenza da Spotify o da API esterne: utilizzare file
    musicali posseduti dall'utente o fonti autorizzate.

## 11. Modalità D&D

MVP: - Musica di fondo continua. - Cinque effetti demo **con file propri
o liberamente utilizzabili**, non includere asset protetti senza
licenza. - Esempi di categorie: porta, tuono, passi, ruggito,
incantesimo. - Trigger ripetibili, effetti sovrapposti, gain
individuale. - Scene che cambiano musica e ambiente con fade.

Fase 2: - Ducking opzionale della musica durante effetti importanti. -
Scene esportabili/importabili in JSON. - Tasti rapidi e MIDI
(opzionale). - Bus audio indipendenti per zona; ad esempio effetto solo
al piano terra. - Routing dinamico degli effetti, da implementare **solo
dopo** test di stabilità multi-stream.

## 12. Client Android e Bluetooth: piano di test

I telefoni Android sono **soltanto client di prova**. Cercare un'app
Snapclient Android mantenuta e compatibile con il server scelto;
verificare disponibilità e compatibilità al momento dell'installazione.
Collegare ciascun telefono via Bluetooth a una cassa, oppure usare
temporaneamente gli altoparlanti dei telefoni.

Procedura:

1.  Collegare Raspberry e telefoni allo stesso Wi-Fi.
2.  Avviare Snapserver e verificare che i client si registrino.
3.  Riprodurre un metronomo/test di impulsi su entrambe le uscite.
4.  Misurare a orecchio e, se possibile, registrando entrambe le casse
    con un terzo dispositivo, l'offset e la deriva nel tempo.
5.  Verificare stabilità per almeno 30 minuti, poi per 3--4 ore.
6.  Provare pause/riprese, roaming Wi-Fi, standby Android e
    riconnessione Bluetooth.
7.  Documentare se la latenza cambia dopo riconnessione.

**Limite:** la compensazione di latenza Snapcast può aiutare, ma Android
e Bluetooth introducono buffering e ritardi variabili. Non promettere
sincronizzazione perfetta con qualsiasi combinazione.

## 13. Scelta hardware definitiva (solo dopo i test)

Budget totale **50 €**, usato accettato, preferenza per due casse già
assemblate, audio gradevole e bassi sufficienti, autonomia almeno 3--4
ore, nessun telefono nella soluzione finale.

Valutare tre strade, senza dichiararle equivalenti:

  -----------------------------------------------------------------------
  Soluzione               Vantaggi                Limiti
  ----------------------- ----------------------- -----------------------
  Due casse Wi-Fi         Nessun telefono, setup  Compatibilità con
  multiroom usate         più semplice            flussi custom/Snapcast
                                                  spesso assente;
                                                  batteria rara; budget
                                                  stretto

  Due casse Bluetooth     Batterie nelle casse,   Ricevitori e
  usate + ricevitori      flessibilità audio      alimentazione extra;
  dedicati                                        probabilmente oltre 50
                                                  €

  Due casse cablate +     Audio stabile e         Cablaggio e
  endpoint Snapclient     facilmente              alimentazione; meno
                          sincronizzabile         portatile
  -----------------------------------------------------------------------

**Regola d'acquisto:** non acquistare dispositivi Wi-Fi solo perché
dichiarati «multiroom». Verificare che possano riprodurre **l'audio
arbitrario generato dal Raspberry** attraverso un protocollo
concretamente supportato. Gli Echo Pop non sono client Snapcast standard
e richiedono alimentazione continua. Se non esiste una soluzione
affidabile sotto 50 €, dichiarare apertamente il compromesso e rimandare
l'acquisto.

## 14. Sicurezza, affidabilità e manutenzione

-   Applicazione accessibile sulla LAN, non pubblicata su Internet.
-   Autenticazione amministrativa minima; password/token configurabile.
-   Limitare upload e spazio occupato dalla cache.
-   Validare file e percorsi; nessun comando shell costruito
    concatenando input utente.
-   Container non privilegiati dove possibile; mount read-only per asset
    statici.
-   Backup SQLite e libreria; ripristino documentato.
-   Log strutturati con livelli e rotazione.
-   Health check distinti per API, mixer, FIFO, Snapserver.
-   Graceful shutdown: stop mixer, chiusura pipe e salvataggio stato.
-   Avvio automatico tramite Docker restart policy o systemd, secondo
    deployment scelto.
-   Nessuna telemetria cloud obbligatoria.

## 15. Piano di lavoro per Codex

Implementare **in incrementi piccoli e verificabili**. Non generare
tutto in un unico commit senza test.

### Fase A --- Preflight e scaffolding

-   Ispezionare OS/architettura/Docker.
-   Generare repository, `.env.example`, README, compose e script di
    bootstrap.
-   Scegliere una strategia verificata per Snapserver su ARM64.
-   **Accettazione:** backend risponde a `/health`; frontend
    raggiungibile da LAN.

### Fase B --- Stream audio end-to-end

-   Implementare PCM generator con tono/test silenzio.
-   Collegare FIFO e Snapserver.
-   Connettere almeno un client Snapcast.
-   **Accettazione:** suono di test riprodotto senza blocchi e recupero
    da riavvio Snapserver.

### Fase C --- Libreria e player

-   Upload, metadati, conversione, playlist, play/pause/loop.
-   Stato WebSocket.
-   **Accettazione:** playlist di tre file in loop e comandi da due
    browser.

### Fase D --- Mixer e soundboard

-   Musica + almeno cinque effetti simultanei.
-   Gain, fade, limiter, stop-all.
-   **Accettazione:** tre effetti sovrapposti senza interrompere la
    musica né clipping evidente.

### Fase E --- Multiroom

-   Due client Snapcast, zone e volume individuale.
-   Test latenza e reconnect.
-   **Accettazione:** entrambi i client riproducono lo stesso flusso e
    l'utente può regolare separatamente il volume.

### Fase F --- Scene e rifinitura

-   Scene D&D, UI responsive, documentazione completa.
-   Test di lunga durata.
-   **Accettazione:** sessione di 4 ore senza crash, memoria stabile e
    recupero da riavvio.

### Fase G --- Funzioni successive, fuori MVP

-   Scheduler Natale.
-   Due bus/stream separati per effetti direzionali.
-   Ducking, scorciatoie, backup automatico, import/export scene.
-   Sostituzione dei telefoni con endpoint dedicati.

## 16. Test automatici e manuali

Automatizzare almeno: - API CRUD playlist, upload validi/non validi e
path traversal. - Mix di due sinusoidi con verifica numerica del gain e
saturazione. - Fade-in/out e stop-all. - Scrittura FIFO senza lettore,
reconnessione e shutdown. - Gestione errori Snapserver non
raggiungibile. - Stato coerente su WebSocket. - Migrazioni SQLite e
restart del container.

Test manuali: - Raspberry riavviato: servizi disponibili
automaticamente. - Due browser aperti: stato condiviso. - Telefono
scollegato/ricollegato: client visibile correttamente. - Bluetooth
disconnesso: nessun blocco globale. - Sessione D&D 4 ore con effetti
frequenti. - Verifica CPU/RAM/temperatura del Raspberry sotto carico.

## 17. Deliverable richiesti a Codex

1.  Repository completo eseguibile, non solo pseudocodice.
2.  `compose.yaml` realmente verificato sull'architettura ARM64, oppure
    deployment ibrido documentato.
3.  Script di preflight e installazione **idempotenti**.
4.  README con istruzioni di installazione, avvio, aggiornamento e
    rollback.
5.  Guida per collegare i client Android.
6.  Frontend italiano responsive.
7.  API documentata via OpenAPI.
8.  Test automatici con comandi riproducibili.
9.  Sezione troubleshooting per assenza audio, FIFO bloccata, lag
    Bluetooth e client non visibili.
10. File `docs/hardware-options.md` che espliciti le caratteristiche
    necessarie ai futuri ricevitori, senza assumere che qualsiasi
    speaker Wi-Fi funzioni.

## 18. Prompt operativo da dare a Codex

> Implementa il progetto SoundHub seguendo integralmente questo
> documento. Lavora per fasi A--F, con commit logici, test e verifica
> dei criteri di accettazione. Prima di installare o modificare servizi
> sul Raspberry, esegui un preflight non distruttivo e mostra il piano.
> Non presumere la disponibilità di immagini Snapserver ARM64 né la
> compatibilità di speaker commerciali con Snapcast: verifica e
> documenta. Mantieni l'MVP a un unico flusso audio sincronizzato, con
> mixer software per musica ed effetti; rimanda il routing direzionale
> multi-stream alla fase successiva. Produci codice funzionante, compose
> o systemd, istruzioni di deploy e test. Se un requisito è tecnicamente
> irrealizzabile o non verificato, segnala il vincolo e proponi
> un'alternativa concreta senza simulare un successo.

## 19. Decisioni aperte da verificare durante l'implementazione

-   Release esatta di Raspberry Pi OS e Docker disponibili.
-   Versione Snapserver e metodo di installazione ARM64.
-   App Snapclient Android effettivamente installabile sui due telefoni.
-   Scelta del decoder e strategia di cache PCM rispetto a RAM e spazio
    disco.
-   Dimensione massima libreria e spazio disponibile.
-   Modello definitivo di speaker/ricevitori: **non acquistare prima del
    test**.
-   Modalità di accesso autenticato alla web app sulla LAN.

------------------------------------------------------------------------

**Principio guida:** prima una pipeline audio funzionante e misurabile;
poi UI, funzioni avanzate e hardware definitivo. Il software deve
restare indipendente dalle casse acquistate.
