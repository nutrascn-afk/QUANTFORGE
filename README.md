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

**Importante sobre el plan gratuito:** Render puede poner el servicio en reposo tras un periodo sin actividad y el almacenamiento local es efímero. Es suficiente para consultar el panel y probar el flujo, pero no garantiza un bot 24/7 ni conservar posiciones abiertas/SQLite tras reinicios. Para automatización continua y datos persistentes se necesita alojamiento siempre activo y disco persistente. El bot se despliega con `BOT_AUTORUN=false` por seguridad.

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

## Automatización
Ajusta `BOT_AUTORUN`, `SCAN_INTERVAL_SECONDS`, `SCAN_SYMBOLS`, `SCAN_MARKET` y `SCAN_TIMEFRAME`. En el despliegue remoto se deja desactivada por defecto. El plan gratuito de Render no es adecuado para un proceso autónomo 24/7.

## API principal
- `GET /api/health`, `/api/state`, `/api/autorun`, `/api/events`, `/api/news`, `/api/memory`, `/api/market`
- `POST /api/scan`, `/api/backtest`, `/api/pause`, `/api/resume`

## Pruebas
```bash
python -m pytest -q
```
GitHub Actions ejecuta pruebas unitarias, comprobación sintáctica del frontend y compilación Python.

## Límites
No es HFT ni software financiero de producción; no garantiza datos en tiempo real ni rentabilidad. El backtest es simplificado y no modela profundidad, financiación, liquidaciones ni todos los gaps intrabar. Nunca conectes órdenes reales.
