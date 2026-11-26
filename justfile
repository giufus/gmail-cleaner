# Elenca le ricette
default:
    @just --list

# Etichetta le email arrivate dall'ultima scansione (es. `just sync --dry-run`)
sync *flags:
    uv run gmail-domains sync {{flags}}

# Cestina le email dell'etichetta, tranne le speciali (senza --yes è un'anteprima)
trash label *flags:
    uv run gmail-domains trash-labels --keep-starred {{quote(label)}} {{flags}}

# Le N etichette con più email, ordinate per data dell'ultima email (es. `just top 50`)
top n="30":
    uv run gmail-domains top {{n}}
