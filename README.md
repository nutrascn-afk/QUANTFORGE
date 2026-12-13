# QUANTFORGE

Motor cuantitativo de **paper trading exclusivamente**: escaneo de varios mercados, estrategias sistemáticas, backtesting, control de riesgo, persistencia SQLite/Supabase, dashboard web, noticias RSS, asesor IA opcional y control Telegram opcional.

> **Seguridad:** no existe adaptador de órdenes reales. La aplicación exige `PAPER_MODE=true` y rechaza `LIVE_TRADING_ENABLED=true`. No introduzcas claves privadas de brokers. No hay promesa de rentabilidad.

## Ver el panel desde el móvil (sin clonar ni instalar)

El panel y la API se sirven desde **el mismo servicio web**. No dependemos de GitHub Pages: Pages solo puede alojar archivos estáticos y no puede ejecutar el backend Python. La aplicación completa se despliega en Render usando el blueprint incluido.

1. Abre [Deploy QUANTFORGE en Render](https://render.com/deploy?repo=https://github.com/nutrascn-afk/QUANTFORGE) e inicia sesión.
2. Antes del primer arranque, configura en el Blueprint/Environment las variables obligatorias:
   - `SUPABASE_URL`: URL del proyecto Supabase dedicado a QUANTFORGE.
   - `SUPABASE_SERVICE_ROLE_KEY`: Secret key del proyecto (solo backend; nunca en el frontend).
   - `API_ACCESS_TOKEN`: secreto aleatorio de al menos 32 caracteres (Render puede generarlo).
   - `PAPER_MODE=true`, `LIVE_TRADING_ENABLED=false` y `BOT_AUTORUN=true`.
   - Si `AI_DAILY_REVIEW_ENABLED=true`, añade también `GEMINI_API_KEY`; si no vas a usar Gemini, establece `AI_DAILY_REVIEW_ENABLED=false`.
3. Confirma el repositorio y crea el servicio. El backend valida estas variables al arrancar: si falta persistencia Supabase o una clave exigida por una integración habilitada, el proceso falla de forma explícita en lugar de operar con una cuenta efímera.
4. En Render, abre el servicio `quantforge-api` y copia el valor de `API_ACCESS_TOKEN` en **Environment**.
5. Abre la URL HTTPS del servicio en Safari del iPhone. Introduce el token en **Secure access** y pulsa **Unlock**.
6. En Safari: Compartir → Añadir a favoritos (o Añadir a pantalla de inicio).

No hay que clonar el proyecto en el móvil ni mantener un PC encendido. El token se guarda únicamente en el almacenamiento local de ese Safari; no está incluido en el código público.

**Importante sobre el plan gratuito:** Render suspende un servicio Free tras 15 minutos sin tráfico entrante y el almacenamiento local es efímero. El bot se configura con `BOT_AUTORUN=true` y analiza automáticamente cada `SCAN_INTERVAL_SECONDS` (por defecto, 900 segundos) mientras el proceso está activo. Para reducir las suspensiones, puedes crear un monitor HTTP gratuito en [UptimeRobot](https://uptimerobot.com/) sin tarjeta: añade un monitor HTTP(s) con la URL pública de este servicio seguida de `/api/health` y selecciona el intervalo gratuito de 5 minutos. Cada comprobación genera tráfico entrante y puede mantener despierto el servicio; Render concede 750 horas Free por espacio de trabajo y mes, por lo que un único servicio activo todo el mes consume casi todo ese cupo. Esto es un intento de mantenerlo activo, no una garantía de disponibilidad 24/7: Render puede reiniciar o suspender instancias Free por otros motivos. La persistencia con Supabase guarda el saldo, las posiciones abiertas, el historial de operaciones y los eventos en la nube, y restaura el estado al iniciar el backend. En Render es obligatoria: crea en el proyecto Supabase independiente de QUANTFORGE las tablas `quantforge_state` y `quantforge_events` (con RLS activado y acceso solo para `service_role`), y configura en Render `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY` con la URL del proyecto y la Secret key `sb_secret_...`. La clave secreta se usa solo en el backend y nunca debe ponerse en el frontend ni en GitHub. El endpoint autenticado `/api/persistence` informa si la conexión está configurada y el último guardado. Si Supabase no está configurado, Render no inicia el servicio; si deja de estar disponible durante la ejecución, se bloquean las nuevas entradas y debes verificar el estado de persistencia. El modo SQLite local solo es adecuado para desarrollo. Esto no convierte el hosting gratuito en una plataforma de trading de producción.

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
- Momentum: ROC con alineación EMA 20/50 y confirmación RSI.
- Tamaño por riesgo porcentual, stops ATR, límites de exposición, pérdida diaria y drawdown.
- Comisión, spread y deslizamiento configurables. Solo se abren posiciones simuladas.

## Análisis diario con IA (opcional)

QUANTFORGE envía a Gemini un resumen compacto de operaciones cerradas de Paper Trading una vez al día (23:55 UTC). El panel permite solicitar el informe manualmente. Además, con al menos 10 operaciones cerradas, Gemini puede proponer hasta tres configuraciones acotadas para la estrategia EMA/RSI/ATR. QUANTFORGE las valida contra una lista blanca de parámetros y ejecuta backtests cronológicos fuera de muestra (70/30), incluyendo comisión, spread y deslizamiento. La evaluación compara cada candidato con la configuración base en los símbolos configurados.

Los candidatos solo se marcan como **elegibles para revisión humana** si superan umbrales conservadores (mínimo 30 operaciones fuera de muestra por símbolo, rentabilidad superior, expectativa positiva y drawdown no peor por más de un punto porcentual). Con menos datos se marcan como insuficientes. El motor de backtest comparte señales, ranking, repricing, sizing, throttle de riesgo y gestión de salidas con Paper Trading. El replay intrabar de 1m está implementado para cripto en 1h/4h/1d y el endpoint `/api/backtest` lo utiliza; las salidas se resuelven con velas de 1m y el trailing utiliza ATR horario ya cerrado. Si el proveedor no ofrece 4h, solo se reconstruye con cuatro velas horarias completas. El motor falla de forma cerrada ante huecos de datos. En otros mercados/proveedores, la respuesta indica explícitamente que se usa OHLCV de la temporalidad de señal y no un replay de 1m. Se ejecutó un primer estudio histórico de 180 días, pero se detectó después un look-ahead en el contexto de la vela de señal en el motor intrabar. Ese artefacto queda invalidado y no se usa para seleccionar ni recomendar estrategias. El motor ya se corrigió para decidir solo con velas superiores cerradas; el estudio train/holdout debe repetirse con esa corrección antes de tomar decisiones. No se recomienda cambiar la estrategia ni aumentar riesgo. No se afirma mejora de rentabilidad. Ningún candidato se activa, modifica parámetros de riesgo ni despliega código automáticamente.

Para activarlo:
1. Crea una clave de Gemini API en [Google AI Studio](https://aistudio.google.com/apikey).
2. En Render → servicio `quantforge-api` → Environment, añade `GEMINI_API_KEY` con tu primera clave. No la publiques ni la compartas por chat.
3. Opcionalmente añade `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3` y `GEMINI_API_KEY_4` con claves de hasta cuatro proyectos. QUANTFORGE rota las claves entre peticiones y aplica failover acotado si una falla; cada clave única se intenta como máximo una vez por petición. Las claves del mismo proyecto comparten cuota, por lo que para disponer de límites de proyecto independientes deben pertenecer a proyectos distintos. Nunca publiques estos secretos.
4. Opcionalmente configura `GEMINI_MODEL` (por defecto `gemini-3.1-flash-lite`) y `AI_DAILY_REVIEW_ENABLED=true`.
5. Guarda los cambios y espera al redeploy. El endpoint autenticado `/api/ai/keys` muestra el número de claves configuradas y estadísticas agregadas, nunca sus valores. En el dashboard aparecerá el panel **QUANTFORGE AI**.

El ciclo de experimentos también puede iniciarse manualmente desde el panel **Generate and test experiments**. Requiere al menos 10 operaciones cerradas; la validación robusta exige 30 o más operaciones fuera de muestra por símbolo para que un candidato pueda pasar a revisión humana.

### Comité multi-proveedor (Gemini + Groq + OpenRouter)

El endpoint autenticado `POST /api/ai/committee` solicita tres perspectivas internas a Gemini y, en paralelo, llama a Groq y OpenRouter cuando están configurados. Las dos respuestas externas se registran por separado, con proveedor, modelo, latencia, uso de tokens y estado; los fallos de un proveedor no impiden recibir las otras respuestas. El número de proveedores independientes solo aumenta cuando una respuesta externa válida llega correctamente.

En Render → `quantforge-api` → Environment, añade:
- `GROQ_API_KEY`: clave de Groq.
- `GROQ_MODEL`: por defecto `openai/gpt-oss-120b` (modelo actual recomendado por Groq para sustituir modelos retirados).
- `OPENROUTER_API_KEY`: clave de OpenRouter.
- `OPENROUTER_MODEL`: por defecto `openrouter/free`, que enruta a modelos gratuitos disponibles.

El estado de cada proveedor se consulta en `GET /api/ai/providers`. Las claves nunca se muestran en la API, logs ni dashboard. OpenRouter limita el uso gratuito y su disponibilidad puede variar; Groq también aplica límites de cuota por cuenta/modelo. El comité es bajo demanda, no se invoca en cada vela ni en cada ciclo automático, para controlar cuota y latencia. Todos los resultados son advisory-only: no ejecutan órdenes, no modifican estrategias ni pueden anular PaperBroker o los límites de riesgo.

Ajusta `BOT_AUTORUN`, `SCAN_INTERVAL_SECONDS`, `SCAN_SYMBOLS`, `SCAN_MARKET` y `SCAN_TIMEFRAME`. En el blueprint de Render, `BOT_AUTORUN=true`; el bucle automático se inicia al arrancar FastAPI y no requiere pulsar Run. El intervalo predeterminado es 900 segundos (15 minutos).

## API principal
- `GET /api/health`, `/api/state`, `/api/autorun`, `/api/agents`, `/api/research`, `/api/persistence`, `/api/ai/keys`, `/api/ai/committee`, `/api/events`, `/api/news`, `/api/memory`, `/api/market`
- `POST /api/scan`, `/api/backtest`, `/api/research/robustness`, `/api/pause`, `/api/resume`
- `POST /api/risk/unlock-drawdown?acknowledge=true` permite solicitar la liberación explícita de un bloqueo por drawdown solo con cuenta sin posiciones, recuperación suficiente y guardado durable correcto; nunca reinicia el máximo histórico ni modifica los límites de riesgo.

## Pruebas
```bash
python -m pytest -q
```
GitHub Actions ejecuta pruebas unitarias, comprobación sintáctica del frontend y compilación Python.

## Límites
No es HFT ni software financiero de producción; no garantiza datos en tiempo real ni rentabilidad. El backtest es simplificado y no modela profundidad, financiación, liquidaciones ni todos los gaps intrabar. Nunca conectes órdenes reales.


## Specialist agent architecture

QUANTFORGE includes three core stages, seventeen deterministic specialists and three on-demand cloud AI providers/reviewers (23 roles in the roster).

- **Market Regime:** classifies recent price action as bullish, bearish, or sideways using EMA structure and ATR-normalized slope.
- **Anomaly Detection:** flags unusually large candle returns or volume versus a rolling baseline.
- **Correlation Analysis:** calculates recent return correlations across the configured scan watchlist.
- **News Analysis:** screens configured RSS headlines for macro/event risk terms. It is keyword triage, not verified event-impact analysis.
- **Sentiment Analysis:** calculates a transparent lexicon-based headline sentiment score; coverage and bias depend on RSS feeds.
- **Position Supervisor:** in paper mode, an early exit requires both adverse EMA alignment on two completed candles and an opposing routed strategy signal. Existing stop-loss/take-profit rules remain active. A one-scan cooldown prevents immediate reversal.
- **Gemini Decision Support:** three on-demand perspectives from one provider for the latest candidate paper signals.
- **Groq Independent Reviewer:** separate cloud provider called alongside Gemini; configured with `GROQ_API_KEY`.
- **OpenRouter Independent Reviewer:** separate cloud provider using the free-model router by default; configured with `OPENROUTER_API_KEY`.
- All three are advisory only and cannot authorize trades, bypass broker risk checks, alter risk limits, or activate strategies.

- **Liquidity Proxy:** uses OHLCV dollar-volume proxies only; it is not order-book depth.
- **Volatility Forecast:** EWMA and realized-volatility estimates, labelled as historical estimates rather than guaranteed forecasts.
- **Order Flow:** reads public CCXT order-book snapshots for supported crypto pairs; explicitly unavailable for other markets or when the provider has no two-sided book.
- **Macro Economics:** RSS event-risk triage only; no licensed macro calendar is connected.
- **Multi-Timeframe:** derives higher timeframes from the same OHLCV feed and reports insufficient history where applicable.
- **Pattern Recognition:** descriptive candle-pattern candidates, never standalone orders.
- **Portfolio Allocation:** indicative inverse-volatility weights across assets with cached market data; not automatic capital allocation.
- **Execution Quality:** estimated fees, spread and slippage from configuration, not actual fills.
- **Trade Review:** closed paper-trade expectancy, win rate, profit factor and loss streaks.
- **Black Swan Risk:** heuristic combination of price anomalies and risk headlines; not a rare-event prediction.
- **Predictive Model:** regularized logistic classifier with chronological Platt calibration, reliability metrics, a momentum benchmark and feature-drift diagnostics. It is advisory only and does not change order decisions.
- **Risk Throttle:** an internal control inside Risk Review reduces configured risk during volatility expansion, halves it after three consecutive losses and blocks new entries for 24 hours after five consecutive losses. After the cool-off, risk remains capped at 25% of the configured base until a profitable close resets the streak. It never increases configured base risk.

A regime-aware Strategy Router prioritizes trend/breakout strategies in directional regimes and mean-reversion in sideways regimes. The research API exposes empirical conditional return frequencies, walk-forward folds, bootstrap Monte Carlo sensitivity, risk-of-ruin estimates and deterministic portfolio stress scenarios. These are historical statistics, not calibrated predictions. GET /api/research summarizes current cached research; POST /api/research/robustness runs a historical robustness report. Strategy experiments now evaluate up to five instruments in each of the six markets when data is available. The Quant Research Lab in the dashboard displays indicative allocations and Monte Carlo results.
The dashboard's Agents panel is backed by `GET /api/agents`. Every scan returns specialist findings; agent telemetry reports last execution, input context, bounded output, errors and health, and restores recent agent diagnostics from persisted scan events after restart instead of treating every module as successfully executed. Gemini review is available through `POST /api/ai/decision-support`. An optional three-perspective Gemini committee is available through `POST /api/ai/committee`; all three perspectives use the same configured model, are on-demand, and require human review. News/sentiment are informational only; do not treat keyword scores as a trading edge. All execution remains paper-only.

## Portfolio risk and strategy research completion layer

The Quant Research Lab now includes a portfolio-level historical risk report:
- Gross and net notional exposure as a percentage of equity. The automatic risk throttle also halves risk after three consecutive closed losses and blocks new entries after five; existing stop/target management and broker hard limits remain in force.
- Symbol concentration (HHI), market-level exposure, and pairwise return correlations.
- One-bar historical 95% VaR and Expected Shortfall require at least 60 aligned return observations for every open position; 99% estimates require at least 250 aligned observations. The dashboard labels the horizon and reports bar intervals.
- Deterministic parallel-shock stress scenarios include ±5%, ±10% and ±20% shocks; Monte Carlo ruin sensitivity remains a separate diagnostic.

The same lab includes research-only candidate analysis for 20-bar momentum, OLS pairs-reversion z-scores, and ATR-sized adaptive grid levels. These candidates are deliberately **not connected to automatic entries**. Pairs z-scores do not establish cointegration, and grid levels do not model inventory, queue position, funding, or fills.

The dashboard's Paper Execution Simulator estimates market/limit fills, participation-capped partial quantities, top-of-book spread when available, volatility/range-based slippage and market impact, and fees. It records estimates for audit but never submits or queues an order. OHLCV cannot model queue position, hidden liquidity, routing, or guaranteed fills.
- Stock/ETF fundamentals are available on demand from a cached Yahoo Finance public company profile (24-hour cache). Coverage varies by ticker and fields may be stale or missing; they are not used to authorize or size trades.

The predictive logistic model now uses chronological train/calibration/test partitions, Platt calibration, reliability bins, Brier score, a simple momentum benchmark, and feature Population Stability Index drift diagnostics. Calibrated probabilities are still experimental and can decay when market regimes change. A separate directional ensemble weights the calibrated logistic and momentum votes by positive out-of-sample skill; its score is explicitly not a probability and is not connected to execution.

## Operations, market data and persistence

- `GET /api/operations` exposes paper-only mode, autorun, scan cycle coverage, specialist execution telemetry, Supabase status, configured Gemini key count, recent errors, current process RSS, memory-pressure classification and market-data cache size. It also reports Render's deployed branch and commit SHA so the running service can be compared with the merged GitHub revision.
- Public `GET /api/health` additionally reports automatic-scan freshness (`waiting` / `healthy` / `stale`) and memory pressure. The scheduled keepalive check fails on stale scans or critical memory pressure; Render's Free instance has a 512 MiB memory ceiling, so these checks are operational safeguards rather than a 24/7 availability guarantee.
- `GET /api/research/strategies` exposes research-only strategy candidates.
- `GET /api/research/macro` exposes cached public FRED indicators (policy rate, 10-year yield, unemployment, CPI, VIX and broad dollar index); the macro specialist receives this context and refreshes it every six hours. These are lagged context indicators, not a release calendar or trading signals.
- `GET /api/research/fundamentals?symbol=AAPL&market=stock` exposes an on-demand, 24-hour-cached Yahoo Finance fundamental snapshot for stocks and ETFs. Fields may be missing or stale and are not valuation signals.
- `POST /api/research/execution-sim` estimates market/limit fills, participation, spread, volatility slippage, impact and fees from the last completed candle and optional public crypto top-of-book. It never submits or queues an order.
- `GET /api/portfolio/history` returns persistent portfolio snapshots captured at the end of each market scan. The dashboard still samples live valuation every 10 seconds while open; the persistent history is at scan cadence, not a 10-second tick archive.
- Scan execution is serialized separately from broker state mutations, so public market downloads no longer hold the broker lock. Cloud persistence calls are made after releasing the broker lock.
- The last completed all-market scan is restored from the event log after restart; autorun waits only the remaining interval instead of immediately repeating a just-completed cycle.
- Supabase startup restoration attempts event-history import and paper-state restoration independently. Event recovery loads the newest bounded history and replays it chronologically.
- Yahoo Finance 4-hour requests are derived from hourly OHLCV bars; all providers pass OHLCV validation before strategy analysis.
- RSS news is deduplicated by normalized headline and incomplete/very short items are filtered. This is metadata quality triage only, not a fact-checking or misinformation detector.

The 95%/99% VaR and Expected Shortfall outputs are historical estimates, not guarantees. They cannot capture future gaps, market closures, provider outages, liquidation cascades, or unknown events. Public market data may be delayed or unavailable. Render Free can sleep/restart and does not guarantee continuous 24/7 execution; the scan loop starts only while the service process is running.

All automatic execution remains paper-only and uses QUANTFORGE's internal simulator. No external broker adapter, broker credentials, real-money order route, or live-trading switch is included. New strategy candidates are not auto-enabled based on a backtest alone.

### Advanced strategy research and historical execution replay

- The Quant Research Lab now evaluates cost-adjusted mean-reversion (rolling z-score + RSI) and Donchian breakout/volume candidates, ranks cross-asset momentum, and runs an Engle-Granger cointegration diagnostic for selected same-market pairs.
- The Engle-Granger p-value is a sample diagnostic, not proof of persistent cointegration. The pairs engine remains research-only and does not model borrow, funding, or synchronized leg execution.
- The Paper Execution Simulator includes a historical replay endpoint. It walks completed OHLCV bars, caps estimated participation using prior-bar volume, and records estimated fills, fees, and average price. It never submits, queues, or creates broker orders.
- Strategy research reports net-of-estimated-costs return, maximum drawdown, bar Sharpe (not annualized), profit factor where defined, exposure and trade-entry counts. None of these candidates are enabled for automatic paper entries.


## Portfolio risk budget and position supervision

This combined release candidate is maintained as a single paper-only deployment unit.

- The scan pipeline applies a deterministic correlation-based portfolio budget and leaves volatility scaling to the single Risk Throttle stage, avoiding a duplicate volatility haircut. The multiplier is capped at 1.0, so it cannot increase configured base risk; hard PaperBroker exposure, daily-loss and drawdown limits remain authoritative.
- A separate 60-second paper position-supervision loop checks open positions against fresh one-minute candles, applies stop/target exits and tightens (never loosens) trailing stops. It skips stale quotes and persists closed trades/state. This loop runs only while the Render process is awake; it cannot overcome Free-plan suspension.
- If the candidate lacks at least 60 completed return observations, its new-entry risk budget is zero. This is a conservative entry gate, not a liquidation signal.
- Render Free cannot guarantee 24/7 execution while the hosting provider may sleep/restart; persistent cloud state helps recovery but does not keep a process running.

## Redundant market-data provider and uptime

- Primary crypto candles: public CCXT exchange endpoints (Kraken by default); Yahoo Finance is the secondary source for supported USD pairs.
- Primary non-crypto candles: Yahoo Finance. An optional Twelve Data fallback is available for stocks, ETFs, forex, commodities, indices and supported crypto symbols.
- To enable the secondary provider, create an API key in Twelve Data and add `TWELVE_DATA_API_KEY` to the Render service Environment. The key is read only by the backend, is never returned by status endpoints, and is never committed to GitHub. Free-plan symbol coverage, historical depth and request credits are limited; unsupported symbols remain explicitly unavailable.
- The authenticated `GET /api/data/providers` endpoint reports configured provider names without exposing credentials. Candle responses include the provider used. The system continues to block entries on stale or invalid data.
- A GitHub Actions scheduled health check pings the public Render health endpoint every five minutes to reduce Free-instance sleep. GitHub scheduling can be delayed, and this does not guarantee 24/7 availability or override Render workspace hour limits.
- Telegram notifications and controls use a secure webhook registered automatically at application startup when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are configured in Render. The webhook validates Telegram's secret-token header and accepts commands only from the configured chat: `/status`, `/positions`, `/pause`, and `/resume`. Pause/resume controls affect paper scanning only; existing paper-position risk supervision remains active, and risk locks cannot be bypassed. The webhook secret is stored separately as `TELEGRAM_WEBHOOK_SECRET` in Render and is never exposed by the API. Render Free may sleep or restart, so Telegram responsiveness is limited by service availability. Never commit bot credentials.


## Phase 1 — AI decision intelligence

- `POST /api/ai/committee` runs three bounded Gemini perspectives (quant strategist, skeptical challenger and risk officer), aggregates structured verdicts, and explicitly flags disagreement. The three roles share the same Gemini provider/model; they are not independent providers.
- An optional independent Ollama second opinion is enabled by setting `OLLAMA_URL` in Render. `OLLAMA_MODEL` is optional and defaults to `qwen2.5:3b`. The API reports it as a second provider only after a successful Ollama response; local fallback text is never counted as an independent analyst.
- `GET /api/ai/providers` reports provider configuration without exposing endpoint URLs or credentials.
- `GET /api/ai/memory` returns recent historical AI decision records. These records are advisory and do not alter signals or risk limits.
- `GET /api/ai/evaluation` reports committee completion and prospective forecast performance (directional accuracy, Brier score and calibration error). Each calibrated forecast is recorded once per completed candle and resolved against the exact future completed candle at its forecast horizon. Metrics remain provisional until enough paper outcomes accumulate.
- AI confidence is discounted for missing calibration evidence, small holdout samples, high calibration error and model drift. Signal/forecast conflicts and committee disagreements are surfaced explicitly; conflicting candidates are not labelled as opportunities.
- No AI component can override PaperBroker controls, promote strategies automatically, or execute live orders. All recommendations remain paper-only and require human review.


## Configuración mínima para desplegar

Copia `.env.example` y completa como mínimo:
```dotenv
PAPER_MODE=true
LIVE_TRADING_ENABLED=false
BOT_AUTORUN=true
SUPABASE_URL=https://YOUR_PROJECT.supabase.co
SUPABASE_SERVICE_ROLE_KEY=YOUR_SUPABASE_SECRET_KEY
API_ACCESS_TOKEN=GENERATE_A_RANDOM_SECRET_AT_LEAST_32_CHARS
AI_DAILY_REVIEW_ENABLED=false
```
Si activas `AI_DAILY_REVIEW_ENABLED=true`, configura además `GEMINI_API_KEY`. No subas el archivo `.env` ni secretos a GitHub. Render Free puede suspenderse; Supabase es necesario para restaurar el estado de Paper Trading de forma durable.
