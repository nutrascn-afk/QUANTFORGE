# QUANTFORGE

Motor cuantitativo de **paper trading exclusivamente**: escaneo de varios mercados, tres estrategias, backtesting, control de riesgo, memoria de resultados SQLite, dashboard web, noticias RSS, asesor IA opcional y control Telegram opcional.

> **Seguridad:** no existe adaptador de órdenes reales. La aplicación exige `PAPER_MODE=true` y rechaza `LIVE_TRADING_ENABLED=true`. No introduzcas claves privadas de brokers. No hay promesa de rentabilidad.

## Requisitos e inicio
Python 3.11+.

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
Abre `http://127.0.0.1:8000`; documentación API en `/docs`. Por seguridad, mantén el servicio en local: no lo expongas directamente a Internet sin autenticación, TLS y controles de acceso.

## Mercados y datos
- Cripto: velas OHLCV públicas con CCXT/Kraken spot (puedes seleccionar Binance con `CRYPTO_EXCHANGE=binance`).
- Acciones, ETF, índices, forex y materias primas: Yahoo Finance vía yfinance. Los tickers y la cobertura dependen del proveedor.
- Los conectores son de solo lectura. Si no hay datos válidos, se devuelve un error; no se generan cotizaciones ficticias.
- Los datos gratuitos pueden retrasarse, limitarse o sufrir interrupciones. No equivalen a ticks ni a profundidad de mercado.

## Automatización
El archivo `.env.example` activa el escaneo automático en modo paper cada 900 segundos sobre `BTC/USD,ETH/USD,SOL/USD`. Ajusta `BOT_AUTORUN`, `SCAN_INTERVAL_SECONDS`, `SCAN_SYMBOLS`, `SCAN_MARKET` y `SCAN_TIMEFRAME` en `.env`. Puedes pausar y reanudar las nuevas entradas desde el dashboard o Telegram; los límites de riesgo bloquean nuevas operaciones aunque se intente reanudar.

## Estrategias incluidas
- Tendencia: cruce EMA 20/50 con filtro RSI.
- Ruptura: canal Donchian de 20 velas con confirmación de volumen.
- Reversión a la media: bandas de Bollinger y RSI extremo.
La señal se calcula con velas ya cerradas; el escáner elige la señal con mayor confianza heurística. Esa confianza no es una probabilidad calibrada.

## Riesgo y simulación
- Tamaño por riesgo porcentual y distancia al stop ATR.
- Límite de exposición, pérdida diaria y drawdown.
- Comisión, spread y deslizamiento configurables.
- Stops/objetivos simulados y bloqueo de nuevas entradas al alcanzar los límites.
- El broker y las posiciones en memoria se reinician al reiniciar el proceso. SQLite conserva señales, eventos, backtests y resultados de operaciones cerradas agrupados por estrategia/símbolo; el estado de posiciones abiertas del broker se reinicia al reiniciar el proceso.

## IA, noticias y Telegram
- Sin IA externa: explicación determinista local disponible.
- Ollama opcional: configura `OLLAMA_URL` y `OLLAMA_MODEL`; si falla, se usa el fallback local.
- RSS: el endpoint `/api/news` lee los feeds de `NEWS_FEEDS` (URLs separadas por coma).
- Telegram opcional: configura `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` para recibir avisos de aperturas/cierres paper; inicia el controlador en otra terminal con `python -m telegram_bot.control`. Comandos: `/status`, `/positions`, `/pause`, `/resume`, `/help`.

## Docker
```bash
 docker build -t quantforge .
 docker run --rm --env-file .env -e DATABASE_PATH=/data/quantforge.db -p 127.0.0.1:8000:8000 -v quantforge-data:/data quantforge
```

## GitHub Pages y acceso desde iPhone

La publicación web usa GitHub Actions y se actualiza automáticamente en cada cambio de `main`.
- Dashboard: https://nutrascn-afk.github.io/QUANTFORGE/
- La interfaz se publica automáticamente desde `frontend/` con GitHub Actions. No hace falta clonar el repositorio ni instalar nada para consultar el panel.
- Pages solo sirve archivos estáticos; el motor Python necesita un servicio backend independiente.
### Activación inicial de Pages (solo una vez)
En GitHub abre **Settings → Pages → Build and deployment → Source** y selecciona **GitHub Actions**. La integración conectada puede subir código y ejecutar Actions, pero no tiene permiso administrativo para activar Pages en la configuración del repositorio. Después, entra en **Actions → Deploy QUANTFORGE dashboard to GitHub Pages → Run workflow**. Cuando el despliegue termine correctamente, la URL será https://nutrascn-afk.github.io/QUANTFORGE/.

- Despliegue del backend: [crear servicio desde el blueprint de Render](https://render.com/deploy?repo=https://github.com/nutrascn-afk/QUANTFORGE). El blueprint genera un token API propio. Copia el valor de `API_ACCESS_TOKEN` desde el panel de variables de entorno de Render.
- En la web de Pages, introduce la URL HTTPS de Render y ese token en **API connection**, y pulsa **Connect**. URL y token se guardan en el almacenamiento local de Safari de ese iPhone.
- El backend acepta peticiones CORS solo desde el dominio Pages. Las rutas de API requieren el token; la ruta de salud es pública. Nunca se ponen secretos dentro del código publicado en Pages.
- El plan gratuito de Render puede suspender el backend cuando no se usa y su almacenamiento local es efímero. Es suficiente para probar acceso remoto, pero no garantiza ejecución continua ni persistencia de posiciones abiertas. Para automatización 24/7 y datos persistentes se necesita un plan/almacenamiento permanente.

## API principal
- `GET /api/health`, `/api/state`, `/api/autorun`, `/api/events`, `/api/news`, `/api/memory`, `/api/market`
- `POST /api/scan`, `/api/backtest`, `/api/pause`, `/api/resume`
- `POST /api/advice` (asesor opcional Ollama con fallback local)

El escaneo puede ejecutarse automáticamente en segundo plano cuando `BOT_AUTORUN=true`, o manualmente desde el dashboard/API. Solo abre posiciones simuladas; no hay ejecución de órdenes reales ni servicio HFT.

## Pruebas
```bash
python -m pytest -q
```
GitHub Actions ejecuta pruebas unitarias en Python 3.11 y 3.12 con series sintéticas reproducibles. También intenta un smoke-test no bloqueante contra Kraken y Yahoo Finance para validar velas públicas reales; puede fallar temporalmente por límites, red o disponibilidad del proveedor sin invalidar las pruebas unitarias.

## Límites importantes
No es HFT ni software de producción, no garantiza cobertura universal, datos en tiempo real ni rentabilidad. El backtest actual es una simulación simplificada (principalmente posiciones largas y ejecución al cierre de vela), no modela profundidad, financiación, liquidaciones ni todos los gaps intrabar. Evalúa fuera de muestra y con costes conservadores antes de extraer conclusiones. Nunca conectes órdenes reales.


## Acceso desde iPhone mediante GitHub Pages
La interfaz estática se publica en GitHub Pages mediante GitHub Actions, sin clonar el repositorio. El backend Python no puede ejecutarse en Pages: debe desplegarse como servicio web independiente. El blueprint `render.yaml` prepara una instancia de backend en Render; el plan gratuito puede entrar en suspensión y su disco es efímero, por lo que no se debe confiar en él para mantener un bot autónomo ni posiciones abiertas. Para funcionamiento continuo y persistencia se necesita un servicio y almacenamiento persistente adecuados.
Una vez desplegado el backend, abre la web de Pages, pega la URL HTTPS del servicio en **API connection** y pulsa **Connect**. La URL queda guardada solo en ese navegador/dispositivo. CORS está limitado al dominio Pages y localhost.
