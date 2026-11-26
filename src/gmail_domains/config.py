"""Percorsi e configurazione utente (config.toml, opzionale)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .providers import PUBLIC_PROVIDERS


def home_dir() -> Path:
    """Cartella che contiene credentials.json, token.json, config.toml e data/."""
    env = os.environ.get("GMAIL_DOMAINS_HOME")
    if env:
        return Path(env).expanduser().resolve()
    # layout src/: <root>/src/gmail_domains/config.py
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def credentials(self) -> Path:
        return self.root / "credentials.json"

    @property
    def token(self) -> Path:
        return self.root / "token.json"

    @property
    def config(self) -> Path:
        return self.root / "config.toml"

    @property
    def data(self) -> Path:
        d = self.root / "data"
        d.mkdir(exist_ok=True)
        return d

    @property
    def db(self) -> Path:
        return self.data / "gmail.db"


@dataclass
class Config:
    # Etichetta padre: le etichette diventano "Domini/amazon.it"
    label_prefix: str = "Domini"
    # Etichetta unica per i mittenti dei provider pubblici (gmail.com, libero.it, ...)
    people_label: str = "Persone"
    # Domini con meno email di così finiscono in "<prefisso>/<others_label>"
    min_emails: int = 1
    others_label: str = "_altri"
    # Provider pubblici aggiuntivi oltre a quelli predefiniti
    extra_public_providers: list[str] = field(default_factory=list)
    # Domini da non etichettare affatto
    ignore_domains: list[str] = field(default_factory=list)
    # Quali messaggi considerare: tutti i ricevuti (spam e cestino esclusi dall'API)
    scan_query: str = "-in:sent -in:draft -in:chats"

    @property
    def others_full_label(self) -> str:
        return f"{self.label_prefix}/{self.others_label}"

    @property
    def public_providers(self) -> frozenset[str]:
        return PUBLIC_PROVIDERS | {d.strip().lower() for d in self.extra_public_providers}

    @property
    def ignored(self) -> frozenset[str]:
        return frozenset(d.strip().lower() for d in self.ignore_domains)


def load_config(paths: Paths) -> Config:
    if not paths.config.exists():
        return Config()
    with paths.config.open("rb") as fh:
        raw = tomllib.load(fh)
    known = Config.__dataclass_fields__.keys()
    unknown = set(raw) - set(known)
    if unknown:
        raise SystemExit(f"config.toml: chiavi sconosciute {sorted(unknown)}")
    return Config(**raw)
