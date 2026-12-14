# pipeline-guardian

[![CI](https://github.com/GiuseppeRusso14/pipeline-guardian/actions/workflows/ci.yml/badge.svg)](https://github.com/GiuseppeRusso14/pipeline-guardian/actions/workflows/ci.yml)

Un sistema di agenti che sorveglia pipeline di dati e automazioni. Quando un'esecuzione fallisce, o un dato manca o è anomalo, raccoglie le prove con strumenti di sola lettura, cerca incidenti simili e procedure di intervento, e scrive una diagnosi strutturata: categoria del guasto, causa, prove, livello di confidenza, azione consigliata. Un secondo agente controlla che le prove sostengano davvero la diagnosi.

Deve anche riconoscere quando non c'è nessun guasto: nei giorni festivi la fonte non pubblica nulla, e non è un errore.

## Stato

| Tappa | Contenuto | Stato |
|---|---|---|
| 0 | Impostazione del progetto, pipeline dimostrativa con interruttori dei guasti | **in corso** |
| 1 | LLM tramite API, diagnosi strutturata del log di un'esecuzione fallita | prevista |
| 2 | Agente con tool calling e approvazione umana per l'unica azione che modifica qualcosa | prevista |
| 3 | RAG su procedure e incidenti passati (Qdrant) | prevista |
| 4 | Server MCP | prevista |
| 5 | Sistema multi-agente con LangGraph: triage, indagine, revisione, rapporto | prevista |
| 6 | Valutazione su scenari di guasto registrati e confronto tra modelli | prevista |
| 7 | Docker Compose, architettura, uso su una pipeline reale | prevista |

## La pipeline dimostrativa

Per avere qualcosa di vero da sorvegliare, il repository contiene una piccola pipeline con la stessa forma di una di produzione: i [tassi di cambio di riferimento dell'euro](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html), pubblicati dalla Banca Centrale Europea in ogni giorno lavorativo del sistema TARGET.

```
XML giornaliero BCE ──────┐             ┌─> history.json ─┐
                          ├─> validate ─┤                 ├─> ramo `data` (GitHub Contents API)
Data API BCE (riserva) ───┘             └─> status.json ──┘
```

- **Acquisizione:** il file XML giornaliero; in caso di errori di rete, la Data Portal API della BCE come fonte di riserva ([D3](docs/decisions.md#d3-the-fallback-source-is-tried-only-on-network-errors-by-default)).
- **Validazione:** valute obbligatorie, numero di valute, valori positivi, data attesa. Volutamente ingenua ([D4](docs/decisions.md#d4-validation-is-deliberately-naive)).
- **Archiviazione:** storico e stato in JSON sul ramo `data` ([D2](docs/decisions.md#d2-data-lives-on-a-data-branch-written-through-the-github-contents-api)). Endpoint di stato: [`status.json`](https://raw.githubusercontent.com/GiuseppeRusso14/pipeline-guardian/data/status.json).
- **Pianificazione:** GitHub Actions, nei giorni feriali alle 15:30 UTC, dopo la pubblicazione della BCE. Alle 20:30 UTC una seconda esecuzione di recupero lavora solo se il dato del giorno manca ancora ([D10](docs/decisions.md#d10-a-late-start-is-provoked-with-a-catch-up-slot)).

### Esecuzione in locale

Serve [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run demo-pipeline run                      # i tassi di oggi, nella cartella ./data
uv run demo-pipeline run --as-of 2026-05-01   # riproduce un giorno passato (qui un festivo TARGET)
uv run demo-pipeline run --slot catchup       # recupero: lavora solo se il dato di oggi manca
uv run demo-pipeline backfill --from 2026-11-01
uv run demo-pipeline status
```

La configurazione passa da variabili d'ambiente: vedi [`.env.example`](.env.example).

### Interruttori dei guasti

Ogni interruttore riproduce un guasto avvenuto davvero in una pipeline di produzione. Produce solo i sintomi, senza tracce nei log, così il guardiano deve risalire alla causa dalle prove ([D6](docs/decisions.md#d6-fault-switches-reproduce-symptoms-only-and-leave-no-trace)).

| `PIPELINE_FAULT` | Cosa succede | Problema reale corrispondente |
|---|---|---|
| `source_403` | La fonte principale risponde 403 con la pagina di blocco del CDN; la riserva non viene tentata | Blocco degli indirizzi IP del runner da parte del CDN |
| `source_timeout` | La fonte principale non risponde; subentra la riserva | Fonte irraggiungibile |
| `format_change` | L'XML della fonte principale cambia struttura | Errori di parsing dopo un cambio della fonte |
| `history_lost` | L'esecuzione parte da uno storico vuoto e lo sovrascrive | Dati persi a un nuovo rilascio |
| `bad_secret` | Il token usato per scrivere i dati non è valido; GitHub risponde 401 | Segreto scaduto o sbagliato |
| `out_of_range` | I valori vengono salvati 100 volte più grandi; la validazione li lascia passare | Formula di calcolo sbagliata |
| `late_start` | L'esecuzione delle 15:30 non fa nulla; il dato arriva alle 20:30 con quella di recupero ([D10](docs/decisions.md#d10-a-late-start-is-provoked-with-a-catch-up-slot)) | Cron di GitHub in ritardo di 5–7 ore |
| `--as-of <festivo>` | Nessun dato nuovo: l'esecuzione fallisce con `NoNewData` ([D7](docs/decisions.md#d7-holidays-are-reproduced-by-replaying-a-past-day-not-by-a-fault-switch)) | Falso allarme da riconoscere |

In locale: `PIPELINE_FAULT=source_403 uv run demo-pipeline run`. Si possono combinare più guasti, separati da virgole.

Su GitHub Actions il valore arriva dal segreto del repository `PIPELINE_FAULT`, che va tenuto a `none` quando nessun guasto è attivo:

```sh
gh secret set PIPELINE_FAULT --body source_403    # attiva un guasto
gh workflow run pipeline.yml                      # esegue subito invece di aspettare la pianificazione
gh secret set PIPELINE_FAULT --body none          # torna alla normalità
gh workflow run pipeline.yml -f command=backfill  # ripristina lo storico dopo history_lost
```

## Sviluppo

```sh
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
```

I test non usano la rete: lavorano su risposte vere della BCE registrate in `tests/fixtures/`.

Le scelte di progetto, con le alternative scartate, sono in [`docs/decisions.md`](docs/decisions.md).

## Licenza

[MIT](LICENSE)
