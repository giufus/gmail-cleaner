import sqlite3

import pytest

from gmail_domains import classify, store
from gmail_domains.cli import build_plan, top_labels
from gmail_domains.config import Config

CFG = Config(ignore_domains=["spammer.it"])


@pytest.mark.parametrize(
    "header, expected",
    [
        ('"Amazon.it" <auto-confirm@amazon.it>', "auto-confirm@amazon.it"),
        ("Mario Rossi <Mario.Rossi@Libero.IT>", "mario.rossi@libero.it"),
        ("noreply@news.example.co.uk", "noreply@news.example.co.uk"),
        ("=?UTF-8?B?SW50ZXNhIFNhbnBhb2xv?= <info@intesasanpaolo.com>", "info@intesasanpaolo.com"),
        ("Rossi, Mario <m.rossi@azienda.it>", "m.rossi@azienda.it"),
        ("", None),
        ("Mailer-Daemon", None),
    ],
)
def test_sender_address(header, expected):
    assert classify.sender_address(header) == expected


@pytest.mark.parametrize(
    "host, label",
    [
        ("amazon.it", "Domini/amazon.it"),
        ("marketplace.amazon.it", "Domini/amazon.it"),
        ("news.amazon.co.uk", "Domini/amazon.co.uk"),
        ("amazon.com", "Domini/amazon.com"),
        ("gmail.com", "Persone"),
        ("libero.it", "Persone"),
        ("proton.me", "Persone"),
        ("mail.proton.me", "Domini/proton.me"),
        ("mail.spammer.it", None),
        (None, None),
    ],
)
def test_label_for(host, label):
    assert classify.label_for(host, CFG) == label


def test_extra_providers_and_prefix():
    cfg = Config(label_prefix="Mittenti", extra_public_providers=["Example.org"])
    assert classify.label_for("example.org", cfg) == "Persone"
    assert classify.label_for("x.y.it", cfg) == "Mittenti/y.it"
    assert classify.domain_of_label("Mittenti/y.it", cfg) == "y.it"


def test_build_plan_skips_already_applied():
    conn = sqlite3.connect(":memory:")
    conn.executescript(store.SCHEMA)
    store.insert_messages(conn, [
        ("1", "t1", "", "a@news.amazon.it", "news.amazon.it", 0, ""),
        ("2", "t2", "", "b@amazon.it", "amazon.it", 0, ""),
        ("3", "t3", "", "c@gmail.com", "gmail.com", 0, ""),
        ("4", "t4", "", None, None, 0, ""),
    ])
    store.mark_applied(conn, ["2"], "Domini/amazon.it")
    plan = build_plan(conn, CFG)
    assert plan.totals == {"Domini/amazon.it": 2, "Persone": 1}
    assert plan.todo == {("Domini/amazon.it", None): ["1"], ("Persone", None): ["3"]}
    assert plan.no_sender == 1


def test_build_plan_threshold_moves_rare_domains_to_others():
    conn = sqlite3.connect(":memory:")
    conn.executescript(store.SCHEMA)
    store.insert_messages(conn, [
        ("1", "t", "", "a@amazon.it", "amazon.it", 0, ""),
        ("2", "t", "", "b@amazon.it", "amazon.it", 0, ""),
        ("3", "t", "", "c@raro.it", "raro.it", 0, ""),
        ("4", "t", "", "d@gmail.com", "gmail.com", 0, ""),
        ("5", "t", "", "e@nuovo.it", "nuovo.it", 0, ""),
        ("6", "t", "", "f@nuovo.it", "nuovo.it", 0, ""),
    ])
    # nuovo.it era sotto soglia (in _altri) e ora l'ha raggiunta: va spostato
    store.mark_applied(conn, ["5"], "Domini/_altri")
    plan = build_plan(conn, Config(min_emails=2))
    assert plan.totals == {"Domini/amazon.it": 2, "Domini/nuovo.it": 2, "Domini/_altri": 1, "Persone": 1}
    assert plan.todo[("Domini/nuovo.it", "Domini/_altri")] == ["5"]
    assert plan.todo[("Domini/_altri", None)] == ["3"]
    assert plan.rare_domains == {"Domini/raro.it": 1}


def test_top_labels_counts_then_sorts_by_last_email():
    names = {"Label_21": "Popolo33"}
    rows = [
        ("Domini/a.it", "INBOX", 100),
        ("Domini/a.it", "", 200),
        ("Domini/a.it", "", 150),
        ("Persone", "Label_21", 50),   # email in Persone e in Popolo33
        ("Persone", "Label_21", 60),
        ("Domini/b.it", "", 999),      # una sola email: fuori dalla top 3
        (None, "Label_21", 70),
    ]
    assert top_labels(rows, names, 3) == [
        ("Domini/a.it", 3, 200),
        ("Popolo33", 3, 70),
        ("Persone", 2, 60),
    ]
