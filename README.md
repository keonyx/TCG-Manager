# TCG Manager v0.8.0

Gestor local de la colección Magic: The Gathering y Gundam Card Game. SQLite conserva las cantidades, decks, variantes e historial de las importaciones compatibles.

## Juegos y base inicial de cartas

La distribución para compartir comienza con una base SQLite vacía, preparada para recibir la colección de cada usuario.

| Juego compatible | Cartas iniciales | Catálogo externo |
| --- | ---: | --- |
| Magic: The Gathering | 0 | Scryfall |
| Gundam Card Game | 0 | Deckodex |

Una impresión identifica la carta por juego, edición, número de coleccionista, acabado e idioma. Las cantidades representan copias físicas. El registro de Magic se enriquece con Scryfall y el de Gundam con Deckodex. Ambos catálogos proporcionan los datos necesarios para la validación y el análisis de decks, y se complementan con referencias de precios de Scryfall y TCGCSV.

La base de datos se crea automáticamente en `data/tcg.sqlite3` al iniciar la aplicación si el archivo todavía no existe. Cada instalación conserva su propia colección, decks, carpetas, valoraciones e historial comercial en ese archivo local. El repositorio incluye el esquema, el código de importación y las pruebas con datos sintéticos.

La versión estable **0.8.0** admite la importación desde Sorted para Magic y Gundam, y amplía las opciones para Magic con ManaBox. Incluye un adaptador experimental de Dragon Shield probado con datos sintéticos. La estructura de importación permite incorporar otros formatos de Gundam cuando se disponga de sus exportaciones.

## Requisitos

- Python 3.9 o posterior.
- No requiere dependencias externas ni credenciales.

## Uso en Windows

### Instalar e iniciar

1. Descarga la distribución ZIP limpia desde [Releases de TCG Manager](https://github.com/keonyx/TCG-Manager/releases) y descomprímela en una carpeta propia. También puedes clonar este repositorio si tienes acceso.
2. Instala Python 3.9 o posterior si aún no está disponible.
3. Abre PowerShell desde la carpeta descomprimida o clonada y ejecuta:

```powershell
py -3 gui.py
```

La interfaz se abre en el navegador en `http://127.0.0.1:8765`. Permite consultar el inventario en tabla y galería, filtrar por juego, edición y disponibilidad, explorar los decks físicos y sus secciones, revisar el detalle de cada carta y consultar el historial de importaciones y sincronizaciones. Los botones de importación, sincronización y exportación utilizan la misma base SQLite y las reglas de las versiones anteriores.

La interfaz conecta exclusivamente a la dirección local `127.0.0.1`. El servidor se detiene con Ctrl+C en su consola.

Para actualizar una instalación existente, guarda una copia de seguridad de `data/tcg.sqlite3`, conserva ese archivo con tu colección y utiliza el código de la nueva versión. La versión 0.8.0 migra automáticamente al esquema SQLite 8 al iniciar. Si instalas desde el ZIP en una carpeta nueva, su base inicial estará vacía hasta que importes tu colección o restaures tu propio archivo SQLite.

### Primera importación desde Sorted

1. Abre [Sorted: TCG Collection Manager](https://play.google.com/store/apps/details?id=com.ccc.tcgsorted) en tu teléfono ([iOS](https://apps.apple.com/app/sorted-tcg-collection-manager/id6756323940)). Utiliza su función de exportación y elige **CSV** para exportar toda tu colección de Magic y Gundam, incluyendo las carpetas, decks, cantidades, condiciones y variantes.
2. Guarda o transfiere el archivo CSV a tu equipo. Conserva las columnas originales y la codificación UTF-8. La exportación puede incluir Magic, Gundam o ambos juegos; las filas de otros juegos de Sorted aún no son compatibles.
3. Inicia TCG Manager y pulsa **Importar CSV** en la barra superior.
4. Selecciona el archivo exportado de Sorted. En **Moneda de los precios**, elige USD, CLP, EUR o **No confirmada** si desconoces la moneda de la exportación.
5. Marca **Confirmo que es una exportación de toda la colección** y pulsa **Importar instantánea**.
6. Revisa las cantidades en **Colección** y las listas en **Carpetas** y **Mis decks**. Pulsa **Sincronizar** para recuperar los datos de Magic desde Scryfall y de Gundam desde Deckodex. Cuando termine la consulta en línea, revisa las coincidencias pendientes en **Actividad**.

El importador conserva las columnas de identidad de Sorted, como `Collection`, `List Type`, `List Name`, `Card Name`, `Set Code`, `Card Number`, `Printing`, `Language`, `Condition`, `Quantity`, `Format` y `Board`, junto con las columnas de precios y listas padre. Usa la exportación original en lugar de crear manualmente un CSV genérico. Los precios pueden quedar sin confirmar y se pueden actualizar posteriormente en TCG Manager.

Para actualizar tu inventario, vuelve a exportar toda la colección desde Sorted y repite la importación. TCG Manager conserva el historial y comprueba que la instantánea sea completa antes de aplicar los cambios.

### Importar desde ManaBox o Dragon Shield (0.8.0)

| Aplicación de origen | Juego | Alcance de la importación | Estado de validación |
| --- | --- | --- | --- |
| Sorted | Magic y Gundam | Instantánea completa o actualización de un juego seleccionado | Verificado con exportaciones reales |
| ManaBox | Magic | Colección física completa o carpeta individual; conserva Gundam | Carpeta individual y modalidad acumulativa verificadas con un CSV real; colección completa probada con datos sintéticos |
| Dragon Shield MTG Card Manager | Magic | Colección física de Magic; conserva Gundam | Experimental; pendiente una exportación real |

1. Exporta el CSV de toda tu colección de Magic desde el menú de exportación correspondiente de [ManaBox](https://www.manabox.app/guides/collection/import-export/) o Dragon Shield.
2. En **Importar CSV**, selecciona la aplicación de origen y su archivo CSV. Las exportaciones de Dragon Shield con el marcador `sep=,` también son compatibles. Indica la moneda del precio de mercado cuando corresponda.
3. En ManaBox, elige cómo incorporar las cartas. Confirma el alcance y la modalidad seleccionados. Los datos de Gundam conservan sus cantidades, precios importados y fecha de origen.
4. Revisa **Actividad** y **Sincronizar** para comprobar las advertencias de importación y completar las fichas del catálogo.

En ManaBox, los binders representan las cartas que posees. Las listas de seguimiento y los proxies explícitos quedan fuera del inventario físico. Los decks registrados sin formato ni secciones se conservan como carpetas con su nombre, para que puedas organizarlos desde TCG Manager. Los costes de compra se mantienen en el historial original del CSV y las valoraciones de mercado se obtienen después de sincronizar los catálogos y actualizar precios. [Documentación de binders y listas](https://www.manabox.app/guides/collection/faq/).

Para un CSV exportado desde un solo binder de ManaBox (sin las columnas `Binder Name` y `Binder Type`), selecciona **ManaBox > Carpeta individual**, indica el nombre de la carpeta y selecciona cómo incorporar las cartas. Al elegir **Reemplazar el alcance seleccionado** se actualiza únicamente esa carpeta con todas sus cartas físicas, se conservan las demás de Magic y Gundam con sus fuentes y precios, y las operaciones comerciales quedan pendientes. También puedes importar otras carpetas por separado. Esta modalidad se ha validado con una exportación real de 330 cartas.

Al importar desde ManaBox puedes conservar toda tu colección actual de Magic y Gundam con **Añadir únicamente copias faltantes** o **Añadir todas como copias físicas adicionales**. La primera modalidad compara las cantidades por impresión en todo el inventario; utiliza la segunda cuando el CSV representa cartas físicas adicionales, incluso si coinciden con impresiones existentes. Las carpetas, precios y operaciones anteriores se conservan. Si el nombre de una carpeta coincide, se crea una carpeta diferenciada para las nuevas copias. Reimportar el mismo archivo y alcance acumulativo conserva las cantidades.

En Dragon Shield se conservan las carpetas, impresión, cantidad, condición, idioma y referencias de las columnas `MARKET` o `TREND`. Las cantidades marcadas para intercambio permanecen en las filas originales; su disponibilidad se puede organizar posteriormente. Las operaciones comerciales que incluyan Gundam quedan pendientes de conciliación al importar solamente Magic.

Si migras desde una aplicación anterior, las listas que hayan desaparecido requieren activar explícitamente la opción **Permitir retirar listas del inventario importado que ya no figuren en el CSV**. La aplicación conserva las importaciones históricas y evita duplicar la misma instantánea.

Si gestionas Magic desde ManaBox o Dragon Shield y Gundam desde Sorted, selecciona **Sorted > Solo Gundam** al actualizar Gundam. También puedes actualizar únicamente Magic desde Sorted. La opción de ambos juegos sigue utilizando una instantánea completa de la colección.

### Organizar carpetas y decks

- En **Carpetas**, crea una carpeta por juego, edita su nombre y utiliza **Añadir cartas** para clasificar copias libres.
- En **Mis decks**, crea un deck de Magic o Gundam, elige su formato y añade cartas disponibles. Puedes editar los nombres y formatos de los mazos locales. También puedes modificar la composición de los decks importados de Sorted mediante movimientos.
- Las vistas de colección, carpetas y decks agrupan las copias por impresión exacta: juego, edición, número de coleccionista completo (incluidos sufijos de arte alternativo), acabado e idioma. Cada grupo muestra su precio unitario o rango cuando difiere entre copias. **Ver copias** abre el desglose por condición, ubicación, sección, cantidad y precio. **Mover** cambia la ubicación de una cantidad concreta del registro elegido. La selección comercial identifica la impresión y muestra su precio de referencia vigente, respetando la moneda registrada.

### Actualizar precios

- Pulsa el precio de una impresión en la tabla, o **Actualizar precio** desde su ficha. Puedes registrar un precio manual en CLP, USD o EUR, consultar el valor de mercado en USD o restaurar el precio importado.
- El botón superior **Actualizar precios** consulta en segundo plano Magic, Gundam o ambos. Por defecto respeta las valoraciones manuales; puedes incluirlas explícitamente. El resultado y las incidencias de la última ejecución se muestran en Actividad.
- Los precios en línea de Magic provienen de [Scryfall](https://scryfall.com/docs/api), con selección del acabado y verificación de la impresión. Los de Gundam utilizan el precio de mercado de TCGplayer publicado por [TCGCSV](https://tcgcsv.com/docs), verificando el producto, número, rareza, nombre y acabado con la impresión identificada en Deckodex. Las coincidencias ambiguas o sin precio conservan su valoración anterior. TCGCSV publica una actualización diaria; la fecha de consulta figura en el historial.
- Cada observación conserva fuente, fecha y moneda en SQLite (esquema 8), y la importación original permanece en el historial. Las incidencias de mercado se conservan por impresión y se pueden revisar desde Actividad o el editor de precios, incluso después de reiniciar. Las valoraciones se aplican a todas las copias de la misma impresión como referencia unitaria; las condiciones físicas se siguen mostrando. Los precios de venta e intercambio se introducen en la moneda de la operación y se consultan como valores independientes. No se convierten divisas automáticamente.
- La interfaz comprueba el stock disponible, el juego y las secciones al mover cartas. El informe de construcción del deck se recalcula después de cada movimiento o sincronización.

### Validación de decks

- Magic Commander comprueba las 100 cartas, comandantes y parejas conocidas, identidad de color, cartas legales y límites por identidad de carta. Standard, Modern, Pioneer y Pauper comprueban el mínimo de 60 cartas, el sideboard de hasta 15 y límites de copias, incluidas excepciones explícitas del texto de carta.
- Gundam Standard y Best of Three comprueban 50 cartas principales, 10 recursos registrados, tipos, dos colores como máximo, cuatro copias por número base y la lista de restricciones del 25 de septiembre de 2026. BO3 permite un sideboard opcional de 10 cartas y aplica los límites al conjunto. Los starter decks oficiales con excepciones requieren revisión manual.
- Los formatos casuales o fichas sin verificar aparecen como revisión necesaria. La legalidad Magic se obtiene de los metadatos de Scryfall sincronizados; la fecha más antigua del catálogo utilizado aparece en el informe. Las habilidades especiales de pareja no reconocidas, nombres intercambiables y condiciones excepcionales de construcción requieren revisión específica. Los resultados son comprobaciones de construcción y deben revisarse ante cambios de reglas o de listas de prohibiciones.

Fuentes: [Reglas Magic](https://magic.wizards.com/en/rules), [lista de cartas prohibidas y restringidas](https://magic.wizards.com/en/banned-restricted-list), [reglas Gundam](https://www.gundam-gcg.com/en/rules/), [restricciones Gundam](https://www.gundam-gcg.com/en/news/01_279.html) y [reglas BO3](https://www.gundam-gcg.com/en/news/best-of-three.html).

Sorted aporta las cantidades físicas y las ubicaciones originales de cada instantánea. TCG Manager almacena los movimientos locales en SQLite y los aplica sobre la última importación. Si una importación modifica el stock de origen, las copias faltantes aparecen en **Actividad > Asignaciones pendientes**, donde puedes liberar la cantidad faltante explícitamente. Los movimientos locales se exportan desde la interfaz. Las consultas CLI mantienen el historial de Sorted como fuente de origen. La organización local se guarda en TCG Manager y no se sincroniza con Sorted.

### Ventas e intercambios

- Desde **Colección** o **Carpetas**, pulsa **Comerciar** sobre una impresión disponible, o abre **Ventas e intercambios** y crea una operación. Puedes combinar diferentes impresiones y juegos en una misma operación. Para entregar una carta asignada a un deck, muévela primero a una carpeta.
- Añade las copias entregadas y sus precios unitarios en CLP, USD o EUR. Para un intercambio, indica también las copias recibidas, su impresión exacta (existente o nueva), condición, carpeta de recepción, valor opcional y diferencia en dinero si corresponde. Las copias nuevas pueden enriquecerse con la siguiente sincronización del catálogo.
- Registra un contacto y una nota opcionales. La operación se guarda de forma transaccional, actualiza las existencias y queda en el historial con su fecha, detalle, dinero neto y estado de conciliación. Los importes se conservan en su moneda original.
- Se pueden anular operaciones pendientes si sus copias siguen disponibles para revertir el ajuste. Si una carta recibida está asignada a otra lista, devuélvela a su origen antes de anular cuando sea necesario.
- Al importar otro CSV completo, marca cuáles operaciones comerciales ya están reflejadas en Sorted. Las demás conservan su ajuste local. La conciliación se aplica con la nueva instantánea y se rechazan las combinaciones que dejarían cantidades negativas. En la CLI se pueden usar `--reconcile-operation ID` (repetible) o `--keep-commerce`.

### Deck Builder inteligente

En **Deck Builder** selecciona Magic o Gundam, el formato y uno de estos modos.

- **Solo mi colección.** El motor local propone cartas verificadas y libres mediante reglas y puntuaciones reproducibles para colores, curva de maná o nivel, estrategia y temática. En Commander puedes indicar un comandante disponible o elegir automáticamente. Para Gundam se favorecen los vínculos entre unidades y pilotos e incluye el requisito de diez recursos. Cuando falta stock, se muestra la estructura parcial y las necesidades de recursos.
- **Deck publicado.** Pega una lista de texto de Moxfield, MTGGoldfish, Limitless u otra fuente. Una URL pública de MTGGoldfish también permite obtener su exportación directa, cuando el sitio está accesible. En Moxfield el flujo utiliza su opción Export / Copy as text. Las listas de Gundam se comparan por número base; si un nombre es ambiguo, indica el número exacto. En Magic se agrupan las impresiones por identidad de carta. Si un mazo Commander exportado carece de sección de comandante, indica su nombre y el motor lo ubicará en la zona correspondiente.
- La comparación distingue copias ya asignadas al deck objetivo, copias libres, copias ocupadas en otros decks y faltantes físicos. Las fichas de cartas ausentes se consultan en los catálogos locales sincronizados cuando están disponibles. Cada fila incluye un enlace de consulta. Copia la decklist o la lista de faltantes desde sus respectivos botones.
- Guarda un plan con un nombre propio y vuelve a abrirlo para recalcular las existencias. **Construir con copias libres** crea un deck físico y asigna las copias disponibles, conservando las necesidades pendientes en el plan. Abrirlo después de conseguir cartas y asignar copias adicionales respeta las asignaciones existentes. Los objetivos se validan con el motor de reglas del formato y la disponibilidad se informa por separado.

### Mejorar un deck existente

- Desde **Mis decks > Mejorar deck** o el tercer modo de **Deck Builder**, selecciona un deck y el origen de mejoras. **Solo cartas libres de mi colección** busca en tu inventario verificado. **Colección y búsqueda en Internet** incorpora candidatos de Scryfall y Deckodex, con caché de los catálogos cuando procede y exclusión de cartas reveladas todavía sin publicar.
- El diagnóstico compara las reglas actuales y la proyección con todas las propuestas. Prioriza cartas prohibidas, duplicadas o fuera de color, exceso o falta de cartas y recursos. Después propone sustituciones por curva, tierras, aceleración, robo, interacción o composición y vínculos de Gundam. Conserva comandantes y protege sinergias recíprocas reconocidas de ganar y perder vida. La estrategia automática se infiere de la composición; sus objetivos son orientativos y pueden ajustarse con temática y estrategia explícitas.
- Las propuestas identifican qué carta retirar, qué incorporar, el motivo, su enlace y si es posible aplicar el cambio con las copias libres. Las correcciones disponibles de reglas y estructura aparecen seleccionadas inicialmente; puedes ajustar la selección, indicar la carpeta de retorno y aplicar los cambios. Antes de mover las cartas, el sistema verifica nuevamente el deck y el stock y revierte la operación si aparece una infracción nueva. Las propuestas con copias pendientes de conseguir o liberar quedan disponibles para consultar y copiar.

### Simulador de partidas (experimental)

Abre **Simulador** o utiliza **Mis decks > Simular deck**. Selecciona un deck físico y uno de los tres modos de evaluación.

- **Entrenamiento** baraja el deck y simula su desarrollo contra un rival de práctica que no toma turnos. Mide manos iniciales, jugadas, recursos, permanentes, efectos activados y finalización de la partida.
- **Duelo simulado** enfrenta dos decks del mismo juego y formato. Las decisiones automáticas de desarrollo y combate generan resultados dentro del modelo simplificado, con victorias del primer o segundo deck y partidas sin vencedor al límite de turnos.
- **Comparar mejoras** ejecuta el entrenamiento de la composición actual y de la proyección del Deck Builder con cartas libres locales. Se usan la misma semilla y configuración de partidas para comparar ambos resultados.

Configura de 1 a 2.000 partidas mediante la API (50 a 2.000 en la interfaz), entre 3 y 12 turnos, posición inicial y mulligan automático opcional. Repite la prueba con la misma semilla para reproducir los resultados. Puedes consultar la evolución por turno, una partida de ejemplo con la mano inicial y las jugadas, y exportar el informe JSON.

El modelo Magic empieza con siete cartas, contempla costes genéricos, de colores e híbridos de dos colores, tierras, producción de maná sencilla, permanentes y combate de criaturas con un bloqueo por atacante. Commander se evalúa en un escenario de dos jugadores. Gundam empieza con cinco cartas, seis escudos, la base EX y el recurso EX del segundo jugador; calcula nivel, coste, unidades, pilotos, vínculos y combate básico. Si faltan recursos verificados, la opción de recursos virtuales permite explorar el deck sin registrar copias físicas. Las reglas de preparación y los recursos se basan en las guías oficiales de [Magic](https://magic.wizards.com/en/how-to-play) y [Gundam](https://www.gundam-gcg.com/en/welcome/playguide.php).

La versión 0.7.0 incorpora reglas explícitas para efectos de robo, descartes, daño, ganancia y pérdida de vida, eliminación, fichas, aceleración, disparos de entrada, muerte y lanzamiento. En Magic se resuelve la interacción recíproca de ganancia y pérdida de vida, incluidas Exquisite Blood y Sanguine Bond, las palabras clave de combate reconocidas y Station para naves que se convierten en criaturas. Los contadores de carga habilitan las habilidades de sus niveles. En Gundam se modelan comandos Main y Action, Burst, Deploy, When Paired, Attack, vínculos, recuperación de unidades, reactivación de recursos y palabras clave como Repair, Breach, First Strike y Suppression.

El motor de Magic utiliza una pila LIFO para hechizos, habilidades disparadas y activadas compatibles. Anuncia los objetivos antes de pagar costes, comprueba su validez al resolver y permite respuestas automáticas en orden de prioridad. Incluye contrarrestos de hechizos y habilidades, costes de activación, recuperación del cementerio, Landfall, Earthbend, Auras sencillas, reducciones de coste y algunos efectos estáticos. El motor de Gundam incorpora comandos jugables como pilotos, efectos condicionales por AP, activaciones de bases y el cambio de unidades Impulse Gundam desde el trash, con disparos de despliegue en cadena.

El informe incluye activaciones, cartas robadas por efectos, métricas de pila, cobertura del texto de cada carta y frecuencia de ensamblaje y activación de las interacciones reconocidas. Las pruebas controladas de estas interacciones se muestran por separado de las partidas barajadas. Las instrucciones no reconocidas quedan indicadas. Los hechizos con instrucciones desconocidas se conservan en la mano. El motor es experimental y quedan por modelar más condiciones, modalidades, costes, habilidades, Auras complejas, doble cara, daño de comandante y partidas multijugador, entre otras reglas. Las decisiones automáticas siguen una política reproducible de juego, y el simulador consulta una instantánea de la base y conserva las cantidades y composición física.

### Línea de comandos

```powershell
py -3 tcg.py summary
py -3 tcg.py list --game gun --status available
py -3 tcg.py list --game mtg --status deck
py -3 tcg.py history
py -3 tcg.py review
py -3 tcg.py catalog-status
```

También puedes importar una exportación completa de Sorted mediante la línea de comandos:

```powershell
py -3 tcg.py import "C:\ruta\Sorted_collection.csv" --full
py -3 tcg.py import "C:\ruta\Sorted_collection.csv" --full --game-scope gun
py -3 tcg.py import "C:\ruta\ManaBox.csv" --full --source manabox
py -3 tcg.py import "C:\ruta\Binder.csv" --full --source manabox --binder-name "Mi colección"
py -3 tcg.py import "C:\ruta\ManaBox.csv" --full --source manabox --merge-mode missing
py -3 tcg.py import "C:\ruta\Binder.csv" --full --source manabox --binder-name "Mi colección" --merge-mode all
py -3 tcg.py import "C:\ruta\DragonShield.csv" --full --source dragon_shield --currency USD
py -3 tcg.py summary
py -3 tcg.py catalog-sync
```

Las importaciones por instantánea reemplazan el alcance seleccionado y conservan el historial. Con `--merge-mode missing` o `--merge-mode all`, ManaBox amplía la colección conservando las existencias anteriores. Un CSV por instantánea se rechaza si desaparecen listas existentes; `--allow-missing-lists` solo debe usarse cuando esas listas se eliminaron o renombraron intencionalmente.

## Pruebas

```powershell
py -3 -m unittest discover -s tests -v
```

Las pruebas usan datos sintéticos y bases temporales, por lo que pueden ejecutarse desde una copia limpia del repositorio sin acceder a la colección.

## Generar un paquete para compartir

Desde la carpeta del proyecto, ejecuta:

```powershell
py -3 build_distribution.py
```

El comando genera un ZIP con el código, el README, las pruebas y una base SQLite inicial vacía creada desde el esquema. El nombre incluye la versión del proyecto. El paquete se puede distribuir y descomprimir en una carpeta nueva en otro equipo. El inventario, los CSV importados y las copias de seguridad de la instalación de origen se mantienen en sus archivos locales.

## Catálogos externos (0.2.0)

La versión 0.2.0 integra Scryfall para Magic y Deckodex para Gundam, con caché local y trazabilidad de coincidencias y pendientes.

```powershell
py -3 tcg.py catalog-sync
py -3 tcg.py catalog-status
py -3 tcg.py export "data/inventario_enriquecido.csv" --enriched
```

Scryfall verifica set, número de coleccionista, idioma, nombre y acabado. Deckodex descarga el catálogo completo de Gundam una vez y valida el set, el nombre y el identificador `cardId`, incluidas variantes `_p1`. Las variantes físicas se conservan según la exportación de origen y las valoraciones pueden actualizarse con precios de mercado verificados.

La caché evita llamadas repetidas durante 24 horas para Scryfall y una hora para Deckodex. `--refresh` fuerza una consulta nueva. Si hay errores o coincidencias pendientes, `catalog-sync` devuelve código de salida 1 y registra las causas en `catalog_sync_issues`.

Para inventarios con al menos 100 impresiones Magic se utiliza el catálogo masivo JSONL comprimido publicado por Scryfall. TCG Manager procesa únicamente las claves de la colección y conserva la descarga vigente en caché. Deckodex distingue el producto de reimpresión mediante su nombre de set, además del identificador exacto de la impresión y el nombre de carta. Los alias de edición confirmados se registran en los metadatos sin modificar el CSV de Sorted.

La vista `enriched_inventory` y la exportación enriquecida incluyen metadatos, enlaces a sus fuentes, fecha de consulta y estado de sincronización (`matched`, `pending` o `unsynced`). Un resultado anterior permanece disponible si falla su actualización, marcado como pendiente. Los datos de catálogo provienen de [Scryfall](https://scryfall.com/docs/api) y [Deckodex](https://deckodex.com/developers), este último un catálogo comunitario no oficial.

La apertura de una base local de la 0.1.0 aplica el esquema de la 0.2.0. Conserva una copia de seguridad de tu SQLite antes de actualizar. Las carpetas `data/` y `dist/` se excluyen de Git.

## Historial de versiones

| Versión | Funcionalidades y mejoras principales |
| --- | --- |
| **0.1.0** | Primera base de inventario SQLite, importación transaccional de exportaciones completas de Sorted, conservación del historial y protección ante CSV inválidos, duplicados y desaparición de listas. Prueba piloto de importación de 133 cartas de Magic y Gundam. Ocho pruebas de regresión. |
| **0.2.0** | Sincronización con Scryfall para Magic y Deckodex para Gundam, identificación de impresiones y artes alternativas, caché, metadatos, exportación enriquecida y registro de errores. Se verificaron 85 de 85 impresiones y 15 pruebas automatizadas. |
| **0.3.0** | Interfaz web local, vistas de colección y galería, búsqueda y filtros, importación y sincronización desde el navegador, edición de carpetas y decks, agrupación de copias y validación de formatos de ambos juegos. Se verificó la importación completa de 6.033 cartas. |
| **0.4.0** | Gestión de ventas e intercambios de múltiples cartas, valoración por moneda, registro de cartas recibidas, ajustes de stock, historial, anulación de operaciones y conciliación con futuras importaciones de Sorted. |
| **0.5.0** | Deck Builder inteligente a partir de la colección local o de listas publicadas, consulta de cartas faltantes, planes persistentes, análisis y optimización de decks existentes, propuestas con cartas locales o de catálogo externo y aplicación de mejoras con control del stock. 64 pruebas automatizadas superadas. |
| **0.6.0** | Agrupación por impresión exacta, precios editables y actualizables desde Scryfall y TCGCSV, historial de valoraciones y revisión de incidencias. Primera versión del simulador de entrenamiento, duelos y comparación de mejoras. 77 pruebas y 5.000 partidas verificadas. |
| **0.7.0** | Ampliación del simulador con pila de Magic, prioridades, contrarrestos, costes, objetivos, efectos activados y combos. Gundam incorpora efectos de Deploy, Burst, vínculos, comandos como pilotos y recuperación de unidades. Informes de cobertura y secuencias controladas, con 94 pruebas y 7.000 partidas verificadas. |
| **0.8.0** | Importaciones por juego y nuevas modalidades de ManaBox, incluida la incorporación de copias físicas adicionales y faltantes sin perder las existencias anteriores. Trazabilidad de fuentes, precios y carpetas, protección ante reimportaciones y adaptación experimental de Dragon Shield. Verificación de 330 impresiones de ManaBox y 109 pruebas automatizadas. |

Consulta el [CHANGELOG](CHANGELOG.md) para conocer el detalle de cada lanzamiento. Las etiquetas Git `v0.1.0` a `v0.8.0` permiten consultar el código de cada versión.

