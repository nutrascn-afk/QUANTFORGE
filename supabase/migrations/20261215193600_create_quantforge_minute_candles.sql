create table if not exists public.quantforge_candles (
    provider text not null,
    market text not null check (market in ('crypto', 'stock', 'etf', 'forex', 'commodity', 'index')),
    symbol text not null,
    timeframe text not null check (timeframe = '1m'),
    ts timestamptz not null,
    open double precision not null check (open > 0),
    high double precision not null check (high > 0),
    low double precision not null check (low > 0),
    close double precision not null check (close > 0),
    volume double precision not null check (volume >= 0),
    captured_at timestamptz not null default now(),
    primary key (provider, market, symbol, timeframe, ts),
    constraint quantforge_candles_ohlc_valid check (
        high >= greatest(open, close, low)
        and low <= least(open, close, high)
    )
);

create index if not exists quantforge_candles_symbol_time_idx
    on public.quantforge_candles (symbol, timeframe, ts desc);

alter table public.quantforge_candles enable row level security;
revoke all on table public.quantforge_candles from anon, authenticated;
grant all on table public.quantforge_candles to service_role;
