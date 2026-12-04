# Pipeline ETL: Monitor Financiero Diario

![ETL Pipeline](https://github.com/MatiasCarcamo01/pipeline-financiero/actions/workflows/etl_pipeline.yml/badge.svg)

Pipeline de datos de extremo a extremo que descarga cada día los precios de acciones, índices, criptomonedas y divisas, valida su calidad, calcula métricas y los carga en un modelo estrella en PostgreSQL. Corre automáticamente en GitHub Actions y es **idempotente**: puede ejecutarse varias veces al día sin generar duplicados. Todo el stack es gratuito.

## Arquitectura

```mermaid
flowchart LR
    A[Yahoo Finance<br/>yfinance] --> B[extract.py<br/>OHLCV diario]
    B --> C[transform.py<br/>validación + métricas]
    C --> D[load.py<br/>UPSERT idempotente]
    D --> E[(PostgreSQL<br/>Neon)]
    F[GitHub Actions<br/>cron L-V] -->|ejecuta| G[main.py<br/>orquestador]
    G --> B
```

## Stack

| Capa | Tecnología |
|---|---|
| Lenguaje | Python 3.15+ (type hints, logging, manejo de excepciones) |
| Extracción | `yfinance` |
| Transformación | `pandas` |
| Almacenamiento | PostgreSQL en Neon (plan gratuito) |
| Carga | `SQLAlchemy` + `psycopg2` |
| Orquestación | GitHub Actions (cron + ejecución manual) |

## Activos monitoreados

| Categoría | Activos |
|---|---|
| Índices | S&P 500, NASDAQ Composite |
| Acciones | Apple, Microsoft, NVIDIA |
| Cripto | Bitcoin, Ethereum |
| Divisas | USD/CLP, EUR/USD |

El catálogo vive en un único lugar (`src/extract.py`) y alimenta la tabla de dimensión.

## Modelo de datos

Modelo estrella con una dimensión y una tabla de hechos (`sql/schema.sql`):

- **`dim_activos`**: `ticker` (PK), `nombre`, `categoria`, `moneda`
- **`fact_precios_diarios`**: PK `(fecha, ticker)`, OHLCV, `retorno_diario_pct`, `media_movil_7d`, `media_movil_30d`, `volatilidad_30d`, `cargado_en` (auditoría)

Las restricciones también viven en la base (`CHECK` de precios positivos, `NOT NULL`, clave foránea, `maximo >= minimo`) como segunda línea de defensa.

## Estructura del repositorio

```
.
├── src/
│   ├── extract.py      # descarga OHLCV con reintentos
│   ├── transform.py    # validación de calidad y métricas
│   ├── load.py         # UPSERT idempotente en PostgreSQL
│   └── main.py         # orquestador (código de salida != 0 si falla)
├── sql/schema.sql      # DDL: tablas, restricciones e índices
├── .github/workflows/etl_pipeline.yml
├── .env.example
├── requirements.txt
└── README.md
```

## Decisiones de diseño

- **Idempotencia con `INSERT ... ON CONFLICT (fecha, ticker) DO UPDATE`.** Ejecutar el pipeline dos veces produce exactamente el mismo estado. Esto permite reintentos seguros y sobrescribir la vela parcial del día con el valor final.
- **`COALESCE` en las métricas del UPSERT.** Cada ejecución descarga una ventana móvil de 3 meses, y las filas del inicio de la ventana no tienen historia suficiente para la media de 30 días (`NULL`). Sin protección, esos `NULL` borrarían valores ya calculados en ejecuciones anteriores. Con `COALESCE(nuevo, existente)` nunca se pierde una métrica válida.
- **Métricas calculadas por activo, con ventanas de observaciones.** Los retornos y medias móviles se calculan dentro de cada ticker, sin mezclar series. Las ventanas cuentan observaciones (no días calendario) y se publican solo con la ventana completa, sin promedios parciales.
- **Validación de calidad con freno de emergencia.** Se descartan duplicados, nulos críticos, precios `<= 0` y rangos incoherentes, con un reporte por regla. Si se rechaza más del 10 % de las filas, el pipeline aborta en lugar de cargar datos dudosos.
- **Carga atómica.** Dimensión y hechos se escriben en una sola transacción: entra todo o no entra nada.
- **Esquema como única fuente de verdad.** `load.py` lee la estructura real de las tablas desde la base en lugar de redefinirla en Python.
- **Fallos visibles.** `main.py` devuelve código de salida `1` ante cualquier error, así el workflow se marca en rojo y el problema no pasa inadvertido.
- **Auto-reparación.** Como cada ejecución recarga 3 meses, si un día falla, la siguiente rellena el hueco sin intervención (por ejemplo, los fines de semana de cripto).
- **Rendimiento medido.** Pasar de un `INSERT` por fila a inserciones multi-fila por lote redujo la carga de ~35 s a ~2.4 s para 636 filas.

## Cómo ejecutarlo en local

```bash
git clone https://github.com/MatiasCarcamo01/pipeline-financiero.git
cd pipeline-financiero

python -m venv .venv
# Windows:      .venv\Scripts\Activate.ps1
# Linux/macOS:  source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env        # y completa DATABASE_URL con tu base PostgreSQL
```

```bash
python -m src.main --dry-run   # extrae y transforma, sin escribir en la base
python -m src.main             # pipeline completo
```

Cada módulo se puede probar por separado con `python -m src.extract`, `python -m src.transform` y `python -m src.load`.

## Orquestación

El workflow `.github/workflows/etl_pipeline.yml` se ejecuta de lunes a viernes a las 22:30 UTC, después del cierre de Wall Street en cualquier época del año, y también puede lanzarse manualmente desde la pestaña *Actions*. La cadena de conexión se guarda como secreto (`DATABASE_URL`) y nunca se sube al repositorio.

## Consultas de ejemplo

```sql
-- Último dato de cada activo
SELECT a.nombre, f.fecha, f.cierre, f.retorno_diario_pct, f.volatilidad_30d
FROM fact_precios_diarios f
JOIN dim_activos a USING (ticker)
WHERE f.fecha = (SELECT MAX(fecha) FROM fact_precios_diarios WHERE ticker = f.ticker)
ORDER BY a.categoria, a.nombre;

-- Activos cuya media de 7 días está por encima de la de 30 (tendencia alcista de corto plazo)
SELECT a.nombre, f.fecha, f.cierre, f.media_movil_7d, f.media_movil_30d
FROM fact_precios_diarios f
JOIN dim_activos a USING (ticker)
WHERE f.fecha = (SELECT MAX(fecha) FROM fact_precios_diarios WHERE ticker = f.ticker)
  AND f.media_movil_7d > f.media_movil_30d;
```

## Resultados

- 9 activos y ~636 filas procesadas por ejecución (ventana de 3 meses), con 0 filas rechazadas en las pruebas.
- Pipeline completo en ~8 s ejecutado en local.

<!-- Añade aquí una captura de la ejecución en verde en GitHub Actions: -->
<!-- ![Ejecución en Actions](docs/actions.png) -->

## Limitaciones y próximos pasos

- `yfinance` es una librería no oficial que depende de Yahoo Finance; una fuente de pago daría mayor garantía de disponibilidad.
- La volatilidad se expresa sin anualizar; anualizarla exige elegir 252 o 365 días según el tipo de activo.
- Aún no hay pruebas automatizadas (`pytest`) para las reglas de calidad y las métricas.
- No hay alertas activas más allá del aviso de fallo del workflow.
- Capa de consumo (API REST y dashboard interactivo): [finanzas-api-dashboard](https://github.com/MatiasCarcamo01/finanzas-api-dashboard)

## Autor

**[Matías Cárcamo]** · [[LinkedIn](https://www.linkedin.com/in/matias-carcamo-barrientos/)] · [matias17carcamo@gmail.com]