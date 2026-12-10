# QUANTFORGE

Motor cuantitativo de **paper trading exclusivamente**: escaneo de varios mercados, tres estrategias, backtesting, control de riesgo, memoria SQLite, dashboard web, noticias RSS, asesor IA opcional y control Telegram opcional.

> **Seguridad:** no existe adaptador de órdenes reales. La aplicación exige `PAPER_MODE=true` y rechaza `LIVE_TRADING_ENABLED=true`. No introduzcas claves privadas de brokers. No hay promesa de rentabilidad.

## Ver el panel desde el móvil (sin clonar ni instalar)

El panel y la API se sirven desde **el mismo servicio web**. No dependemos de GitHub Pages: Pages solo puede alojar archivos estáticos y no puede ejecutar el backend Python. La aplicación completa se despliega en Render usando el blueprint incluido.

1. Abre [Deploy QUANTFORGE en Render](https://render.com/deploy?repo=https://github.com/nutrascn-afk/QUANTFORGE) e inicia sesión.
2. Confirma el repositorio y crea el servicio. Render instala dependencias, genera automáticamente `API_ACCESS_TOKEN` y publica el backend junto al panel.
3. En Render, abre el servicio `quantforge-api` y copia el valor de `API_ACCESS_TOKEN` en **Environment**.
4. Abre la URL HTTPS del servicio en Safari del iPhone. Introduce el token en **Secure access** y pulsa **Unlock**.
5. En Safari: Compartir → Añadir a favoritos (o Añadir a pantalla de inicio).

No hay que clonar el proyecto en el móvil ni mantener un PC encendido. El token se guarda únicamente en el almacenamiento local de ese Safari; no está incluido en el código público.

**Importante sobre el plan gratuito:** Render suspende un servicio Free tras 15 minutos sin tráfico entrante y el almacenamiento local es efímero. El bot se configura con `BOT_AUTORUN=true` y analiza automáticamente cada `SCAN_INTERVAL_SECONDS` (por defecto, 900 segundos) mientras el proceso está activo. Para reducir las suspensiones, puedes crear un monitor HTTP gratuito en [UptimeRobot](https://uptimerobot.com/) sin tarjeta: añade un monitor HTTP(s) con la URL pública de este servicio seguida de `/api/health` y selecciona el intervalo gratuito de 5 minutos. Cada comprobación genera tráfico entrante y puede mantener despierto el servicio; Render concede 750 horas Free por espacio de trabajo y mes, por lo que un único servicio activo todo el mes consume casi todo ese cupo. Esto es un intento de mantenerlo activo, no una garantía de disponibilidad 24/7: Render puede reiniciar o suspender instancias Free por otros motivos. La persistencia opcional con Supabase guarda el saldo, las posiciones abiertas, el historial de operaciones y los eventos en la nube, y restaura el estado al iniciar el backend. Para activarla, crea en el proyecto Supabase independiente de QUANTFORGE las tablas `quantforge_state` y `quantforge_events` (con RLS activado y acceso solo para `service_role`), y configura en Render `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY` con la URL del proyecto y la Secret key `sb_secret_...`. La clave secreta se usa solo en el backend y nunca debe ponerse en el frontend ni en GitHub. El endpoint autenticado `/api/persistence` informa si la conexión está configurada y el último guardado. Si Supabase no está configurado o deja de estar disponible, la app cae en almacenamiento local y puede perder los cambios posteriores; verifica el estado de persistencia. Esto no convierte el hosting gratuito en una plataforma de trading de producción.

## Requisitos e inicio local

Python 3.11+.

```bash
python -m venv .venv
# Windows: .\\.venv\\Scripts\\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
Abre `http://127.0.0.1:8000`; documentación API en `/docs`.

## Mercados y datos
- Cripto: velas OHLCV públicas con CCXT/Kraken spot (puedes seleccionar Binance con `CRYPTO_EXCHANGE=binance`).
- Acciones, ETF, índices, forex y materias primas: Yahoo Finance vía yfinance. Los tickers y la cobertura dependen del proveedor.
- Conectores de solo lectura; los datos gratuitos pueden retrasarse, limitarse o interrumpirse.

## Estrategias, riesgo y simulación
- Tendencia: EMA 20/50 con filtro RSI.
- Ruptura: Donchian 20 con confirmación de volumen.
- Reversión: Bollinger y RSI extremo.
- Tamaño por riesgo porcentual, stops ATR, límites de exposición, pérdida diaria y drawdown.
- Comisión, spread y deslizamiento configurables. Solo se abren posiciones simuladas.

## Análisis diario con IA (opcional)

QUANTFORGE envía a Gemini un resumen compacto de operaciones cerradas de Paper Trading una vez al día (23:55 UTC). El panel permite solicitar el informe manualmente. Además, con al menos 10 operaciones cerradas, Gemini puede proponer hasta tres configuraciones acotadas para la estrategia EMA/RSI/ATR. QUANTFORGE las valida contra una lista blanca de parámetros y ejecuta backtests cronológicos fuera de muestra (70/30), incluyendo comisión, spread y deslizamiento. La evaluación compara cada candidato con la configuración base en los símbolos configurados.

Los candidatos solo se marcan como **elegibles para revisión humana** si superan umbrales conservadores (mínimo 30 operaciones fuera de muestra por símbolo, rentabilidad superior, expectativa positiva y drawdown no peor por más de un punto porcentual). Con menos datos se marcan como insuficientes. Esto no demuestra rentabilidad futura y el backtest sigue siendo simplificado. Esta primera versión optimiza únicamente la estrategia EMA/RSI/ATR parametrizada, no todo el conjunto de tres estrategias en producción. Ningún candidato se activa, modifica el motor, cambia parámetros de riesgo ni despliega código automáticamente; la incorporación queda pendiente de revisión y aprobación humana.

Para activarlo:
1. Crea una clave de Gemini API en [Google AI Studio](https://aistudio.google.com/apikey).
2. En Render → servicio `quantforge-api` → Environment, añade `GEMINI_API_KEY` con tu primera clave. No la publiques ni la compartas por chat.
3. Opcionalmente añade `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3` y `GEMINI_API_KEY_4` para un máximo de cuatro claves. QUANTFORGE las rota entre peticiones y hace failover acotado ante errores de cuota, autenticación, servidor o red. Cada clave se intenta como máximo una vez por petición. Las claves del mismo proyecto de Google comparten cuota; las claves no multiplican límites por sí solas.
4. Opcionalmente configura `GEMINI_MODEL` (por defecto `gemini-3.1-flash-lite`) y `AI_DAILY_REVIEW_ENABLED=true`.
5. Guarda los cambios y espera al redeploy. El endpoint autenticado `/api/ai/keys` muestra el número de claves configuradas y estadísticas agregadas, nunca sus valores. En el dashboard aparecerá el panel **QUANTFORGE AI**.

El ciclo de experimentos también puede iniciarse manualmente desde el panel **Generate and test experiments**. Requiere al menos 10 operaciones cerradas; la validación robusta exige 30 o más operaciones fuera de muestra por símbolo para que un candidato pueda pasar a revisión humana.

El nivel gratuito, los modelos disponibles y sus cuotas pueden cambiar; comprueba el panel de Google AI Studio. En el nivel gratuito, Google indica que el contenido enviado puede utilizarse para mejorar sus productos. El resumen enviado contiene estadísticas y operaciones simuladas, no credenciales, pero revisa esta condición antes de activarlo. La IA puede equivocarse y sus propuestas son hipótesis: deben validarse con backtesting fuera de muestra y paper trading. Nunca se aplican automáticamente.

El autorun analiza las listas de los seis mercados (cripto, forex, acciones, ETF, materias primas e índices) de forma secuencial; conserva `SCAN_SYMBOLS` como símbolos adicionales para el mercado indicado en `SCAN_MARKET`. En el blueprint de Render, `BOT_AUTORUN=true`; el bucle automático se inicia al arrancar FastAPI y no requiere pulsar Run. El intervalo predeterminado es 900 segundos después de completar cada ciclo. En el plan Free, el tiempo total de descarga de datos puede hacer que un ciclo tarde más de 15 minutos; el alojamiento no garantiza ejecución continua.

## API principal
- `GET /api/health`, `/api/state`, `/api/autorun`, `/api/events`, `/api/news`, `/api/memory`, `/api/market`, `/api/performance/analytics`, `/api/research/monte-carlo`, `/api/research/stress-test`
- `POST /api/scan`, `/api/backtest`, `/api/pause`, `/api/resume`, `/api/analysis/multi-timeframe`, `/api/portfolio/allocation`, `/api/research/direction-model`, `/api/research/walk-forward`, `/api/research/portfolio-risk`, `/api/ai/committee`

## Pruebas
```bash
python -m pytest -q
```
GitHub Actions ejecuta pruebas unitarias, comprobación sintáctica del frontend y compilación Python.

## Límites
No es HFT ni software financiero de producción; no garantiza datos en tiempo real ni rentabilidad. El backtest es simplificado y no modela profundidad, financiación, liquidaciones ni todos los gaps intrabar. Nunca conectes órdenes reales.


## Specialist agent architecture

QUANTFORGE's scan pipeline now includes the core validation, strategy ensemble and risk stages, a regime-aware Strategy Router, six original deterministic specialists and seven additional quantitative research agents. Gemini Decision Support and multi-timeframe comparison are on demand. Order Flow and Macro Economics are explicitly marked unavailable until suitable data feeds exist:

- **Market Regime:** classifies recent price action as bullish, bearish, or sideways using EMA structure and ATR-normalized slope.
- **Anomaly Detection:** flags unusually large candle returns or volume versus a rolling baseline.
- **Correlation Analysis:** calculates recent return correlations across the configured scan watchlist.
- **News Analysis:** screens configured RSS headlines for macro/event risk terms. It is keyword triage, not verified event-impact analysis.
- **Sentiment Analysis:** calculates a transparent lexicon-based headline sentiment score; coverage and bias depend on RSS feeds.
- **Position Supervisor:** may close a paper position early only when adverse EMA alignment and an opposite strategy signal are both present. Hard stop-loss/take-profit checks are evaluated first.
- **Gemini Decision Support:** on-demand second opinion for the latest candidate paper signals. It is advisory only and cannot authorize trades, bypass broker risk checks, alter risk limits, or activate strategies.

The dashboard's Agents panel is backed by `GET /api/agents`. Every scan returns specialist results and logs them with the signal event. Gemini review is available through `POST /api/ai/decision-support` and the dashboard button after a scan. News/sentiment are informational only; do not treat keyword scores as a trading edge. All execution remains paper-only.


## Quantitative research layer

The scan pipeline includes a regime-aware **Strategy Router**, a volatility-based risk throttle that can only reduce the configured base risk (50% during expanding/unknown volatility, 75% when ATR exceeds 3%, otherwise 100%), and deterministic research agents for volatility estimates, OHLCV liquidity proxies, candlestick pattern descriptions, configured execution-cost estimates, heuristic black-swan alerts, indicative inverse-volatility portfolio weights, and closed-trade review. The router can abstain when no candidate matches the detected regime. The position supervisor can close a paper position early only when adverse EMA alignment and an opposite strategy signal are both present; hard stop-loss/take-profit checks are evaluated first. This is a conservative paper-only rule, not a validated live exit model.

The dashboard also offers on-demand multi-timeframe comparison (15m, 1h, 1d), an indicative allocation preview, and trade-sequence analytics. Allocation outputs are research weights only and do not place orders. The liquidity module is an OHLCV proxy, not order-book depth. Execution quality uses configured fees/spread/slippage, not actual fills. Black-swan alerts are heuristics, not event predictions. Trade statistics are unreliable with small samples. Order-flow analysis remains unavailable until a reliable trade-tape/order-book feed is connected; macro-economic analysis likewise needs a dedicated calendar/fundamental data provider. These limitations are surfaced rather than filled with invented data.

The expanded pipeline remains paper-only. The Strategy Router only selects among existing strategy signals and never creates one. The volatility throttle never increases base risk, and the broker's absolute exposure, daily-loss and drawdown limits remain authoritative. The early-exit supervisor requires two independent conditions and cannot override the broker's risk lock. Multi-timeframe and portfolio allocation previews are advisory and do not execute trades.


## Research laboratory

The authenticated research endpoints and dashboard lab provide:
- Chronological expanding-window walk-forward validation of the baseline strategy, with explicit test windows and configured cost assumptions.
- A NumPy logistic-regression direction baseline trained on past OHLCV-derived features and evaluated on a later chronological holdout. It is research-only and is never connected to live or paper order generation.
- Monte Carlo bootstrap scenarios from at least 10 closed paper trades, reporting final-equity and drawdown percentiles plus capital-depletion frequency.
- Parallel price-shock scenarios for currently open paper positions.
- Equal-weight historical portfolio VaR/CVaR and timestamp-aligned correlations.

These tools are diagnostics, not predictive guarantees. Walk-forward and ML metrics can be unstable and can degrade out of sample. Monte Carlo assumes historical trade P/L is representative of future outcomes. Stress tests simplify execution, liquidity, correlations, gaps and margin. Portfolio VaR is a per-bar historical estimate, not annualized. None of these research results change the strategy, capital allocation, risk settings or open positions automatically.


The **Gemini Committee** is an on-demand four-request workflow: three analytical roles (technical, portfolio risk and adversarial review) plus one synthesis request. It uses the configured Gemini model through the key pool; it is not three independent AI providers. It may consume four model requests per review, returns advisory findings only, and cannot authorize or execute orders.


## Market-aware paper positions and cloud health

Each paper position stores its market category so the portfolio valuation fetches marks from the matching provider (for example, a forex position is not valued using the crypto market setting). Existing snapshots without a market field remain compatible and default to crypto. The dashboard's Cloud Persistence panel reports whether Supabase is configured, whether a snapshot was restored, the last successful save timestamp, and the latest connection error. A configured secret alone is not proof of a successful save; check the runtime status after deployment.
