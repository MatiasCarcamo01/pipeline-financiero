-- Capa analitica: vistas para dashboards. Idempotente (CREATE OR REPLACE).
-- Nota: si luego cambias las columnas de una vista, haz DROP VIEW antes.
-- Evita el simbolo de porcentaje en este archivo (ni en comentarios).

-- Dimension de fechas: calendario continuo para el modelo en BI
CREATE OR REPLACE VIEW vw_dim_fecha AS
SELECT d::date                              AS fecha,
       EXTRACT(YEAR FROM d)::int            AS anio,
       EXTRACT(MONTH FROM d)::int           AS mes,
       TO_CHAR(d, 'YYYY-MM')                AS anio_mes,
       EXTRACT(ISODOW FROM d)::int          AS dia_semana,
       (EXTRACT(ISODOW FROM d) < 6)         AS es_dia_habil
FROM generate_series(
        (SELECT MIN(fecha) FROM fact_precios_diarios),
        (SELECT MAX(fecha) FROM fact_precios_diarios),
        interval '1 day') AS d;

-- Foto del ultimo dia disponible de cada activo, con tendencia
CREATE OR REPLACE VIEW vw_ultimo_dia AS
SELECT a.ticker, a.nombre, a.categoria, a.moneda,
       f.fecha, f.cierre, f.retorno_diario_pct,
       f.media_movil_7d, f.media_movil_30d, f.volatilidad_30d,
       CASE
         WHEN f.media_movil_30d IS NULL THEN NULL
         WHEN f.media_movil_7d > f.media_movil_30d THEN 'alcista'
         WHEN f.media_movil_7d < f.media_movil_30d THEN 'bajista'
         ELSE 'neutral'
       END AS tendencia
FROM fact_precios_diarios f
JOIN dim_activos a USING (ticker)
WHERE f.fecha = (SELECT MAX(x.fecha) FROM fact_precios_diarios x WHERE x.ticker = f.ticker);

-- Rendimiento acumulado: indice base 100 desde el primer dato de cada activo
CREATE OR REPLACE VIEW vw_rendimiento_acumulado AS
SELECT f.ticker, a.nombre, a.categoria, f.fecha, f.cierre,
       ROUND(f.cierre / FIRST_VALUE(f.cierre) OVER (PARTITION BY f.ticker ORDER BY f.fecha) * 100, 2)
         AS indice_base_100
FROM fact_precios_diarios f
JOIN dim_activos a USING (ticker);

-- Drawdown: distancia en puntos porcentuales al maximo previo
CREATE OR REPLACE VIEW vw_drawdown AS
SELECT t.ticker, a.nombre, a.categoria, t.fecha, t.cierre, t.max_previo,
       ROUND((t.cierre / t.max_previo - 1) * 100, 4) AS drawdown_pct
FROM (
  SELECT ticker, fecha, cierre,
         MAX(cierre) OVER (PARTITION BY ticker ORDER BY fecha) AS max_previo
  FROM fact_precios_diarios
) t
JOIN dim_activos a USING (ticker);

-- Cruces de medias moviles (7 dias vs 30 dias), en ambos sentidos
CREATE OR REPLACE VIEW vw_cruces_medias AS
WITH s AS (
  SELECT ticker, fecha, cierre,
         media_movil_7d > media_movil_30d AS alcista,
         LAG(media_movil_7d > media_movil_30d)
           OVER (PARTITION BY ticker ORDER BY fecha) AS alcista_prev
  FROM fact_precios_diarios
  WHERE media_movil_7d IS NOT NULL AND media_movil_30d IS NOT NULL
)
SELECT s.ticker, a.nombre, s.fecha, s.cierre,
       CASE WHEN s.alcista THEN 'cruce_alcista' ELSE 'cruce_bajista' END AS senal
FROM s
JOIN dim_activos a USING (ticker)
WHERE s.alcista_prev IS NOT NULL AND s.alcista <> s.alcista_prev;

-- Correlacion de retornos diarios entre pares de activos (ultimos 90 dias)
-- Solo cuenta los dias en que ambos activos cotizan.
CREATE OR REPLACE VIEW vw_correlacion_90d AS
SELECT a.ticker AS ticker_a, b.ticker AS ticker_b,
       ROUND(CORR(a.retorno_diario_pct, b.retorno_diario_pct)::numeric, 3) AS correlacion,
       COUNT(*) AS observaciones
FROM fact_precios_diarios a
JOIN fact_precios_diarios b ON a.fecha = b.fecha
WHERE a.fecha >= (SELECT MAX(fecha) FROM fact_precios_diarios) - 90
GROUP BY a.ticker, b.ticker;