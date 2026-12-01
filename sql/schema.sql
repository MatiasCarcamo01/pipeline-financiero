-- Esquema en estrella para el monitor financiero diario.
-- Es idempotente: se puede ejecutar varias veces sin error.

-- Dimension: catalogo de activos
CREATE TABLE IF NOT EXISTS dim_activos (
    ticker     VARCHAR(20)  PRIMARY KEY,
    nombre     VARCHAR(100) NOT NULL,
    categoria  VARCHAR(20)  NOT NULL
               CHECK (categoria IN ('indice', 'accion', 'cripto', 'divisa')),
    moneda     VARCHAR(3)   NOT NULL
);

-- Hechos: un registro por activo y por dia
CREATE TABLE IF NOT EXISTS fact_precios_diarios (
    fecha               DATE          NOT NULL,
    ticker              VARCHAR(20)   NOT NULL REFERENCES dim_activos (ticker),
    apertura            NUMERIC(18,6) NOT NULL CHECK (apertura > 0),
    maximo              NUMERIC(18,6) NOT NULL CHECK (maximo > 0),
    minimo              NUMERIC(18,6) NOT NULL CHECK (minimo > 0),
    cierre              NUMERIC(18,6) NOT NULL CHECK (cierre > 0),
    volumen             BIGINT        NOT NULL DEFAULT 0 CHECK (volumen >= 0),
    retorno_diario_pct  NUMERIC(12,4),
    media_movil_7d      NUMERIC(18,6),
    media_movil_30d     NUMERIC(18,6),
    volatilidad_30d     NUMERIC(12,4),
    cargado_en          TIMESTAMPTZ   NOT NULL DEFAULT now(),
    PRIMARY KEY (fecha, ticker),
    CHECK (maximo >= minimo)
);

-- La PK (fecha, ticker) ya sirve para ON CONFLICT y para filtrar por fecha.
-- Este indice acelera las consultas por activo ordenadas por fecha reciente.
CREATE INDEX IF NOT EXISTS idx_fact_ticker_fecha
    ON fact_precios_diarios (ticker, fecha DESC);