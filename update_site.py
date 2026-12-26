"""
OmniQuant v17-S1 Standalone Auto-Updater
- Reads compact 20Y historical seed (data/history_seed.csv.gz)
- Fetches latest daily bars & live ETF quotes from Yahoo Finance + TWSE/FinMind
- Appends any new trading days seamlessly, runs exact OmniQuant v17-S1 model
- Rebuilds index.html ready for GitHub Pages (zero AI needed!)
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd

SEED_CSV = os.path.join('data', 'history_seed.csv.gz')
TEMPLATE_HTML = 'dashboard_template.html'
OUT_HTML = 'index.html'
UA = 'Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)'

TW_EOD_CHIP_COLS = [
    'foreign_net', 'trust_net', 'dealer_net', 'inst_total',
    'foreign_z1', 'foreign_z5', 'foreign_z10', 'trust_z5',
    'margin_bal', 'short_bal', 'margin_chg5', 'margin_chg10', 'margin_chg20', 'margin_washout',
    'tx_f_net_oi', 'tx_f_net_amt', 'txo_f_bull_oi', 'txo_f_bull_amt', 'tx_oi_chg5_z', 'txo_bull_z60'
]


def _http_get_json(url, timeout=20):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except Exception as e:
            if attempt == 2:
                raise e
            time.sleep(0.8)


def fetch_yahoo_ohlcv(symbol, start_ts=1735689600):
    end_ts = int(time.time()) + 86400 * 2
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={start_ts}&period2={end_ts}&interval=1d"
    data = _http_get_json(url)
    res = data['chart']['result'][0]
    ts = res.get('timestamp') or []
    q = res['indicators']['quote'][0]
    adj = res['indicators'].get('adjclose', [{}])[0].get('adjclose')
    tz_offset = res.get('meta', {}).get('gmtoffset', 0)
    rows = []
    for i, t in enumerate(ts):
        c = q['close'][i]
        if c is None:
            continue
        dt_str = datetime.fromtimestamp(t + tz_offset, tz=timezone.utc).strftime('%Y-%m-%d')
        rows.append({
            'date': dt_str,
            'open': q['open'][i] if q['open'][i] is not None else c,
            'high': q['high'][i] if q['high'][i] is not None else c,
            'low': q['low'][i] if q['low'][i] is not None else c,
            'close': c,
            'adjclose': adj[i] if (adj is not None and adj[i] is not None) else c,
            'volume': q['volume'][i] if q['volume'][i] is not None else 0.0,
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.drop_duplicates('date', keep='last').sort_values('date').reset_index(drop=True)
    return df, res.get('meta', {})


def fetch_yahoo_series(symbol, start_ts=1136073600):
    df, meta = fetch_yahoo_ohlcv(symbol, start_ts=start_ts)
    if df.empty:
        return pd.Series(dtype=float), meta
    s = pd.Series(df['adjclose'].values, index=df['date'].values, dtype=float)
    return s, meta


def fetch_finmind_recent(dataset, start_date):
    try:
        url = f"https://api.finmindtrade.com/api/v4/data?dataset={dataset}&start_date={start_date}"
        data = _http_get_json(url, timeout=15)
        if data.get('status') == 200 and data.get('data'):
            return pd.DataFrame(data['data'])
    except Exception:
        pass
    return pd.DataFrame()


def update_seed_with_latest():
    seed = pd.read_csv(SEED_CSV)
    seed['date'] = pd.to_datetime(seed['date']).dt.strftime('%Y-%m-%d')
    last_seed_date = seed['date'].iloc[-1]
    start_ts = int(pd.Timestamp(last_seed_date).timestamp()) - 86400 * 35

    # 1. Fetch recent ^TWII bars
    tw_new, _ = fetch_yahoo_ohlcv('^TWII', start_ts=start_ts)
    new_dates = tw_new[tw_new['date'] > last_seed_date].copy()

    # Also update the very last bar if same date (e.g. intraday -> EOD update)
    same_bar = tw_new[tw_new['date'] == last_seed_date]
    if not same_bar.empty:
        row = same_bar.iloc[-1]
        idx = seed.index[-1]
        for col in ['open', 'high', 'low', 'close']:
            seed.at[idx, col] = round(float(row[col]), 4)
        if float(row['volume']) > 0:
            seed.at[idx, 'volume'] = round(float(row['volume']), 4)

    if not new_dates.empty:
        print(f"Found {len(new_dates)} new TWII trading day(s): {new_dates['date'].tolist()}")
        g_symbols = {
            'vix_close': '^VIX', 'sox_close': '^SOX', 'sp500_close': '^GSPC',
            'usdt_close': 'TWD=X', 'us10y_close': '^TNX', 'gold_close': 'GC=F',
            'oil_close': 'CL=F', 'ixic_close': '^IXIC', 'hyg_close': 'HYG',
        }
        g_series = {}
        for col, sym in g_symbols.items():
            try:
                s, _ = fetch_yahoo_series(sym, start_ts=start_ts)
                if col == 'usdt_close':
                    s = s[(s >= 25.0) & (s <= 38.0)]
                s.index = pd.to_datetime(s.index) + pd.Timedelta(days=1)
                g_series[col] = s.sort_index()
            except Exception:
                g_series[col] = pd.Series(dtype=float)

        # Optional T-1 institutional & margin from FinMind public API
        inst_df = fetch_finmind_recent('TaiwanStockTotalInstitutionalInvestors', last_seed_date)
        marg_df = fetch_finmind_recent('TaiwanStockTotalMarginPurchaseShortSale', last_seed_date)

        inst_map = {}
        if not inst_df.empty and {'date', 'name', 'buy', 'sell'}.issubset(inst_df.columns):
            inst_df['net'] = (inst_df['buy'] - inst_df['sell']) / 1e8
            piv = inst_df.pivot_table(index='date', columns='name', values='net', aggfunc='sum')
            for d, r in piv.iterrows():
                inst_map[str(d)] = {
                    'foreign_net': float(r.get('Foreign_Investor', 0.0)),
                    'trust_net': float(r.get('Investment_Trust', 0.0)),
                    'dealer_net': float(r.get('Dealer_self', 0.0) + r.get('Dealer_Hedging', 0.0) + r.get('Dealer', 0.0)),
                    'inst_total': float(r.get('total', 0.0)),
                }

        marg_map = {}
        if not marg_df.empty and {'date', 'name', 'TodayBalance'}.issubset(marg_df.columns):
            for d, grp in marg_df.groupby('date'):
                mm = grp[grp['name'] == 'MarginPurchaseMoney']['TodayBalance']
                ms = grp[grp['name'] == 'ShortSale']['TodayBalance']
                marg_map[str(d)] = {
                    'margin_bal': float(mm.iloc[-1]) / 1e8 if not mm.empty else np.nan,
                    'short_bal': float(ms.iloc[-1]) if not ms.empty else np.nan,
                }

        prev_row = seed.iloc[-1].to_dict()
        append_rows = []
        for _, r in new_dates.iterrows():
            d_str = r['date']
            dt = pd.Timestamp(d_str)
            nr = dict(prev_row)
            nr['date'] = d_str
            nr['open'] = round(float(r['open']), 4)
            nr['high'] = round(float(r['high']), 4)
            nr['low'] = round(float(r['low']), 4)
            nr['close'] = round(float(r['close']), 4)
            nr['volume'] = round(float(r['volume']), 4) if float(r['volume']) > 0 else prev_row['volume']

            for col, s in g_series.items():
                if not s.empty:
                    sub = s[s.index <= dt]
                    if not sub.empty:
                        nr[col] = round(float(sub.iloc[-1]), 4)

            if d_str in inst_map:
                for k, v in inst_map[d_str].items():
                    nr[k] = round(v, 4)
            else:
                nr['foreign_net'] = 0.0
                nr['trust_net'] = 0.0
                nr['dealer_net'] = 0.0
                nr['inst_total'] = 0.0

            if d_str in marg_map:
                if not np.isnan(marg_map[d_str]['margin_bal']):
                    nr['margin_bal'] = round(marg_map[d_str]['margin_bal'], 4)
                if not np.isnan(marg_map[d_str]['short_bal']):
                    nr['short_bal'] = round(marg_map[d_str]['short_bal'], 4)

            for dc in ['tx_f_net_oi', 'tx_f_net_amt', 'txo_f_bull_oi', 'txo_f_bull_amt', 'tx_oi_chg5_z', 'txo_bull_z60']:
                nr[dc] = 0.0

            append_rows.append(nr)
            prev_row = nr

        seed = pd.concat([seed, pd.DataFrame(append_rows)], ignore_index=True)
        seed = seed.drop_duplicates('date', keep='last').sort_values('date').reset_index(drop=True)
        seed.to_csv(SEED_CSV, index=False, compression='gzip')
        print(f"Updated {SEED_CSV} -> {len(seed)} rows (latest: {seed['date'].iloc[-1]})")
    else:
        print(f"No newer TWII bars after {last_seed_date}; refreshing ETF quotes & dashboard.")

    return seed


def engineer_features(df_in):
    df = df_in.copy()
    df['date'] = pd.to_datetime(df['date'])
    df['date_str'] = df['date'].dt.strftime('%Y-%m-%d')
    df['ret'] = df['close'].pct_change()

    c = df['close']; h = df['high']; l = df['low']; o = df['open']
    v = df['volume'].replace(0, np.nan).ffill().fillna(1.0)

    for w in [5, 10, 20, 60, 120, 200]:
        df[f'ma{w}'] = c.rolling(w).mean()
        df[f'bias{w}'] = (c / df[f'ma{w}'] - 1.0) * 100.0
    df['ma20_slope'] = df['ma20'].pct_change(5) * 100
    df['ma60_slope'] = df['ma60'].pct_change(10) * 100

    low9 = l.rolling(9).min(); high9 = h.rolling(9).max()
    rsv = (c - low9) / (high9 - low9 + 1e-12) * 100
    k_vals, d_vals = np.zeros(len(df)), np.zeros(len(df))
    k_vals[0], d_vals[0] = 50.0, 50.0
    for i in range(1, len(df)):
        rv = rsv.iloc[i] if not np.isnan(rsv.iloc[i]) else 50.0
        k_vals[i] = (2/3) * k_vals[i-1] + (1/3) * rv
        d_vals[i] = (2/3) * d_vals[i-1] + (1/3) * k_vals[i]
    df['k9'] = k_vals; df['d9'] = d_vals; df['kd_diff'] = df['k9'] - df['d9']

    df['vol20'] = df['ret'].rolling(20).std() * np.sqrt(252) * 100
    df['body_pct'] = (c - o) / (o + 1e-12) * 100
    df['close_pos'] = (c - l) / (h - l + 1e-12)

    df['vol_ma20'] = v.rolling(20).mean()
    df['vol_ratio'] = v / (df['vol_ma20'] + 1e-12)
    obv = (np.sign(c.diff().fillna(0)) * v).cumsum()
    df['obv_z'] = (obv - obv.rolling(20).mean()) / (obv.rolling(20).std() + 1e-12)

    f_std = df['foreign_net'].rolling(60, min_periods=20).std().bfill() + 1e-6
    t_std = df['trust_net'].rolling(60, min_periods=20).std().bfill() + 1e-6
    df['foreign_z1'] = df['foreign_net'] / f_std
    df['foreign_z5'] = df['foreign_net'].rolling(5).sum() / (f_std * np.sqrt(5))
    df['foreign_z10'] = df['foreign_net'].rolling(10).sum() / (f_std * np.sqrt(10))
    df['trust_z5'] = df['trust_net'].rolling(5).sum() / (t_std * np.sqrt(5))

    df['margin_chg5'] = df['margin_bal'].pct_change(5) * 100
    df['margin_chg10'] = df['margin_bal'].pct_change(10) * 100
    df['margin_chg20'] = df['margin_bal'].pct_change(20) * 100
    df['margin_washout'] = c.pct_change(10) * 100 - df['margin_chg10']

    df['vix'] = df['vix_close']
    df['vix_chg3'] = df['vix'].pct_change(3) * 100
    df['vix_peak_turn'] = ((df['vix'].rolling(5).max() > 24) & (df['vix'] < df['vix'].rolling(5).max() * 0.92)).astype(float)
    df['sox_bias20'] = (df['sox_close'] / df['sox_close'].rolling(20).mean() - 1) * 100
    df['sox_ret5'] = df['sox_close'].pct_change(5) * 100
    df['sp500_bias60'] = (df['sp500_close'] / df['sp500_close'].rolling(60).mean() - 1) * 100
    df['ixic_bias20'] = (df['ixic_close'] / df['ixic_close'].rolling(20).mean() - 1) * 100
    df['hyg_bias20'] = (df['hyg_close'] / df['hyg_close'].rolling(20).mean() - 1) * 100
    df['usdt_chg10'] = df['usdt_close'].pct_change(10) * 100
    df['us10y_chg20'] = df['us10y_close'].diff(20)
    return df


def fetch_s1_macro_and_tw_etfs():
    s_shy, _ = fetch_yahoo_series('SHY', start_ts=1136073600)
    s_ief, _ = fetch_yahoo_series('IEF', start_ts=1136073600)
    s_tnx, _ = fetch_yahoo_series('^TNX', start_ts=1136073600)
    s_fx, _  = fetch_yahoo_series('TWD=X', start_ts=1136073600)
    s_fx = s_fx[(s_fx >= 25.0) & (s_fx <= 38.0)]

    tw_etfs = {}
    recent_ts = int(time.time()) - 86400 * 45
    for sym, code, label, role in [
        ('0050.TW',    '0050',   '元大台灣50',       '台股大盤核心 ETF'),
        ('006208.TW',  '006208', '富邦台50',         '低內扣台股大盤 ETF'),
        ('009816.TW',  '009816', '凱基台灣TOP50',    '台股高純度市值 ETF'),
        ('00865B.TW',  '00865B', '國泰美國短期公債', '短天期美債（1-12M 國庫券）'),
        ('00695B.TWO', '00695B', '富邦美債7-10',     '中天期美債（7-10Y 公債）'),
    ]:
        try:
            s_b, meta = fetch_yahoo_series(sym, start_ts=recent_ts)
            px = float(meta.get('regularMarketPrice') or s_b.iloc[-1])
            tw_etfs[code] = {'code': code, 'label': label, 'role': role, 'price': round(px, 2), 'date': s_b.index[-1]}
        except Exception as e:
            print(f"Warn: failed to fetch {sym}: {e}")

    return {
        'shy': {k: float(v) for k, v in s_shy.items()},
        'ief': {k: float(v) for k, v in s_ief.items()},
        'tnx': {k: float(v) for k, v in s_tnx.items()},
        'fx':  {k: float(v) for k, v in s_fx.items()},
        'tw_etfs': tw_etfs,
    }


def run_omniquant_v15_live(df_raw):
    df = df_raw.copy()
    for col in TW_EOD_CHIP_COLS:
        if col in df.columns:
            df[col] = df[col].shift(1).fillna(0.0)

    df['gold_chg10'] = df['gold_close'].pct_change(10).fillna(0.0) * 100.0
    df['oil_chg10'] = df['oil_close'].pct_change(10).fillna(0.0) * 100.0

    c = df['close'].values; ma5 = df['ma5'].values; ma20 = df['ma20'].values
    ma60 = df['ma60'].values; ma200 = df['ma200'].values
    ma60_s = df['ma60_slope'].fillna(0.0).values; bias20 = df['bias20'].fillna(0.0).values
    k9 = df['k9'].fillna(50.0).values; d9 = df['d9'].fillna(50.0).values
    m10 = df['margin_chg10'].fillna(0.0).values; vol_r = df['vol_ratio'].fillna(1.0).values
    obv_z = df['obv_z'].fillna(0.0).values; cpos = df['close_pos'].fillna(0.5).values
    body = df['body_pct'].fillna(0.0).values
    fz1 = df['foreign_z1'].fillna(0.0).values; fz5 = df['foreign_z5'].fillna(0.0).values
    fz10 = df['foreign_z10'].fillna(0.0).values; tz5 = df['trust_z5'].fillna(0.0).values
    ret1 = df['ret'].fillna(0.0).values

    vix = df['vix'].fillna(18.0).values; vix_pt = df['vix_peak_turn'].fillna(0.0).values
    vix_c3 = df['vix_chg3'].fillna(0.0).values; sox_b = df['sox_bias20'].fillna(0.0).values
    sox_r5 = df['sox_ret5'].fillna(0.0).values; sp_b60 = df['sp500_bias60'].fillna(0.0).values
    ixic_b = df['ixic_bias20'].fillna(0.0).values; hyg_b = df['hyg_bias20'].fillna(0.0).values
    usdt_c10 = df['usdt_chg10'].fillna(0.0).values; us10y_c20 = df['us10y_chg20'].fillna(0.0).values
    gold_c10 = df['gold_chg10'].values; oil_c10 = df['oil_chg10'].values
    tx_c5z = df['tx_oi_chg5_z'].fillna(0.0).values; txo_z = df['txo_bull_z60'].fillna(0.0).values

    v1 = (c > ma20).astype(float); v2 = (c > ma60).astype(float)
    v3 = ((c > ma200) | (ma60_s > 0.2)).astype(float); v4 = (sp_b60 > -0.5).astype(float)
    v5 = (sox_b > -1.0).astype(float); v6 = (hyg_b > -0.8).astype(float)
    v7 = ((vix < 23.0) | (vix_pt > 0.5)).astype(float)
    v8 = ((fz10 > -0.3) | (tz5 > 0.3) | (obv_z > 0.2)).astype(float)
    votes = pd.Series(v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8).ewm(span=3, adjust=False).mean().values

    intl_pts = (
        (sp_b60 > -0.5).astype(float) * 1.5 + (sox_b > -1.0).astype(float) * 1.5 +
        (ixic_b > -1.0).astype(float) * 1.0 + (hyg_b > -0.8).astype(float) * 1.5 +
        ((vix < 23.0) | (vix_pt > 0.5)).astype(float) * 1.5 + (usdt_c10 < 1.2).astype(float) * 1.0 +
        (us10y_c20 < 12.0).astype(float) * 1.0 + ((oil_c10 < 12.0) | (gold_c10 < 5.0)).astype(float) * 1.0
    )
    intl_score = pd.Series(intl_pts * 10.0).ewm(span=3, adjust=False).mean().values
    intl_stress = (
        (vix_c3 > 18.0) | ((sox_r5 < -4.0) & (hyg_b < -0.6)) |
        ((usdt_c10 > 1.2) & (fz5 < -0.6)) | ((us10y_c20 > 15.0) & (sox_b < -2.0)) |
        ((oil_c10 > 14.0) & (vix > 21.0))
    )

    n = len(df)
    alloc = np.zeros(n); unified_score = np.zeros(n); zone_code = [-1] * n
    trail_line = np.full(n, np.nan); sig_events = []
    state = 0; ratchet = 0; ratchet_days = 0; hold_days = 0; cool_days = 0
    entry_px = peak_px = 0.0; entry_type = ''; prev_alloc = 0.0

    for i in range(n):
        if cool_days > 0:
            cool_days -= 1

        b1_washout = (m10[i] < -8.0) and (bias20[i] < -7.5) and (k9[i] < 26) and (cpos[i] > 0.45 or ret1[i] > -0.005)
        b2_hammer = (bias20[i] < -8.5) and (k9[i] < 22) and (vol_r[i] > 1.18) and (cpos[i] > 0.62) and (body[i] > 0.5)
        b3_green = (bias20[i] < -4.5) and (k9[i] < 22) and (vol_r[i] > 1.15) and (cpos[i] > 0.65) and (ret1[i] > 0.008)
        b4_vix = (bias20[i] < -11.0) and (vix[i] > 32) and (ret1[i] > 0.025) and (cpos[i] > 0.65)
        panic_bottom = (vix_c3[i] < 50.0) and (b1_washout or b2_hammer or b3_green or b4_vix)

        not_overheated = (bias20[i] < 4.2) and (k9[i] < 80)
        not_dumping = (ret1[i] > -0.008) and (fz1[i] > -1.5)
        trend_entry = (cool_days == 0) and (votes[i] >= 5.6) and (c[i] > ma20[i]) and not_overheated and not_dumping

        if state == 0:
            ratchet = 0; ratchet_days = 0
            if panic_bottom:
                state = 1; hold_days = 1; entry_px = peak_px = c[i]; entry_type = 'panic'
                rsn = '13:15即時爆量長下影止跌抄底' if (b2_hammer or b3_green) else ('13:15極端VIX恐慌反轉抄底' if b4_vix else 'T-1融資清洗＋13:15止跌抄底')
                sig_events.append((i, 'BUY', rsn))
            elif trend_entry:
                state = 1; hold_days = 1; entry_px = peak_px = c[i]; entry_type = 'trend'
                sig_events.append((i, 'BUY', '13:15八維國際總經與T-1籌碼共振佈局'))
        else:
            hold_days += 1
            if c[i] > peak_px:
                peak_px = c[i]

            max_pnl = (peak_px / entry_px - 1.0) * 100.0
            dd = (c[i] / peak_px - 1.0) * 100.0
            pnl = (c[i] / entry_px - 1.0) * 100.0
            is_bear_bounce = (entry_type == 'panic') and (c[i] < ma60[i]) and (ma60_s[i] < -0.15)
            eff_dd = 2.5 if (is_bear_bounce and max_pnl >= 6.0) else (5.0 if (intl_stress[i] and fz5[i] < -0.8 and max_pnl >= 8.0) else 6.0)
            stop_px = max(entry_px * 0.938, peak_px * (1.0 - eff_dd / 100.0))
            trail_line[i] = stop_px

            t1_cond = (max_pnl >= 7.0 and dd <= -3.8 and c[i] < ma20[i] and votes[i] < 4.4) or (is_bear_bounce and max_pnl >= 6.0 and c[i] < ma5[i] and dd <= -1.8)
            if t1_cond and ratchet < 1:
                ratchet = 1; ratchet_days = 1
            elif ratchet >= 1:
                ratchet_days += 1
            t2_cond = (ratchet >= 1 and dd <= -4.8 and c[i] < ma20[i] and votes[i] < 3.8) or (ratchet >= 1 and intl_stress[i] and c[i] < ma20[i] and fz5[i] < -0.8)
            if t2_cond and ratchet < 2:
                ratchet = 2

            high_dist = (pnl > 5.0) and (k9[i] > 74) and (
                (fz1[i] < -1.7 and (k9[i] < d9[i] or hyg_b[i] < -0.9 or usdt_c10[i] > 1.0))
                or (pnl > 12.0 and k9[i] > 80 and fz1[i] < -1.4 and hyg_b[i] < -0.8)
                or (k9[i] < d9[i] and vol_r[i] < 0.88 and ret1[i] < -0.015)
                or (k9[i] > 78 and k9[i] < d9[i] and c[i] < ma5[i] and ret1[i] < -0.016 and cpos[i] < 0.25)
            )
            deriv_exit = (pnl > 6.0) and (tx_c5z[i] < -2.4) and (txo_z[i] < -0.8) and (k9[i] < d9[i]) and (c[i] < ma20[i])
            bear_tp = is_bear_bounce and (
                (max_pnl >= 7.0 and dd <= -2.5)
                or (pnl > 5.5 and k9[i] > 60 and k9[i] < d9[i] and (c[i] < ma5[i] or ret1[i] < -0.012 or fz1[i] < -0.8))
            )
            vote_exit = (hold_days >= 5) and (votes[i] <= 1.8) and (c[i] < ma20[i])
            trail_exit = (
                (dd < -eff_dd and c[i] < ma20[i] and votes[i] < 5.0)
                or (pnl < -6.2 and c[i] < ma60[i])
                or (ratchet >= 1 and ratchet_days >= 8 and c[i] < peak_px)
            )

            if deriv_exit:
                state = 0; hold_days = 0; cool_days = 10
                sig_events.append((i, 'SELL', 'T-1外資期權轉空＋13:15破線出場'))
            elif high_dist or bear_tp:
                state = 0; hold_days = 0; cool_days = 10 if high_dist else 5
                sig_events.append((i, 'SELL', '13:15高檔破5日線長黑／反彈獲利了結'))
            elif vote_exit:
                state = 0; hold_days = 0; cool_days = 4
                sig_events.append((i, 'SELL', '13:15國際總經與趨勢轉空出場'))
            elif trail_exit:
                state = 0; hold_days = 0; cool_days = 5
                sig_events.append((i, 'SELL', '13:15跌破移動停利／停損線清倉'))

        if state == 0:
            alloc[i] = 0.0; zone_code[i] = -1
            unified_score[i] = np.clip(6.0 + (votes[i] / 8.0) * 34.0 + (intl_score[i] - 50.0) * 0.08, 5.0, 44.0)
        else:
            if ratchet == 0:
                final_alloc = 1.00 if hold_days == 1 else (min(prev_alloc, 1.00) if prev_alloc > 0 else 1.00)
                zone_code[i] = 2
                unified_score[i] = np.clip(72.0 + (votes[i] / 8.0) * 18.0 + (intl_score[i] / 100.0) * 8.0, 70.0, 98.0)
            elif ratchet == 1:
                final_alloc = np.round(min(prev_alloc if prev_alloc > 0 else 0.50, 0.50) * 20) / 20.0
                zone_code[i] = 3
                unified_score[i] = np.clip(48.0 + final_alloc * 18.0, 48.0, 59.0)
            else:
                final_alloc = np.round(min(prev_alloc if prev_alloc > 0 else 0.25, 0.25) * 20) / 20.0
                zone_code[i] = 3
                unified_score[i] = np.clip(38.0 + final_alloc * 25.0, 38.0, 47.0)
            alloc[i] = final_alloc
        prev_alloc = alloc[i]

    return alloc, unified_score, zone_code, trail_line, sig_events, intl_score, votes


def _align_causal(series_dict, tw_dt, fallback=1.0):
    if not series_dict:
        return np.full(len(tw_dt), fallback, dtype=float)
    s = pd.Series(series_dict, dtype=float)
    s.index = pd.to_datetime(s.index) + pd.Timedelta(days=1)
    u = s.sort_index().reindex(s.index.union(tw_dt).sort_values()).ffill().reindex(tw_dt).bfill()
    return u.values


def run_v17_s1(df_raw, macro_data, step=20):
    a_v15, sc_v15, zc_v15, tl_v15, sigs_v15, intl_score, votes = run_omniquant_v15_live(df_raw)
    c = df_raw['close'].values; ma60 = df_raw['ma60'].values; ma200 = df_raw['ma200'].values
    ma200_s = pd.Series(ma200).pct_change(20).fillna(0.0).values * 100.0
    vol20 = df_raw['vol20'].fillna(18.0).values

    n = len(df_raw)
    bull_mode = np.where(np.isnan(ma200), True, (ma60 > ma200) & (ma200_s > -0.5))
    ma20 = df_raw['ma20'].values
    ma60_s = df_raw['ma60_slope'].fillna(0.0).values
    sz_cta = np.round(np.clip(22.0 / np.maximum(vol20, 1.0), 0.25, 1.0) * 20.0) / 20.0
    v_rec = (c > ma60) & (ma20 > ma60) & (ma60_s > 0.3)
    sz_cta = np.where(v_rec, 1.0, sz_cta)
    a_cta = np.where((c > ma60) & (intl_score >= 50.0), sz_cta, 0.0)

    tw_alloc = np.where(bull_mode, a_v15, a_cta)
    idle = np.clip(1.0 - tw_alloc, 0.0, 1.0)
    rot_idle = np.where(idle >= 0.30, idle, 0.0)

    tw_dt = pd.to_datetime(df_raw['date'])
    fx_usd = _align_causal(macro_data.get('fx'), tw_dt, fallback=32.0)
    tnx = _align_causal(macro_data.get('tnx'), tw_dt, fallback=4.0)
    p_shy = _align_causal(macro_data.get('shy'), tw_dt, fallback=80.0) * fx_usd
    p_ief = _align_causal(macro_data.get('ief'), tw_dt, fallback=95.0) * fx_usd

    fx_ma60 = pd.Series(fx_usd).rolling(60).mean().bfill().values
    fx_chg20 = pd.Series(fx_usd).pct_change(20).fillna(0.0).values * 100.0
    tnx_ma120 = pd.Series(tnx).rolling(120).mean().bfill().values
    ief_r120 = pd.Series(p_ief).pct_change(120).fillna(0.0).values * 100.0
    shy_r120 = pd.Series(p_shy).pct_change(120).fillna(0.0).values * 100.0

    shy_alloc = np.zeros(n); ief_alloc = np.zeros(n); cash_alloc = np.zeros(n)
    idle_days_arr = np.zeros(n, dtype=int)
    cur_split = None; idays = 0; last_fx_desc = ''; last_dur_desc = ''

    for i in range(n):
        if rot_idle[i] > 0:
            idays += 1
            if cur_split is None or idays % step == 1:
                if fx_usd[i] < fx_ma60[i] and fx_chg20[i] < -2.0:
                    w_twd, w_usd = 1.0, 0.0
                    last_fx_desc = '台幣急升（低於季線且20日跌逾2%）→ 防守100%留台幣現金'
                elif fx_usd[i] < fx_ma60[i] and fx_chg20[i] < -0.5:
                    w_twd, w_usd = 0.50, 0.50
                    last_fx_desc = '台幣溫和偏強（低於季線且20日跌逾0.5%）→ 50%現金＋50%美債'
                else:
                    w_twd, w_usd = 0.0, 1.0
                    last_fx_desc = '美元偏強或盤整 → 防守100%配置美債 ETF'

                c_rate = (tnx[i] < tnx_ma120[i])
                c_mom  = (ief_r120[i] > shy_r120[i])
                if c_rate and c_mom:
                    f_ief, f_shy = 0.75, 0.25
                    last_dur_desc = '降息趨勢＋中債動能勝出 → 美債內 75% 中債 / 25% 短債'
                elif c_rate or c_mom:
                    f_ief, f_shy = 0.50, 0.50
                    last_dur_desc = '利率與動能僅一項符合 → 美債內 50% 中債 / 50% 短債'
                else:
                    f_ief, f_shy = 0.0, 1.0
                    last_dur_desc = '殖利率偏高且短債較強 → 美債內 100% 短債'

                cur_split = {'TWD': w_twd, 'SHY': w_usd * f_shy, 'IEF': w_usd * f_ief}
            shy_alloc[i] = rot_idle[i] * cur_split['SHY']
            ief_alloc[i] = rot_idle[i] * cur_split['IEF']
            cash_alloc[i] = np.clip(1.0 - tw_alloc[i] - shy_alloc[i] - ief_alloc[i], 0.0, 1.0)
            idle_days_arr[i] = idays
        else:
            cur_split = None; idays = 0
            cash_alloc[i] = np.clip(1.0 - tw_alloc[i], 0.0, 1.0)

    v15_sig_map = {idx: (st, rsn) for idx, st, rsn in sigs_v15}
    trail_line = np.copy(tl_v15); sig_events = []; in_tw = False
    for i in range(n):
        if not bull_mode[i]:
            trail_line[i] = ma60[i] if tw_alloc[i] > 0 else np.nan
        now_tw = tw_alloc[i] > 0.0
        if now_tw and not in_tw:
            rsn = v15_sig_map[i][1] if (bull_mode[i] and i in v15_sig_map and v15_sig_map[i][0] == 'BUY') else ('多頭引擎恢復' if bull_mode[i] else f'防禦CTA站回季線（倉位{tw_alloc[i]*100:.0f}%）')
            sig_events.append((i, 'BUY', rsn))
            in_tw = True
        elif (not now_tw) and in_tw:
            base = v15_sig_map[i][1] if (bull_mode[i] and i in v15_sig_map and v15_sig_map[i][0] == 'SELL') else '清倉台股'
            sig_events.append((i, 'SELL', f'{base} → 啟動S1動態防守'))
            in_tw = False

    ret_tw = df_raw['ret'].fillna(0.0).values
    ret_shy = np.zeros(n); ret_shy[1:] = (p_shy[1:] / p_shy[:-1] - 1.0) - 0.0005 / 252.0
    ret_ief = np.zeros(n); ret_ief[1:] = (p_ief[1:] / p_ief[:-1] - 1.0) - 0.0030 / 252.0
    ret_csh = np.full(n, 0.015 / 252.0); ret_csh[0] = 0.0
    eq = np.ones(n)
    for i in range(1, n):
        gross = tw_alloc[i-1]*ret_tw[i] + shy_alloc[i-1]*ret_shy[i] + ief_alloc[i-1]*ret_ief[i] + cash_alloc[i-1]*ret_csh[i]
        cost = abs(tw_alloc[i]-tw_alloc[i-1])*0.0015 + abs(shy_alloc[i]-shy_alloc[i-1])*0.0006 + abs(ief_alloc[i]-ief_alloc[i-1])*0.0012
        eq[i] = eq[i-1] * (1.0 + gross - cost)
    bh_eq = np.cumprod(1.0 + ret_tw)

    all_dates = pd.to_datetime(df_raw['date']).dt.strftime('%Y-%m-%d').tolist()
    start_idx = next(i for i, d in enumerate(all_dates) if d >= '2007-01-02')
    dates_20 = all_dates[start_idx:]
    eq_20 = eq[start_idx:] / eq[start_idx]
    bheq_20 = bh_eq[start_idx:] / bh_eq[start_idx]
    sig_20 = [[int(idx - start_idx), 'B' if st == 'BUY' else 'S', rsn] for idx, st, rsn in sig_events if idx >= start_idx]

    last = df_raw.iloc[-1]
    cur_c = float(last['close'])
    cur_tw = round(float(tw_alloc[-1]) * 100.0, 1)
    cur_shy = round(float(shy_alloc[-1]) * 100.0, 1)
    cur_ief = round(float(ief_alloc[-1]) * 100.0, 1)
    cur_cash = round(max(0.0, 100.0 - cur_tw - cur_shy - cur_ief), 1)
    cur_tl = round(float(trail_line[-1]), 0) if not np.isnan(trail_line[-1]) else round(cur_c * 0.94, 0)
    cur_idays = int(idle_days_arr[-1])

    return {
        'model': 'OmniQuant v17-S1',
        'subtitle': '雙引擎台股波段 × S1 動態漸進防守組合',
        'tw_etfs': macro_data.get('tw_etfs', {}),
        's1_state': {
            'step_days': step,
            'idle_days': cur_idays,
            'next_check_in_days': (step - ((cur_idays - 1) % step)) if cur_idays > 0 else 0,
            'usdtwd': round(float(fx_usd[-1]), 3),
            'usdtwd_ma60': round(float(fx_ma60[-1]), 3),
            'usdtwd_chg20_pct': round(float(fx_chg20[-1]), 2),
            'tnx': round(float(tnx[-1]), 3),
            'tnx_ma120': round(float(tnx_ma120[-1]), 3),
            'ief_r120_pct': round(float(ief_r120[-1]), 2),
            'shy_r120_pct': round(float(shy_r120[-1]), 2),
            'fx_desc': last_fx_desc if cur_idays > 0 else '目前台股持股中，未啟動防守組合',
            'dur_desc': last_dur_desc if cur_idays > 0 else '待台股空手時自動判定短中債比例',
        },
        'latest': {
            'date': dates_20[-1],
            'close': round(cur_c, 1),
            'chg_pct': round(float(last['ret']) * 100.0, 2),
            'engine': 'BULL_V15' if bull_mode[-1] else 'DEFENSE_CTA',
            'tw_pct': cur_tw,
            'shy_pct': cur_shy,
            'ief_pct': cur_ief,
            'cash_pct': cur_cash,
            'ma20': round(float(last['ma20']), 1),
            'ma60': round(float(last['ma60']), 1),
            'ma200': round(float(last['ma200']), 1),
            'ma200_slope': round(float(ma200_s[-1]), 2),
            'stop_line': int(round(cur_tl / 50) * 50),
        },
        'series': {
            'd': dates_20,
            'c': [round(float(x), 1) for x in df_raw['close'].values[start_idx:]],
            'inv': [int(round(float(x) * 100)) for x in tw_alloc[start_idx:]],
            'shy': [round(float(x) * 100, 1) for x in shy_alloc[start_idx:]],
            'ief': [round(float(x) * 100, 1) for x in ief_alloc[start_idx:]],
            'csh': [round(float(x) * 100, 1) for x in cash_alloc[start_idx:]],
            'eq': [round(float(x), 4) for x in eq_20],
            'bheq': [round(float(x), 4) for x in bheq_20],
        },
        'signals': sig_20,
    }


def main():
    seed = update_seed_with_latest()
    df = engineer_features(seed)
    macro_data = fetch_s1_macro_and_tw_etfs()
    bundle = run_v17_s1(df, macro_data, step=20)

    with open(TEMPLATE_HTML, 'r', encoding='utf-8') as f:
        tpl = f.read()

    latest_date = bundle['latest']['date']
    html = tpl.replace('__OMNIQUANT_DATA_JSON__', json.dumps(bundle, ensure_ascii=False))
    # Update date input max attribute dynamically to latest trading date
    html = html.replace('max="2026-12-24"', f'max="{latest_date}"')
    html = html.replace('data-end="2026-12-24"', f'data-end="{latest_date}"')
    html = html.replace('value="2026-12-24"', f'value="{latest_date}"')

    with open(OUT_HTML, 'w', encoding='utf-8') as f:
        f.write(html)

    ret20 = (bundle['series']['eq'][-1] - 1.0) * 100.0
    print(f"Generated {OUT_HTML} ({len(html)/1024:.1f} KB) | Latest: {latest_date} | 20Y Ret: {ret20:+.1f}% | Signal: TW {bundle['latest']['tw_pct']}% / 00865B {bundle['latest']['shy_pct']}% / 00695B {bundle['latest']['ief_pct']}% / Cash {bundle['latest']['cash_pct']}%")


if __name__ == '__main__':
    main()
