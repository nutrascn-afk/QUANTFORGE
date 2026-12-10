# QUANTFORGE

Motor cuantitativo **exclusivamente de paper trading** con datos de mercado de solo lectura, backtesting reproducible, gestión de riesgo, persistencia SQLite y dashboard web.

> **Seguridad:** QUANTFORGE no envía órdenes reales ni solicita claves privadas de brokers. La ejecución está simulada y el modo real está bloqueado por diseño. No hay promesa de rentabilidad. Los datos gratuitos pueden retrasarse, faltar o cambiar de disponibilidad.

## Requisitos
- Python 3.11+
- Node.js 20+ (solo para desarrollo del dashboard)

## Inicio rápido
```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn backend.main:app --reload
```
Abre `http://127.0.0.1:8000`. La interfaz está servida por FastAPI. Documentación API: `/docs`.

## Fuentes
- Cripto: velas públicas OHLCV mediante CCXT (Binance spot, solo lectura).
- Acciones, ETF, índices, divisas y materias primas: Yahoo Finance mediante `yfinance`; cobertura y retraso dependen del símbolo.
- Si un proveedor no devuelve datos válidos, el sistema devuelve un error explícito; nunca rellena cotizaciones reales con datos inventados.
- El backtest usa datos históricos suministrados o descargados y aplica comisión, spread y deslizamiento configurables.

## Controles de riesgo
- Tamaño de posición basado en riesgo porcentual y distancia ATR.
- Límites de exposición, pérdida diaria y drawdown.
- Stop y objetivo calculados antes de abrir una posición.
- Simulador con comisiones, spread y slippage; posiciones y operaciones persistidas en SQLite.
- Circuit breaker al alcanzar límites de pérdida.

## Pruebas
```bash
pytest -q
```
La CI ejecuta pruebas unitarias en Python 3.11 y 3.12. Los tests usan series sintéticas deterministas para que sean reproducibles; la comprobación de proveedores reales es una tarea de smoke-test opcional y no condiciona la CI.

## Configuración
Copia `.env.example` a `.env`. No introduzcas credenciales privadas de exchanges. `PAPER_MODE=true` es obligatorio; `LIVE_TRADING_ENABLED=true` provoca un error al arrancar.

## Limitaciones
No es HFT, no sustituye un broker, no garantiza datos tick/order-book ni rentabilidad. No uses resultados de backtest como predicción. Antes de confiar en una estrategia, revisa cobertura, sesgo de supervivencia, sobreajuste, periodos fuera de muestra y costes reales.
