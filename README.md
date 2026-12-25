# TCG Manager v0.1.0

Gestor local de la colección Magic: The Gathering y Gundam Card Game. Sorted es la fuente del inventario físico; SQLite conserva cantidades, decks, variantes e historial de cada exportación completa.

## Requisitos

- Python 3.9 o posterior.
- No requiere dependencias externas ni credenciales.

## Uso en Windows

```powershell
py -3 tcg.py summary
py -3 tcg.py list --game gun --status available
py -3 tcg.py list --game mtg --status deck
py -3 tcg.py history
py -3 tcg.py review
```

La base incluida ya contiene la colección inicial de 133 cartas. Para actualizarla, exporta toda la colección desde Sorted y ejecuta:

```powershell
py -3 tcg.py import "C:\ruta\Sorted_collection.csv" --full
```

Cada importación reemplaza el estado vigente y conserva el historial. Un CSV incompleto se rechaza si desaparecen listas existentes; `--allow-missing-lists` solo debe usarse cuando esas listas se eliminaron o renombraron intencionalmente.

## Pruebas

```powershell
py -3 -m unittest discover -s tests -v
```

Las pruebas usan bases temporales y no modifican `data/tcg.sqlite3`.

## Hoja de ruta

- **0.1.0:** inventario SQLite, importación CSV e historial.
- **0.2.0:** integración de Scryfall y Deckodex para enriquecer el catálogo.
- **0.3.0:** interfaz gráfica.
- **0.4.0:** ventas e intercambios.
- **0.5.0:** Deck Builder inteligente.

