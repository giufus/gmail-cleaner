"""Dal campo From all'etichetta di dominio."""

from __future__ import annotations

import re
from email.utils import getaddresses

import tldextract

from .config import Config

# Usa la Public Suffix List inclusa nel pacchetto: niente rete, risultati stabili.
_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())

_ADDR_FALLBACK = re.compile(r"([^\s<>\"',;:]+@[A-Za-z0-9.-]+)")


def sender_address(from_header: str | None) -> str | None:
    """Primo indirizzo email valido nel campo From, in minuscolo."""
    if not from_header:
        return None
    for _name, addr in getaddresses([from_header]):
        addr = addr.strip()
        if "@" in addr and not addr.endswith("@"):
            return addr.lower()
    match = _ADDR_FALLBACK.search(from_header)
    return match.group(1).lower() if match else None


def host_of(address: str | None) -> str | None:
    """Parte dopo la @ (es. news.amazon.it)."""
    if not address or "@" not in address:
        return None
    host = address.rsplit("@", 1)[1].strip().strip(".").lower()
    return host or None


def registrable_domain(host: str) -> str:
    """Dominio principale: news.amazon.co.uk -> amazon.co.uk."""
    ext = _EXTRACT(host)
    return ext.top_domain_under_public_suffix or host


def label_for(host: str | None, cfg: Config) -> str | None:
    """Etichetta Gmail per un mittente, o None se non va etichettato."""
    if not host:
        return None
    domain = registrable_domain(host)
    if domain in cfg.ignored:
        return None
    # Le persone scrivono da mario@gmail.com; i sottodomini (mail.proton.me,
    # accounts.google.com) sono servizi del provider, non persone.
    if domain in cfg.public_providers and host == domain:
        return cfg.people_label
    return f"{cfg.label_prefix}/{domain}"


def domain_of_label(label: str, cfg: Config) -> str | None:
    """Inverso di label_for per le etichette di dominio."""
    prefix = cfg.label_prefix + "/"
    return label[len(prefix):] if label.startswith(prefix) else None
