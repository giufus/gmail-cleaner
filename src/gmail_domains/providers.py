"""Domini di provider email pubblici: i mittenti sono persone, non organizzazioni."""

PUBLIC_PROVIDERS: frozenset[str] = frozenset(
    {
        # Google / Microsoft / Apple / Yahoo / AOL
        "gmail.com", "googlemail.com",
        "hotmail.com", "hotmail.it", "hotmail.co.uk", "hotmail.fr", "hotmail.de", "hotmail.es",
        "outlook.com", "outlook.it", "live.com", "live.it", "msn.com", "windowslive.com",
        "icloud.com", "me.com", "mac.com",
        "yahoo.com", "yahoo.it", "yahoo.co.uk", "yahoo.fr", "yahoo.de", "yahoo.es", "ymail.com",
        "rocketmail.com", "aol.com", "aol.it",
        # Italia
        "libero.it", "virgilio.it", "tiscali.it", "alice.it", "tin.it", "inwind.it",
        "iol.it", "blu.it", "email.it", "fastwebnet.it", "katamail.com", "teletu.it",
        "supereva.it", "jumpy.it",
        # Altri
        "proton.me", "protonmail.com", "protonmail.ch", "pm.me",
        "gmx.com", "gmx.it", "gmx.de", "gmx.net", "gmx.at", "web.de", "mail.com",
        "yandex.com", "yandex.ru", "mail.ru", "zoho.com", "zohomail.eu",
        "tutanota.com", "tutanota.de", "tuta.io", "tuta.com", "hey.com", "fastmail.com",
        "laposte.net", "orange.fr", "free.fr", "wanadoo.fr", "t-online.de", "qq.com", "163.com",
    }
)
