"""Accesso alla Gmail API: autenticazione, lettura mittenti, etichette, filtri."""

from __future__ import annotations

import os
import sys
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpRequest
from httplib2.error import ServerNotFoundError

from .config import Paths

# gmail.modify: leggere e cambiare etichette (NON permette la cancellazione definitiva)
# gmail.settings.basic: creare filtri
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.settings.basic",
]

GMAIL_FILTER_LIMIT = 1000
_RATE_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}

SETUP_HELP = """\
Manca credentials.json in {path}.
Crea un client OAuth di tipo "App desktop" su https://console.cloud.google.com/
(vedi README.md, sezione "Configurazione una tantum") e salvalo con quel nome."""


# --------------------------------------------------------------------------- auth

def _save_token(creds: Credentials, path: Path) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(creds.to_json())


def get_credentials(paths: Paths, interactive: bool = False) -> Credentials:
    creds: Credentials | None = None
    if paths.token.exists():
        creds = Credentials.from_authorized_user_file(str(paths.token), SCOPES)
        if creds.valid and creds.has_scopes(SCOPES):
            return creds
        if creds.expired and creds.refresh_token and creds.has_scopes(SCOPES):
            try:
                creds.refresh(Request())
                _save_token(creds, paths.token)
                return creds
            except RefreshError as exc:
                if not interactive:
                    raise SystemExit(f"Token scaduto o revocato ({exc}). Esegui: gmail-domains auth")
    if not interactive:
        raise SystemExit("Non autenticato. Esegui: gmail-domains auth")
    if not paths.credentials.exists():
        raise SystemExit(SETUP_HELP.format(path=paths.root))
    flow = InstalledAppFlow.from_client_secrets_file(str(paths.credentials), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, prompt="consent")
    _save_token(creds, paths.token)
    return creds


class ResilientHttpRequest(HttpRequest):
    """Come HttpRequest, ma sopravvive a cadute di rete (DNS, connessione) fino a ~15 minuti."""

    def execute(self, http=None, num_retries=0):
        delay = 5
        for attempt in range(12):
            try:
                return super().execute(http=http, num_retries=num_retries)
            except (ServerNotFoundError, OSError) as exc:
                if attempt == 11:
                    raise
                print(f"\n  rete non disponibile ({type(exc).__name__}), riprovo tra {delay}s",
                      file=sys.stderr, flush=True)
                time.sleep(delay)
                delay = min(120, delay * 2)


def service(creds: Credentials):
    return build("gmail", "v1", credentials=creds, cache_discovery=False,
                 requestBuilder=ResilientHttpRequest)


def whoami(svc) -> dict:
    return svc.users().getProfile(userId="me").execute(num_retries=5)


# ----------------------------------------------------------------------- helpers

def chunks(seq: Sequence, size: int) -> Iterator[Sequence]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _status(exc: HttpError) -> int:
    return int(getattr(exc.resp, "status", 0) or 0)


def _retryable(exc: Exception) -> bool:
    if not isinstance(exc, HttpError):
        return True  # errori di rete
    status = _status(exc)
    if status == 429 or status >= 500:
        return True
    if status == 403:
        try:
            reasons = {d.get("reason") for d in exc.error_details or [] if isinstance(d, dict)}
        except Exception:
            reasons = set()
        return bool(reasons & _RATE_LIMIT_REASONS) or "rate" in str(exc).lower()
    return False


# ---------------------------------------------------------------------- messages

def list_message_ids(
    svc, query: str | None = None, limit: int | None = None, label_ids: list[str] | None = None,
    include_spam_trash: bool = False,
) -> list[str]:
    ids: list[str] = []
    token = None
    while True:
        resp = (
            svc.users()
            .messages()
            .list(userId="me", q=query, labelIds=label_ids, maxResults=500, pageToken=token,
                  includeSpamTrash=include_spam_trash,
                  fields="messages(id),nextPageToken")
            .execute(num_retries=8)
        )
        ids.extend(m["id"] for m in resp.get("messages", []))
        if limit and len(ids) >= limit:
            return ids[:limit]
        token = resp.get("nextPageToken")
        if not token:
            return ids
        print(f"\r  elencati {len(ids)} messaggi…", end="", file=sys.stderr, flush=True)


def fetch_senders(
    svc,
    ids: Sequence[str],
    on_batch: Callable[[list[dict], list[str]], None],
    batch_size: int = 10,
    start_rate: float = 5.0,
    min_rate: float = 1.0,
    max_rate: float = 40.0,
    cooldown: float = 15.0,
    max_attempts: int = 30,
) -> list[tuple[str, str]]:
    """Legge l'intestazione From dei messaggi a ritmo costante e adattivo (email/secondo).

    La quota "unità per minuto per utente" del progetto può essere molto più bassa di
    quella documentata: se Google respinge, pausa di `cooldown` secondi e ritmo -30%;
    se va tutto bene, ritmo +3% a ogni blocco. Le richieste respinte tornano in coda.
    on_batch(risposte, id_inesistenti) viene chiamato dopo ogni blocco.
    Ritorna gli errori non recuperabili come (id, messaggio).
    """
    queue = deque(ids)
    attempts: Counter[str] = Counter()
    errors: list[tuple[str, str]] = []
    total = len(ids)
    done = 0
    rate = start_rate
    t0 = time.monotonic()
    while queue:
        chunk = [queue.popleft() for _ in range(min(batch_size, len(queue)))]
        ok: list[dict] = []
        gone: list[str] = []
        limited: list[str] = []
        failed: list[tuple[str, str]] = []

        def callback(request_id, response, exception):
            if exception is None:
                ok.append(response)
            elif isinstance(exception, HttpError) and _status(exception) == 404:
                gone.append(request_id)
            elif _retryable(exception):
                limited.append(request_id)
            else:
                failed.append((request_id, str(exception)))

        batch = svc.new_batch_http_request(callback=callback)
        for mid in chunk:
            batch.add(
                svc.users().messages().get(
                    userId="me", id=mid, format="metadata", metadataHeaders=["From"],
                    fields="id,threadId,internalDate,labelIds,payload/headers",
                ),
                request_id=mid,
            )
        started = time.monotonic()
        try:
            batch.execute()
        except Exception as exc:  # errore di trasporto: riprova la parte non gestita
            if not _retryable(exc):
                raise
            handled = {r["id"] for r in ok} | set(gone) | set(limited) | {f[0] for f in failed}
            limited.extend(m for m in chunk if m not in handled)
        on_batch(ok, gone)
        errors.extend(failed)
        done += len(ok) + len(gone)
        for mid in limited:
            attempts[mid] += 1
            if attempts[mid] > max_attempts:
                errors.append((mid, "troppi tentativi (rate limit)"))
            else:
                queue.append(mid)
        pause = 0.0
        if limited:
            rate = max(min_rate, rate * 0.7)
            pause = cooldown
        else:
            rate = min(max_rate, rate * 1.03)
        avg = done / max(1e-6, time.monotonic() - t0)
        eta = (total - done) / avg / 60 if avg > 0 else float("inf")
        print(f"\r  letti {done}/{total}  media {avg:4.1f}/s  ritmo {rate:4.1f}/s  ~{eta:.0f} min  ",
              end="", file=sys.stderr, flush=True)
        wait = batch_size / rate + pause - (time.monotonic() - started)
        if wait > 0:
            time.sleep(wait)
    print(file=sys.stderr)
    return errors


class Pacer:
    """Token bucket sulle unità di quota: la quota misurata del progetto è ~1.700 unità/min."""

    def __init__(self, units_per_min: float = 1500.0):
        self.rate = units_per_min / 60.0
        self.capacity = units_per_min / 4
        self.tokens = self.capacity
        self.last = time.monotonic()

    def spend(self, units: float) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= units:
                self.tokens -= units
                return
            time.sleep((units - self.tokens) / self.rate)


PACER = Pacer()
UNITS_MODIFY = 5
UNITS_BATCH_MODIFY = 50


def modify_labels(
    svc, ids: Sequence[str], add: str | None = None, remove: str | None = None
) -> list[str]:
    """Aggiunge/toglie un'etichetta. Ritorna gli id che non esistono più.

    Sotto i 10 messaggi conviene modify singolo (5 unità l'uno) invece di batchModify (50).
    """
    body = {"addLabelIds": [add] if add else [], "removeLabelIds": [remove] if remove else []}
    missing: list[str] = []

    def one(mid: str) -> None:
        PACER.spend(UNITS_MODIFY)
        try:
            svc.users().messages().modify(userId="me", id=mid, body=body).execute(num_retries=8)
        except HttpError as exc:
            if _status(exc) not in (400, 404):
                raise
            missing.append(mid)

    def many(part: Sequence[str]) -> None:
        PACER.spend(UNITS_BATCH_MODIFY)
        try:
            svc.users().messages().batchModify(
                userId="me", body={"ids": list(part), **body}
            ).execute(num_retries=8)
        except HttpError as exc:
            if _status(exc) not in (400, 404):
                raise
            if len(part) < 10:
                for mid in part:
                    one(mid)
                return
            half = len(part) // 2  # isola gli id non validi dividendo a metà
            many(part[:half])
            many(part[half:])

    if len(ids) * UNITS_MODIFY < UNITS_BATCH_MODIFY:
        for mid in ids:
            one(mid)
    else:
        for chunk in chunks(ids, 1000):
            many(chunk)
    return missing


def trash(svc, ids: Sequence[str]) -> None:
    """Sposta nel Cestino (recuperabile per 30 giorni), 1000 messaggi per chiamata."""
    for chunk in chunks(ids, 1000):
        PACER.spend(UNITS_BATCH_MODIFY)
        svc.users().messages().batchModify(
            userId="me", body={"ids": list(chunk), "addLabelIds": ["TRASH"]}
        ).execute(num_retries=8)


# ------------------------------------------------------------------------ labels

def list_labels(svc) -> list[dict]:
    return svc.users().labels().list(userId="me").execute(num_retries=5).get("labels", [])


def label_details(svc, label_id: str) -> dict:
    return svc.users().labels().get(userId="me", id=label_id).execute(num_retries=5)


def latest_message_ms(svc, label_id: str) -> int | None:
    resp = (
        svc.users().messages()
        .list(userId="me", labelIds=[label_id], maxResults=1, includeSpamTrash=False,
              fields="messages(id)")
        .execute(num_retries=5)
    )
    msgs = resp.get("messages") or []
    if not msgs:
        return None
    msg = svc.users().messages().get(
        userId="me", id=msgs[0]["id"], format="minimal", fields="internalDate"
    ).execute(num_retries=5)
    return int(msg["internalDate"])


def ensure_labels(svc, names: Sequence[str]) -> dict[str, str]:
    """Crea le etichette mancanti (e i genitori). Ritorna nome -> id.

    Gmail confronta i nomi senza distinguere maiuscole/minuscole.
    """
    by_name = {l["name"].lower(): l["id"] for l in list_labels(svc)}
    wanted: set[str] = set()
    for name in names:
        parts = name.split("/")
        wanted.update("/".join(parts[: i + 1]) for i in range(len(parts)))
    created = 0
    for name in sorted(wanted, key=lambda n: (n.count("/"), n)):
        if name.lower() in by_name:
            continue
        PACER.spend(5)
        label = svc.users().labels().create(
            userId="me",
            body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
        ).execute(num_retries=5)
        by_name[name.lower()] = label["id"]
        created += 1
        print(f"\r  create {created} etichette", end="", file=sys.stderr, flush=True)
    if created:
        print(f"  create {created} etichette", file=sys.stderr)
    return {name: by_name[name.lower()] for name in names}


def delete_label(svc, label_id: str) -> None:
    PACER.spend(5)
    svc.users().labels().delete(userId="me", id=label_id).execute(num_retries=5)


# ----------------------------------------------------------------------- filters

def list_filters(svc) -> list[dict]:
    return svc.users().settings().filters().list(userId="me").execute(num_retries=5).get("filter", [])


def create_filter(svc, from_criteria: str, label_id: str) -> dict:
    return svc.users().settings().filters().create(
        userId="me",
        body={"criteria": {"from": from_criteria}, "action": {"addLabelIds": [label_id]}},
    ).execute(num_retries=5)
