# Zeres FAQ wijzigingslog

Houdt dagelijks automatisch bij wat er verandert in de [FAQ van Zeres](https://www.zeres.nl/faq/).

**Bekijk het overzicht:** https://grasshoppernl.github.io/zeres-faq-log/

## Hoe het werkt

1. Een GitHub Action (`.github/workflows/check-faq.yml`) draait elke ochtend.
2. `scraper/check_faq.py` haalt de FAQ op en vergelijkt die met de vorige versie.
3. Nieuwe, verwijderde, hernoemde en gewijzigde vragen worden gelogd in `docs/data/changes.json`.
4. De webpagina in `docs/` toont de wijzigingen met markeringen per woord.

De ruwe FAQ tekst staat ook in `docs/data/faq.md`, zodat je via de git historie elke versie kunt terugzien.

## Lokaal draaien

```bash
pip install -r scraper/requirements.txt
python scraper/check_faq.py
```

Onofficieel project, niet gelieerd aan Zeres.
