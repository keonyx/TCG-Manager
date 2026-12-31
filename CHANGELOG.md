# Changelog

## 0.8.0 — 2026-12-31

- Primera ampliación de importación de colecciones mediante adaptadores CSV para ManaBox y Dragon Shield (Magic), conservando el importador de Sorted para Magic y Gundam. Las filas originales se archivan para conservar los datos del proveedor, incluidos los costes de compra y las marcas de intercambio.
- Importaciones por juego con protección de las existencias de Gundam, origen de precios, fecha de las valoraciones y operaciones comerciales pendientes. Esquema SQLite 8 con trazabilidad de la fuente y el origen de cada instantánea por juego.
- Compatibilidad con exportaciones de carpetas individuales de ManaBox. Importación acumulativa de copias faltantes o adicionales, conservación del inventario previo y trazabilidad de valoración por carpeta. Los conflictos de nombres generan una carpeta diferenciada y la reimportación del mismo CSV evita volver a añadir copias.
- Validación de una exportación real de ManaBox de 330 copias e impresiones, verificadas con sus identificadores de Scryfall. La prueba acumulativa mantuvo las 6.033 cartas anteriores, sus valoraciones y 10 decks. La exportación completa de ManaBox y Dragon Shield se probaron con datos sintéticos; queda pendiente la comprobación con exportaciones reales de colección completa y de Dragon Shield.
- Distribución pública con inventario SQLite vacío, documentación de instalación, actualización e importación, y 109 pruebas automatizadas superadas.

## 0.7.0 — 2026-12-27

- Distribución para compartir con una base SQLite recién creada, sin datos de colección, historial ni precios importados. Documentación de instalación e importación completa desde Sorted para Magic y Gundam.
- Segunda ampliación del simulador: pila de Magic con respuestas, contrarrestos de hechizos y habilidades, costes y objetivos fijados al activar o lanzar, Auras sencillas, Landfall, Earthbend, recuperación y efectos estáticos específicos. Gundam incluye activaciones de Impulse, Sword Impulse desde trash, bases y uso alternativo de comandos como pilotos. Informes con contadores de pila, secuencias controladas y activaciones por interacción.
- Primera ampliación del simulador con habilidades y hechizos reconocidos, disparos de eventos, robo, zonas de descarte, aceleración, daño y combate con palabras clave. Magic incluye el combo recíproco de ganancia y pérdida de vida; Gundam incorpora Main, Action, Burst, Deploy, vínculos y recuperación de unidades. El informe registra activaciones, cobertura y comprobación controlada de combos.
- Validación de lanzamiento: 94 pruebas automatizadas superadas y 7.000 simulaciones reproducibles sobre los diez decks, con los mismos resultados que el modelo de desarrollo. Integridad SQLite esquema 7 comprobada. Se conservaron las 6.033 cartas, las 2.338 impresiones, los 10 decks, las 6 carpetas y las valoraciones de mercado. El usuario revisará físicamente las infracciones de construcción y las 26 impresiones pendientes de precio. El simulador conserva su carácter experimental.

## 0.6.0 — 2026-12-26

- Valoración actualizable por impresión exacta, edición manual en CLP/USD/EUR, restauración del precio de Sorted, actualización masiva USD desde Scryfall y TCGCSV, historial de observaciones y estados de consulta con conservación de precios anteriores cuando no hay coincidencia segura. Migración SQLite a esquema 7.
- Equivalencias de mercado verificadas para Link Rare, nombres de Turn A Gundam, tokens y reimpresiones promocionales PC02A. Incidencias de mercado persistentes y revisión física de acabados incompatibles con los productos SC01 y PC02A.
- Inventario, carpetas y decks agrupados por impresión exacta, incluidos códigos de arte alternativo, acabados e idiomas. Precios unitarios por impresión o rangos de valores, códigos visibles en la galería y precios de referencia en ventas e intercambios.
- Primera versión experimental del simulador de partidas de Magic y Gundam. Entrenamiento individual, duelos simplificados, comparación con el Deck Builder, semilla reproducible, análisis por turno, detalle de una partida y exportación JSON.
- Preparación y desarrollo diferenciados por juego, revisión de construcción y recursos virtuales explícitos para decks de Gundam incompletos. Las simulaciones utilizan una instantánea de la colección y no modifican el stock.
- Actualización real de precios de 2.312 impresiones (1.847 de Magic y 465 de Gundam), sin errores de consulta. Se conservan los precios originales de las 26 impresiones pendientes de comprobación física y el historial de valoración de toda la colección.
- Validación de lanzamiento: 77 pruebas automatizadas superadas, migración comprobada de la versión 0.5.0 al esquema 7, y 5.000 simulaciones reproducidas sobre la colección actualizada. Se conservaron las 6.033 cartas, 10 decks y 6 carpetas.

## 0.5.0 — 2026-12-26

- Motor de recomendación local para Magic y Gundam, guiado por formato, cartas libres, colores, estrategia, curva, temática y restricciones de construcción.
- Análisis de listas de decks publicados por texto, descarga de exportaciones públicas de MTGGoldfish, comparación por identidad y consulta de fichas faltantes en los catálogos existentes.
- Planes de deck persistentes con validación, faltantes físicos, copias ocupadas, salida de listas y asignación transaccional de cartas a decks locales.
- Diagnóstico de decks existentes, propuestas incrementales por reglas, composición, curva y sinergias, búsqueda de candidatos locales y en Scryfall/Deckodex, proyección antes/después y aplicación selectiva de mejoras con copias libres.
- Validación de lanzamiento sobre una copia de la colección de 6.033 cartas. Los ocho decks de Magic cumplen las reglas de construcción tras la simulación de mejoras locales; los dos de Gundam quedan con 50 cartas principales y dos colores, a falta de registrar diez recursos por deck. Se verificaron propuestas en línea con recursos para ambos decks de Gundam.
- Migración de la versión 0.4.0 al esquema SQLite 5 verificada y 64 pruebas automatizadas superadas, incluida la construcción y optimización de un deck por HTTP.

## 0.4.0 — 2026-12-25

- Registro de ventas e intercambios con múltiples impresiones de Magic y Gundam, cantidades, contacto, notas, precios y diferencia monetaria.
- Ajustes de inventario transaccionales, registro de cartas recibidas (incluidas impresiones nuevas) y anulación de operaciones pendientes con control de stock.
- Historial comercial y conciliación explícita de operaciones con nuevas instantáneas de Sorted.
- Migración verificada desde 0.3.0 a SQLite esquema 4. Conservación de 6.033 cartas, 10 decks, 6 carpetas y 2.335 impresiones verificadas, con 3 pendientes de revisión física.

## 0.3.0 — 2026-12-25

- Primera interfaz gráfica local con inventario en tabla y galería, filtros, detalle de carta, decks físicos y composición, e historial.
- Operaciones desde la interfaz para importar CSV completos, sincronizar catálogos y exportar el inventario enriquecido.
- Servidor HTTP limitado a localhost y sin dependencias externas.
- Creación y edición de carpetas y decks locales por juego, asignación y devolución de copias, y edición de la composición de decks importados.
- Organización persistente sobre las instantáneas de Sorted, reconciliación de cantidades y avisos de asignaciones faltantes.
- Paginación de inventario y filtro por carpeta o deck.
- Sincronización masiva de Scryfall para colecciones grandes, validación de productos reimpresos en Deckodex y acabados especiales.
- Cobertura y coincidencias pendientes de catálogos visibles desde Actividad.
- Agrupación por juego y nombre de carta en inventario, galería, decks y carpetas. Detalle de cada impresión, ubicación y cantidad, con movimiento de copias individuales.
- Validación de construcción de Commander, Standard, Modern, Pioneer y Pauper de Magic y Standard/BO3 de Gundam, con informe de errores y fichas pendientes por deck.
- Equivalencias verificadas para seis impresiones de Mystery Booster y una de Angels; incidencias de idioma y producto pendientes de revisión física.
- Validación de lanzamiento con 6.033 cartas físicas, 2.338 impresiones, 10 decks y 6 carpetas. Catálogo con 2.335 impresiones verificadas y 3 pendientes de revisión física.

## 0.2.0

- Añadida sincronización de Scryfall por código de set y número de coleccionista.
- Añadida sincronización del catálogo Gundam de Deckodex por set y `cardId`, incluidas variantes como `_p1`.
- Añadida caché JSON local, cabeceras HTTP explícitas y limitación prudente de solicitudes.
- Añadidas tablas de metadatos, identificadores externos, ejecuciones y pendientes de sincronización.
- Añadidos comandos `catalog-sync` y `catalog-status` y exportación `--enriched`.
- Validación de identidad, acabados Magic y coincidencias ambiguas. Caché por idioma, caducidad y detención ante fallos del proveedor.
- Corregida la duplicación de impresiones por cambio de mayúsculas en el número de coleccionista.
- Suite autónoma de 15 pruebas con datos sintéticos.
- Migración verificada desde v0.1.0 y sincronización real de 85/85 impresiones, sin errores ni pendientes.

Los catálogos externos enriquecen la base y Sorted sigue siendo la fuente del inventario físico.

## 0.1.0

- Importador transaccional de exportaciones completas de Sorted.
- Inventario SQLite con historial, ubicaciones, decks, variantes y precios desconocidos explícitos.
- Protección frente a reimportaciones, archivos inválidos y desaparición accidental de listas.
- Base inicial: 120 filas, 85 registros consolidados y 133 cartas.
- Ocho pruebas de regresión.
