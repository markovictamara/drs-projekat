# DRS projekat - Distribuirani sistem za bezbednosno testiranje bežičnih mreža

Poslednji put ažurirano: 10.12.2026.

Master-worker sistem koji raspodeljuje bezbednosno-testiranje zadatke (probijanje WPA2/WPA3 lozinki, skeniranje portova) preko više nezavisnih radnika, sa ugrađenom otpornošću na otkaze. Rađeno kao semestralni projekat iz predmeta **Distribuirani računarski sistemi** , osnova za dalji rad.

## Arhitektura
```
┌─────────────────────────┐
│         MASTER          │
│    (FastAPI + Redis)    │
│  - deli posao na delove │
│  - prati stanje radnika │
│  - detektuje pad radnika│
│  - agregira rezultate   │
└────────────┬────────────┘
             │ REST API (HTTP/JSON)
   ┌─────────┼─────────┐
   │         │         │
┌──▼─-──┐ ┌──▼─-──┐ ┌──▼──-─┐
│WORKER1│ │WORKER2│ │WORKER3│
└───────┘ └───────┘ └───────┘
```

Radnici nikad direktno ne pričaju sa Redis-om — sva pamet o stanju sistema stoji na jednom mestu, kod mastera. Radnik sam traži posao (pull model); isti poziv služi i kao heartbeat.

## Ključne osobine

- **Generički, ne specifičan za WiFi** — master zna samo "dodela / heartbeat / rezultat"; trenutno podržana dva tipa zadatka: `wpa_crack` (probijanje WPA2/WPA3 lozinke, keyspace splitting preko hashcat `--skip`/`--limit`) i `port_scan` (skeniranje opsega portova)
- **Otpornost na otkaze na dva nezavisna nivoa:**
  - aplikativni — heartbeat timeout (30s) + automatska realokacija nedovršenog posla
  - infrastrukturni — Podman Quadlet (systemd `Restart=always`), kontejner se sam diže posle pada
- **Idempotentnost** — atomska provera (`HSETNX`) sprečava da dupli/zakasneli rezultat pokvari stanje posla
- **Trajno stanje** — Redis piše na persistent volume, podaci prežive uklanjanje kontejnera
- **Live dashboard** — `/dashboard` prikazuje stanje radnika i poslova u realnom vremenu, bez dodatnog koda van dve read-only REST rute
- **Horizontalno skaliranje bez izmene koda** — dodavanje radnika je samo nova Quadlet jedinica (`workerN.container`)

## Tehnologije

Python 3.12 / FastAPI · Redis 7 · Podman + Quadlet (systemd) · hashcat

## Pokretanje

Detaljno uputstvo korak-po-korak (instalacija, build, test scenario, Quadlet) nalazi se u `docs/predlog_projekta.pdf`. Skraćeno:

```bash
podman machine start
podman build -t drs-master -f master/Containerfile master/
podman build -t drs-worker -f worker/Containerfile worker/
podman network create drs-net
# Quadlet jedinice (.container fajlovi) aktiviraju se unutar Podman VM-a preko:
#   podman machine ssh
#   systemctl --user daemon-reload
#   systemctl --user start redis.service master.service worker1.service worker2.service worker3.service
```

## REST API

| Metoda i putanja | Svrha |
|---|---|
| `POST /jobs` | Kreira novi posao, deli ga na chunk-ove |
| `GET /jobs/{job_id}` | Status i rezultat jednog posla |
| `GET /jobs` | Lista svih poslova (dashboard) |
| `POST /workers/register` | Registracija radnika |
| `GET /workers/{worker_id}/task` | Radnik traži sledeći posao (ujedno i heartbeat) |
| `POST /workers/{worker_id}/result` | Radnik vraća rezultat za svoj chunk |
| `GET /workers` | Lista svih radnika sa statusom (dashboard) |
| `GET /dashboard` | Statična stranica za uživo praćenje stanja |

## Struktura projekta

```
drs-projekat/
├── master/            # FastAPI master servis
│   ├── app.py
│   ├── static/        # dashboard (vanilla HTML/JS)
│   └── Containerfile
├── worker/             # worker servis (hashcat / port scan)
│   ├── worker.py
│   └── Containerfile
├── quadlet/            # Quadlet (.container) definicije — verzionisane kopije
├── data/               # test podaci + Redis persistent volume (gitignored)
└── docs/               # predlog projekta, dnevnik implementacije
```

## Status — šta je uživo testirano

- ✓ End-to-end `wpa_crack` posao (podela, obrada, tačan rezultat)
- ✓ Kill-test: pad radnika usred posla, automatska realokacija, posao se ipak završi
- ✓ Quadlet: ubijeni kontejner se sam diže za ~1s, bez ručne intervencije
- ✓ Idempotentnost: dupli rezultat za završen chunk se odbacuje
- ✓ Treći radnik dodat kao čista konfiguracija, bez izmene koda
- ✓ Drugi tip zadatka (`port_scan`) na istoj arhitekturi, bez izmene mehanizma podele posla
- ✓ Live dashboard (`/dashboard`) sa stanjem radnika i poslova
- ✓ Redis trajnost — stanje preživljava uklanjanje kontejnera
- ☐ Finalna dokumentacija

## Autor

Tamara Marković
