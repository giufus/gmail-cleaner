# gmail-domains

Etichetta ogni email ricevuta con il dominio del mittente.

- `news.amazon.it`, `amazon.it`, `marketplace.amazon.it` → **Domini/amazon.it**. Si usa il dominio principale, calcolato con la Public Suffix List, quindi `amazon.co.uk` resta un dominio a sé.
- Provider pubblici (gmail.com, libero.it, hotmail.it…) → **Persone**, ma solo per indirizzi
  esattamente su quel dominio: `mario@gmail.com` sì, `no-reply@mail.proton.me` no (diventa Domini/proton.me).
- Domini con meno di `min_emails` email (in `config.toml`, ora 5) → **Domini/_altri**. Quando un dominio
  raggiunge la soglia passa alla sua etichetta e viene tolto da `_altri`.
- Le email non vengono mai cancellate definitivamente. `trash-labels --yes` le sposta nel Cestino
  (recuperabili per 30 giorni). L'app toglie solo etichette che ha messo lei, ed elimina altre
  etichette solo con `delete-labels --yes`.

## Configurazione una tantum (circa 10 minuti)

Serve un client OAuth personale, così l'app parla direttamente con la tua casella.

1. Crea un progetto: <https://console.cloud.google.com/projectcreate> (es. `gmail-domains`).
2. Abilita la Gmail API: <https://console.cloud.google.com/apis/library/gmail.googleapis.com> → **Abilita**.
3. Schermata di consenso: <https://console.cloud.google.com/auth/overview> → **Inizia**.
   Nome app `gmail-domains`, email di supporto = la tua, pubblico **Esterno**, poi **Crea**.
4. Pubblico: <https://console.cloud.google.com/auth/audience> → **Pubblica app** (stato *In produzione*).
   Se la lasci in *Test*, Google fa scadere l'accesso ogni 7 giorni e `sync` smette di funzionare.
   Non serve la verifica di Google: l'app la usi solo tu.
5. Client: <https://console.cloud.google.com/auth/clients> → **Crea client** → tipo **App desktop**
   → **Crea** → **Scarica JSON** → salvalo come `credentials.json` in questa cartella.
6. `uv run gmail-domains auth` apre il browser. Alla schermata "Google non ha verificato quest'app"
   scegli **Avanzate → Vai a gmail-domains** e consenti.

Permessi richiesti: `gmail.modify` (leggere e cambiare etichette, **non** cancellare definitivamente) e
`gmail.settings.basic` (creare filtri). Il token resta in `token.json` (permessi 600, escluso da git).

## Uso

```bash
uv run gmail-domains scan            # legge il mittente di tutte le email ricevute (riprende se interrotto)
uv run gmail-domains report          # riepilogo per dominio → data/domini.csv
uv run gmail-domains labels          # analisi delle etichette esistenti → data/etichette.csv
uv run gmail-domains apply --dry-run # anteprima
uv run gmail-domains apply           # crea le etichette e le applica
uv run gmail-domains sync            # etichetta le email arrivate dall'ultima scansione
uv run gmail-domains filters --min 5 # (opzionale) un filtro Gmail per i domini con almeno 5 email
uv run gmail-domains delete-labels "Vecchia" "Altra" [--yes]   # elimina etichette (non le email)
uv run gmail-domains trash-labels "Vecchia" [--keep-starred] [--yes]  # sposta nel Cestino le email dell'etichetta
```

Scorciatoie con [just](https://github.com/casey/just):

```bash
just sync [--dry-run]                  # come gmail-domains sync
just trash "Domini/monster.com"        # anteprima: quante email andrebbero nel Cestino (speciali escluse)
just trash "Domini/monster.com" --yes  # le sposta davvero nel Cestino
just top [N]                           # le N etichette (default 30) con più email, per ultima email
```

Quota: questo progetto Google ha circa **1.700 unità al minuto per utente**, molto meno del valore
documentato da Google. Una lettura costa 5 unità, quindi `scan` procede a circa 6 email al secondo
e la scansione completa (25.000 email) richiede circa un'ora. Le scritture sono limitate a 1.500 unità/min.
Tutti i comandi riprendono da dove erano arrivati. I dati restano in `data/gmail.db` (SQLite).

### Email future: `sync` o filtri

| | `sync` periodico | `filters` |
|---|---|---|
| Domini mai visti prima | ✅ crea l'etichetta | ❌ solo domini già noti |
| Funziona a PC spento | ❌ recupera alla prossima esecuzione | ✅ lato Gmail |
| Limite | nessuno | 1000 filtri per account |

Puoi usare entrambi. Per `sync` ogni 15 minuti con systemd (utente):

```ini
# ~/.config/systemd/user/gmail-domains.service
[Service]
Type=oneshot
WorkingDirectory=%h/repos/private/AGENTIC/gmail
ExecStart=/usr/bin/uv run gmail-domains sync

# ~/.config/systemd/user/gmail-domains.timer
[Timer]
OnBootSec=5min
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
```

`systemctl --user enable --now gmail-domains.timer`

## Configurazione (`config.toml`, opzionale)

```toml
min_emails = 5                   # sotto questa soglia → Domini/_altri
label_prefix = "Domini"          # Domini/amazon.it
people_label = "Persone"
extra_public_providers = ["mioprovider.it"]
ignore_domains = ["dominio-da-non-etichettare.it"]
```

Se cambi la configurazione dopo `apply`, il successivo `apply`/`sync` sposta le email dalla vecchia
etichetta di dominio alla nuova.
