"""gmail-domains: etichetta ogni email ricevuta con il dominio del mittente."""

from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from . import classify, gmail, store
from .config import Config, Paths, home_dir, load_config


# ------------------------------------------------------------------------- plan

@dataclass
class Plan:
    # (etichetta da applicare, etichetta applicata in precedenza da questa app) -> id
    todo: dict[tuple[str, str | None], list[str]] = field(default_factory=lambda: defaultdict(list))
    totals: Counter = field(default_factory=Counter)
    hosts: dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))
    senders: dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))
    rare_domains: Counter = field(default_factory=Counter)  # domini sotto soglia -> email
    no_sender: int = 0
    ignored: int = 0
    messages: int = 0


def build_plan(conn, cfg: Config) -> Plan:
    plan = Plan()
    rows = store.live_messages(conn)
    base: dict[str, str] = {}
    counts: Counter = Counter()
    for mid, _address, host, _applied in rows:
        plan.messages += 1
        if not host:
            plan.no_sender += 1
            continue
        label = classify.label_for(host, cfg)
        if label is None:
            plan.ignored += 1
            continue
        base[mid] = label
        counts[label] += 1

    for mid, address, host, applied in rows:
        label = base.get(mid)
        if label is None:
            continue
        if label != cfg.people_label and counts[label] < cfg.min_emails:
            plan.rare_domains[label] += 1
            label = cfg.others_full_label
        plan.totals[label] += 1
        plan.hosts[label][host] += 1
        plan.senders[label][address] += 1
        if applied != label:
            plan.todo[(label, applied)].append(mid)
    return plan


# --------------------------------------------------------------------- commands

def _svc(paths: Paths):
    return gmail.service(gmail.get_credentials(paths))


def _date(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000).date().isoformat() if ms else "-"


def cmd_auth(args, paths: Paths, cfg: Config) -> None:
    creds = gmail.get_credentials(paths, interactive=True)
    profile = gmail.whoami(gmail.service(creds))
    print(f"Autenticato come {profile['emailAddress']} "
          f"({profile.get('messagesTotal', '?')} messaggi, {profile.get('threadsTotal', '?')} conversazioni)")


def _scan(svc, conn, query: str, limit: int | None) -> None:
    started = int(time.time())
    print(f"Query: {query}", file=sys.stderr)
    ids = gmail.list_message_ids(svc, query, limit)
    known = store.known_ids(conn)
    todo = [i for i in ids if i not in known]
    print(f"\n{len(ids)} messaggi ricevuti, {len(todo)} nuovi da leggere", file=sys.stderr)

    def on_batch(results: list[dict], gone: list[str]) -> None:
        rows = []
        for r in results:
            headers = {h["name"].lower(): h["value"] for h in r.get("payload", {}).get("headers", [])}
            from_raw = headers.get("from", "")
            address = classify.sender_address(from_raw)
            rows.append((r["id"], r.get("threadId"), from_raw, address, classify.host_of(address),
                         int(r.get("internalDate", 0)), ",".join(r.get("labelIds", []))))
        store.insert_messages(conn, rows)
        store.mark_gone(conn, gone)
        conn.commit()

    errors = gmail.fetch_senders(svc, todo, on_batch) if todo else []
    if errors:
        print(f"{len(errors)} messaggi non letti, es.: {errors[0]}", file=sys.stderr)
    if not limit and not errors:
        store.set_meta(conn, "last_scan_epoch", str(started))
        conn.commit()


def cmd_scan(args, paths: Paths, cfg: Config) -> None:
    query = cfg.scan_query + (f" after:{args.since}" if args.since else "")
    with store.connect(paths.db) as conn:
        _scan(_svc(paths), conn, query, args.limit)
        total = conn.execute("SELECT COUNT(*) FROM messages WHERE gone = 0").fetchone()[0]
    print(f"Archivio locale: {total} messaggi. Prossimo passo: gmail-domains report")


def cmd_report(args, paths: Paths, cfg: Config) -> None:
    with store.connect(paths.db) as conn:
        plan = build_plan(conn, cfg)
    if not plan.messages:
        raise SystemExit("Archivio vuoto: esegui prima gmail-domains scan")

    out = paths.data / "domini.csv"
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["etichetta", "email", "da_etichettare", "sottodomini", "mittenti_principali"])
        for label, n in plan.totals.most_common():
            w.writerow([label, n, len(plan.todo.get(label, [])),
                        " ".join(h for h, _ in plan.hosts[label].most_common(5)),
                        " ".join(f"{a}({c})" for a, c in plan.senders[label].most_common(5))])

    domain_labels = [l for l in plan.totals if l not in (cfg.people_label, cfg.others_full_label)]
    singles = sum(1 for l in domain_labels if plan.totals[l] == 1)
    print(f"Messaggi ricevuti in archivio : {plan.messages}")
    print(f"Etichette di dominio          : {len(domain_labels)} (soglia {cfg.min_emails} email,"
          f" {singles} con una sola email)")
    print(f"'{cfg.others_full_label}'                : {plan.totals.get(cfg.others_full_label, 0)} email"
          f" da {len(plan.rare_domains)} domini")
    print(f"'{cfg.people_label}' (provider pubblici)  : {plan.totals.get(cfg.people_label, 0)} email")
    print(f"Senza mittente leggibile      : {plan.no_sender}")
    print(f"Domini ignorati (config)      : {plan.ignored}")
    print(f"Email ancora da etichettare   : {sum(len(v) for v in plan.todo.values())}")
    print(f"\nPrime {args.top} etichette:")
    for label, n in plan.totals.most_common(args.top):
        top = plan.senders[label].most_common(1)[0][0]
        print(f"  {n:7d}  {label:45s} {top}")
    print(f"\nElenco completo: {out}")


def cmd_labels(args, paths: Paths, cfg: Config) -> None:
    svc = _svc(paths)
    labels = [l for l in gmail.list_labels(svc) if l.get("type") == "user"]
    ours = lambda n: n == cfg.label_prefix or n.startswith(cfg.label_prefix + "/") or n == cfg.people_label
    if not args.all:
        labels = [l for l in labels if not ours(l["name"])]
    filters = gmail.list_filters(svc)
    in_filters = Counter(lid for f in filters for lid in f.get("action", {}).get("addLabelIds", []))

    rows = []
    for i, label in enumerate(sorted(labels, key=lambda l: l["name"].lower()), 1):
        print(f"\r  analizzo {i}/{len(labels)}", end="", file=sys.stderr, flush=True)
        d = gmail.label_details(svc, label["id"])
        latest = gmail.latest_message_ms(svc, label["id"]) if d.get("messagesTotal") else None
        rows.append({
            "etichetta": label["name"],
            "email": d.get("messagesTotal", 0),
            "conversazioni": d.get("threadsTotal", 0),
            "non_lette": d.get("messagesUnread", 0),
            "ultima_email": _date(latest),
            "filtri": in_filters.get(label["id"], 0),
            "id": label["id"],
        })
    print(file=sys.stderr)

    out = paths.data / "etichette.csv"
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["etichetta"])
        w.writeheader()
        w.writerows(rows)
    print(f"{'email':>7} {'ultima':>10} {'filtri':>6}  etichetta")
    for r in rows:
        print(f"{r['email']:7d} {r['ultima_email']:>10} {r['filtri']:6d}  {r['etichetta']}")
    print(f"\n{len(rows)} etichette utente, {len(filters)} filtri in Gmail. CSV: {out}")


def _exclude_trash_and_spam(svc, conn) -> None:
    """Le email spostate nel Cestino/Spam dopo la scansione non vanno etichettate."""
    for label in ("TRASH", "SPAM"):
        ids = gmail.list_message_ids(svc, label_ids=[label], include_spam_trash=True)
        store.mark_gone(conn, ids)
    conn.commit()


def _apply(svc, conn, cfg: Config, dry_run: bool) -> None:
    _exclude_trash_and_spam(svc, conn)
    plan = build_plan(conn, cfg)
    todo = {key: ids for key, ids in plan.todo.items() if ids}
    total = sum(len(v) for v in todo.values())
    by_label = Counter()
    for (label, _old), ids in todo.items():
        by_label[label] += len(ids)
    moving = sum(len(ids) for (_label, old), ids in todo.items() if old)
    print(f"{total} email da etichettare con {len(by_label)} etichette"
          f" ({moving} cambiano etichetta)", file=sys.stderr)
    if dry_run or not todo:
        for label, n in by_label.most_common(20):
            print(f"  {n:7d}  {label}")
        if dry_run:
            print("(prova: nessuna modifica fatta)")
        return
    label_ids = gmail.ensure_labels(svc, sorted(by_label))
    print(file=sys.stderr)
    all_ids = {l["name"].lower(): l["id"] for l in gmail.list_labels(svc)}
    done = 0
    for (label, old), ids in sorted(todo.items(), key=lambda kv: kv[0][0]):
        remove = all_ids.get(old.lower()) if old else None  # solo etichette messe da questa app
        missing = set(gmail.modify_labels(svc, ids, add=label_ids[label], remove=remove))
        store.mark_applied(conn, [i for i in ids if i not in missing], label)
        store.mark_gone(conn, missing)
        conn.commit()
        done += len(ids)
        print(f"\r  etichettate {done}/{total}  ", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    print(f"Fatto: {done} email etichettate con {len(by_label)} etichette.")


def cmd_apply(args, paths: Paths, cfg: Config) -> None:
    with store.connect(paths.db) as conn:
        _apply(_svc(paths), conn, cfg, args.dry_run)


def cmd_sync(args, paths: Paths, cfg: Config) -> None:
    """Legge le email arrivate dall'ultima scansione e le etichetta (anche domini nuovi)."""
    svc = _svc(paths)
    with store.connect(paths.db) as conn:
        last = store.get_meta(conn, "last_scan_epoch")
        if not last:
            raise SystemExit("Nessuna scansione completa: esegui prima gmail-domains scan")
        since = int(last) - 2 * 86400  # margine per email consegnate in ritardo
        _scan(svc, conn, f"{cfg.scan_query} after:{since}", None)
        _apply(svc, conn, cfg, args.dry_run)


def cmd_filters(args, paths: Paths, cfg: Config) -> None:
    svc = _svc(paths)
    with store.connect(paths.db) as conn:
        plan = build_plan(conn, cfg)
    existing = gmail.list_filters(svc)
    have = {(f.get("criteria", {}).get("from", "").lower(), tuple(f.get("action", {}).get("addLabelIds", [])))
            for f in existing}
    label_ids = {l["name"].lower(): l["id"] for l in gmail.list_labels(svc)}

    new: list[tuple[str, str, str]] = []
    not_applied = 0
    min_emails = args.min if args.min is not None else cfg.min_emails
    for label, n in plan.totals.most_common():
        if n < min_emails or label == cfg.others_full_label:
            continue
        if label == cfg.people_label:
            providers = sorted({classify.registrable_domain(h) for h in plan.hosts[label]})
            criteria = " OR ".join(providers)
        else:
            criteria = classify.domain_of_label(label, cfg)
        lid = label_ids.get(label.lower())
        if lid is None:
            not_applied += 1
            continue
        if (criteria.lower(), (lid,)) not in have:
            new.append((label, criteria, lid))

    print(f"Filtri esistenti: {len(existing)}. Da creare: {len(new)} (domini con almeno {min_emails} email)")
    if not_applied:
        print(f"{not_applied} etichette non ancora create in Gmail: esegui prima gmail-domains apply")
    if len(existing) + len(new) > gmail.GMAIL_FILTER_LIMIT:
        raise SystemExit(f"Supererei il limite di {gmail.GMAIL_FILTER_LIMIT} filtri di Gmail: aumenta --min")
    if args.dry_run:
        for label, criteria, _ in new[:20]:
            print(f"  from:({criteria}) -> {label}")
        print("(prova: nessun filtro creato)")
        return
    for i, (label, criteria, lid) in enumerate(new, 1):
        gmail.create_filter(svc, criteria, lid)
        print(f"\r  creati {i}/{len(new)}", end="", file=sys.stderr, flush=True)
        time.sleep(0.2)
    print(file=sys.stderr)
    print(f"Fatto: {len(new)} filtri creati.")


def cmd_trash_labels(args, paths: Paths, cfg: Config) -> None:
    """Sposta nel Cestino tutte le email con le etichette indicate."""
    svc = _svc(paths)
    by_name = {l["name"].lower(): l for l in gmail.list_labels(svc) if l.get("type") == "user"}
    ids: set[str] = set()
    for name in args.names:
        label = by_name.get(name.lower())
        if not label:
            raise SystemExit(f"Etichetta non trovata: {name}")
        found = gmail.list_message_ids(svc, label_ids=[label["id"]])
        starred = set(gmail.list_message_ids(svc, label_ids=[label["id"], "STARRED"]))
        if args.keep_starred:
            found = [i for i in found if i not in starred]
            note = f"{len(starred)} speciali escluse"
        else:
            note = f"{len(starred)} speciali incluse"
        ids.update(found)
        print(f"  {label['name']}: {len(found)} email ({note})", file=sys.stderr)
    print(f"Totale: {len(ids)} email da spostare nel Cestino")
    if not args.yes:
        print("(prova: aggiungi --yes per spostarle davvero nel Cestino)")
        return
    gmail.trash(svc, sorted(ids))
    with store.connect(paths.db) as conn:
        store.mark_gone(conn, ids)
    print(f"Fatto: {len(ids)} email nel Cestino (recuperabili per 30 giorni).")


def top_labels(rows, label_names: dict[str, str], n: int) -> list[tuple[str, int, int]]:
    """Le n etichette con più email, ordinate per ultima email (più recente prima).

    rows: (applied_label, label_ids, internal_date_ms). Le etichette di dominio vengono da
    applied_label, le altre etichette utente (es. Popolo33) dagli id Gmail in label_ids.
    """
    count: Counter[str] = Counter()
    last: dict[str, int] = {}
    for applied, label_ids, ts in rows:
        labels = {label_names[i] for i in (label_ids or "").split(",") if i in label_names}
        if applied:
            labels.add(applied)
        for label in labels:
            count[label] += 1
            last[label] = max(last.get(label, 0), ts or 0)
    top = [label for label, _ in count.most_common(n)]
    top.sort(key=lambda label: last[label], reverse=True)
    return [(label, count[label], last[label]) for label in top]


def cmd_top(args, paths: Paths, cfg: Config) -> None:
    """Classifica dall'archivio locale: nessuna lettura delle email, solo l'elenco etichette."""
    names = {l["id"]: l["name"] for l in gmail.list_labels(_svc(paths)) if l.get("type") == "user"}
    with store.connect(paths.db) as conn:
        rows = store.live_label_rows(conn)
        scanned = store.get_meta(conn, "last_scan_epoch")
    top = top_labels(rows, names, args.n)
    if scanned:
        print(f"Dati aggiornati al {datetime.fromtimestamp(int(scanned)):%Y-%m-%d %H:%M} (sync per aggiornarli)")
    width = max((len(label) for label, _, _ in top), default=9)
    print(f"{'#':>3}  {'Etichetta':<{width}}  {'Email':>6}  Ultima email")
    for i, (label, n, ts) in enumerate(top, 1):
        print(f"{i:>3}  {label:<{width}}  {n:>6}  {datetime.fromtimestamp(ts / 1000):%Y-%m-%d}")


def cmd_delete_labels(args, paths: Paths, cfg: Config) -> None:
    svc = _svc(paths)
    by_name = {l["name"].lower(): l for l in gmail.list_labels(svc) if l.get("type") == "user"}
    targets = []
    for name in args.names:
        label = by_name.get(name.lower())
        if not label:
            print(f"  non trovata: {name}")
            continue
        d = gmail.label_details(svc, label["id"])
        targets.append(label)
        print(f"  {label['name']}: {d.get('messagesTotal', 0)} email (le email NON vengono cancellate)")
    if not args.yes:
        print("(prova: aggiungi --yes per eliminare davvero queste etichette)")
        return
    for label in targets:
        gmail.delete_label(svc, label["id"])
        print(f"  eliminata: {label['name']}")


# ------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="gmail-domains", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("auth", help="collega l'account Gmail (apre il browser)")

    s = sub.add_parser("scan", help="legge il mittente di tutte le email ricevute (riprende da dove era rimasto)")
    s.add_argument("--since", help="solo email dopo questa data (YYYY/MM/DD)")
    s.add_argument("--limit", type=int, help="legge al massimo N messaggi (per provare)")

    s = sub.add_parser("report", help="riepilogo per dominio + data/domini.csv")
    s.add_argument("--top", type=int, default=40)

    s = sub.add_parser("labels", help="analizza le etichette esistenti + data/etichette.csv")
    s.add_argument("--all", action="store_true", help="includi anche le etichette create da questa app")

    s = sub.add_parser("apply", help="crea le etichette di dominio e le applica")
    s.add_argument("--dry-run", action="store_true")

    s = sub.add_parser("sync", help="etichetta le email arrivate dall'ultima scansione")
    s.add_argument("--dry-run", action="store_true")

    s = sub.add_parser("filters", help="crea un filtro Gmail per dominio, per le email future")
    s.add_argument("--min", type=int, help="solo domini con almeno N email (default: min_emails)")
    s.add_argument("--dry-run", action="store_true")

    s = sub.add_parser("top", help="le N etichette con più email, ordinate per ultima email")
    s.add_argument("n", nargs="?", type=int, default=30)

    s = sub.add_parser("delete-labels", help="elimina etichette (non le email)")
    s.add_argument("names", nargs="+")
    s.add_argument("--yes", action="store_true", help="conferma l'eliminazione")

    s = sub.add_parser("trash-labels", help="sposta nel Cestino tutte le email con queste etichette")
    s.add_argument("names", nargs="+")
    s.add_argument("--yes", action="store_true", help="conferma lo spostamento nel Cestino")
    s.add_argument("--keep-starred", action="store_true", help="non toccare le email speciali (con stella)")

    args = p.parse_args(argv)
    paths = Paths(home_dir())
    cfg = load_config(paths)
    commands = {
        "auth": cmd_auth, "scan": cmd_scan, "report": cmd_report, "labels": cmd_labels,
        "apply": cmd_apply, "sync": cmd_sync, "filters": cmd_filters, "delete-labels": cmd_delete_labels,
        "trash-labels": cmd_trash_labels, "top": cmd_top,
    }
    try:
        commands[args.cmd](args, paths, cfg)
    except KeyboardInterrupt:
        raise SystemExit("\nInterrotto: i dati già letti sono salvati, rilancia per continuare.")
