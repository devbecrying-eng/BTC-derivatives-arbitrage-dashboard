
"""
BTC Arbitrage Dashboard (Local)
- Tracks BTC spot + multiple token "derivatives" (alts/memes) by contract address
- Builds live time-series locally (polling) and computes divergence vs BTC
- Outputs best current divergence + suggested pair-trade style long/short setups

Data sources (public, no keys):
- BTC: Binance REST (klines + 24h ticker)
- Tokens: DexScreener token endpoint

Run:
  pip install -r requirements.txt
  streamlit run btc_dashboard.py
"""

from __future__ import annotations

import time
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from collections import deque
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import altair as alt
import requests
import streamlit as st

# ── CONFIG ────────────────────────────────────────────────────────────────────
BINANCE_REST = "https://api.binance.com/api/v3"
BTC_SYMBOL = "BTCUSDT"

# Add/remove tokens here.
# You can provide multiple candidate identifiers for a token (the app will use the first that works).
TOKENS = [
    {"symbol": "PUMP",     "ids": ["pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"]},
    {"symbol": "FARTCOIN", "ids": ["9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump"]},
    {"symbol": "GIGGLE",   "ids": ["0x20d6015660b3fe52e6690a889b5c51f69902ce0e"]},
    {"symbol": "MET",      "ids": ["METvsvVRapdj9cFLzq4Tr43xK4tAjQfwX76z3n6mWQL"]},
    {"symbol": "SUI",      "ids": ["0x2::sui::SUI", "0xd004382031ab318bb8395bb6e5758227f4999850d7345bc11105dc2728ae1288"]},
    {"symbol": "MON",      "ids": ["0xc555d625828c4527d477e595ff1dd5801b4a600e"]},
]

# Poll cadence (seconds)
TOKEN_POLL_SEC = 20
BTC_POLL_SEC = 10

# How much live history to keep in memory (minutes)
HISTORY_MINUTES = 240  # 4 hours

# Divergence thresholds for "arb" ranking (in %)
WEAK = 3
MODERATE = 6
STRONG = 10

# ── PAGE CONFIG ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="BTC · Arbitrage Dashboard",
    page_icon="₿",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── CSS (dark glass) ──────────────────────────────────────────────────────────
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Sora:wght@300;400;500;600;700&family=Space+Grotesk:wght@300;400;500;600;700&display=swap');

html, body, .stApp {
    background: #07070f !important;
    font-family: 'Space Grotesk', sans-serif !important;
    color: #fff;
}
.stApp::before {
    content: '';
    position: fixed; inset: 0;
    background:
        radial-gradient(ellipse 55% 55% at 10% 45%, rgba(124,58,237,0.18) 0%, transparent 65%),
        radial-gradient(ellipse 45% 45% at 88% 65%, rgba(168,85,247,0.12) 0%, transparent 60%),
        radial-gradient(ellipse 35% 40% at 52% 5%,  rgba(192,132,252,0.07) 0%, transparent 55%);
    pointer-events: none; z-index: 0;
    animation: ambientDrift 18s ease-in-out infinite alternate;
}
@keyframes ambientDrift { 0%{opacity:.85} 100%{opacity:1.15} }

#MainMenu, footer, header { visibility: hidden !important; }
.block-container {
    padding: 1.4rem 1.6rem 2rem !important;
    max-width: 100% !important;
    position: relative; z-index: 1;
}

/* Glass card */
.glass-card {
    background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 22px;
    position: relative; overflow: hidden;
    padding: 18px 20px; margin-bottom: 12px;
}
.glass-card::before {
    content: ''; position: absolute; inset: 0; border-radius: inherit;
    background: linear-gradient(145deg, rgba(255,255,255,0.05) 0%, transparent 45%, rgba(168,85,247,0.03) 100%);
    pointer-events: none;
}
.glass-card::after {
    content: ''; position: absolute; top:0; left:0; right:0; height:1px;
    background: linear-gradient(90deg, transparent, rgba(255,255,255,0.12) 30%, rgba(192,132,252,0.25) 60%, transparent);
}

/* Header */
.header-row { display:flex; align-items:center; justify-content:space-between; gap:14px; }
.btc-orb {
    width:46px; height:46px; border-radius:50%;
    background: radial-gradient(circle at 32% 28%, rgba(255,255,255,0.25) 0%, rgba(192,132,252,0.55) 40%, rgba(109,40,217,0.72) 100%);
    border: 1px solid rgba(255,255,255,0.2);
    box-shadow: 0 0 0 6px rgba(168,85,247,0.1), 0 0 26px rgba(168,85,247,0.4), inset 0 1px 0 rgba(255,255,255,0.3);
    display:flex; align-items:center; justify-content:center;
    font-size:20px; font-weight:700; color:rgba(255,255,255,0.95);
    animation: orbBreath 5s ease-in-out infinite; flex-shrink:0;
}
@keyframes orbBreath {
    0%,100%{box-shadow:0 0 0 6px rgba(168,85,247,0.1),0 0 26px rgba(168,85,247,0.4),inset 0 1px 0 rgba(255,255,255,0.3)}
    50%    {box-shadow:0 0 0 9px rgba(168,85,247,0.14),0 0 40px rgba(168,85,247,0.55),inset 0 1px 0 rgba(255,255,255,0.3)}
}
.live-pill {
    display:inline-flex; align-items:center; gap:7px;
    padding:6px 14px; border-radius:100px;
    background:rgba(168,85,247,0.1); border:1px solid rgba(168,85,247,0.24);
    font-size:11px; font-weight:600; color:#c084fc; letter-spacing:1px; text-transform:uppercase;
}
.live-dot {
    width:7px; height:7px; border-radius:50%;
    background:#c084fc; box-shadow:0 0 0 4px rgba(192,132,252,0.16);
    animation: pulse 1.2s infinite;
}
@keyframes pulse { 0%{transform:scale(0.9);opacity:.7} 50%{transform:scale(1.15);opacity:1} 100%{transform:scale(0.9);opacity:.7} }

.kpi-grid { display:grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap:10px; margin-top:10px; }
.kpi {
    background: rgba(255,255,255,0.03);
    border: 1px solid rgba(255,255,255,0.07);
    border-radius: 16px;
    padding: 12px 12px;
}
.kpi .label { font-size:11px; color: rgba(255,255,255,0.45); letter-spacing: .6px; text-transform:uppercase; }
.kpi .value { font-size:18px; font-weight:700; margin-top:4px; }
.kpi .sub   { font-size:11px; color: rgba(255,255,255,0.40); margin-top:4px; }

.badge {
  display:inline-flex; align-items:center; gap:8px;
  border:1px solid rgba(255,255,255,0.10);
  background:rgba(255,255,255,0.03);
  padding:6px 10px; border-radius:999px; font-size:12px;
}
.badge b { color: rgba(255,255,255,0.92); }
.mini { font-size:12px; color: rgba(255,255,255,0.50); line-height: 1.3; }
hr.soft { border:0; height:1px; background: rgba(255,255,255,0.06); margin: 10px 0; }
</style>
""",
    unsafe_allow_html=True,
)

# ── INDICATORS ────────────────────────────────────────────────────────────────
def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()

def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = (delta.where(delta > 0, 0)).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(period).mean()
    rs = gain / (loss.replace(0, np.nan))
    out = 100 - (100 / (1 + rs))
    return out.fillna(50)

def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> Tuple[pd.Series, pd.Series, pd.Series]:
    m_fast = ema(close, fast)
    m_slow = ema(close, slow)
    line = m_fast - m_slow
    sig = ema(line, signal)
    hist = line - sig
    return line, sig, hist

def pct_change(a: float, b: float) -> float:
    if a == 0:
        return 0.0
    return (b - a) / a * 100.0

def fmt_money(x: float) -> str:
    if x >= 1_000_000_000:
        return f"${x/1_000_000_000:.2f}B"
    if x >= 1_000_000:
        return f"${x/1_000_000:.2f}M"
    if x >= 1_000:
        return f"${x/1_000:.2f}K"
    return f"${x:,.2f}"

def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))

# ── DATA FETCHERS ─────────────────────────────────────────────────────────────
@st.cache_data(ttl=10)
def fetch_btc_ticker() -> dict:
    try:
        r = requests.get(f"{BINANCE_REST}/ticker/24hr", params={"symbol": BTC_SYMBOL}, timeout=8)
        r.raise_for_status()
        return r.json()
    except Exception:
        return {}

@st.cache_data(ttl=20)
def fetch_btc_klines(interval: str = "1m", limit: int = 240) -> pd.DataFrame:
    try:
        r = requests.get(
            f"{BINANCE_REST}/klines",
            params={"symbol": BTC_SYMBOL, "interval": interval, "limit": limit},
            timeout=10,
        )
        r.raise_for_status()
        rows = []
        for k in r.json():
            rows.append(
                {
                    "time": pd.to_datetime(k[0], unit="ms"),
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
            )
        return pd.DataFrame(rows)
    except Exception:
        return pd.DataFrame()

def dexscreener_token(token_id: str) -> Optional[dict]:
    try:
        r = requests.get(f"https://api.dexscreener.com/latest/dex/tokens/{token_id}", timeout=12)
        if r.status_code != 200:
            return None
        data = r.json()
        pairs = data.get("pairs") or []
        if not pairs:
            return None
        # choose the most liquid pair if possible
        pairs_sorted = sorted(
            pairs,
            key=lambda p: float((p.get("liquidity") or {}).get("usd", 0) or 0),
            reverse=True,
        )
        return pairs_sorted[0]
    except Exception:
        return None

# ── LIVE STORE ────────────────────────────────────────────────────────────────
@dataclass
class LivePoint:
    t: datetime
    price: float
    vol: float = 0.0  # optional

class MultiLiveStore:
    """
    Keeps rolling in-memory price series for BTC + tokens.
    Uses background polling threads (safe enough for a local Streamlit app).
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.btc: deque[LivePoint] = deque()
        self.tokens: Dict[str, deque[LivePoint]] = {t["symbol"]: deque() for t in TOKENS}
        self.token_meta: Dict[str, dict] = {t["symbol"]: {} for t in TOKENS}
        self.btc_meta: dict = {}
        self._stop = threading.Event()
        self._started = False

    def start(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._btc_loop, daemon=True).start()
        threading.Thread(target=self._token_loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    def _trim(self, series: deque[LivePoint]):
        cutoff = datetime.utcnow() - timedelta(minutes=HISTORY_MINUTES)
        while series and series[0].t < cutoff:
            series.popleft()

    def _btc_loop(self):
        while not self._stop.is_set():
            try:
                df = fetch_btc_klines("1m", limit=min(HISTORY_MINUTES, 500))
                if not df.empty:
                    last = df.iloc[-1]
                    # approximate minute volume from candle
                    pt = LivePoint(t=last["time"].to_pydatetime(), price=float(last["close"]), vol=float(last["volume"]))
                    with self.lock:
                        self.btc.append(pt)
                        self._trim(self.btc)
                self.btc_meta = fetch_btc_ticker() or {}
            except Exception:
                pass
            time.sleep(BTC_POLL_SEC)

    def _token_loop(self):
        while not self._stop.is_set():
            for token in TOKENS:
                sym = token["symbol"]
                pair = None
                used_id = None
                for token_id in token["ids"]:
                    pair = dexscreener_token(token_id)
                    if pair:
                        used_id = token_id
                        break
                if not pair:
                    continue
                try:
                    price = float(pair.get("priceUsd") or 0)
                    if price <= 0:
                        continue
                    vol = float((pair.get("volume") or {}).get("h24", 0) or 0)
                    now = datetime.utcnow()
                    pt = LivePoint(t=now, price=price, vol=vol)
                    with self.lock:
                        self.tokens[sym].append(pt)
                        self._trim(self.tokens[sym])
                        self.token_meta[sym] = {
                            "id": used_id,
                            "pair": pair.get("pairAddress"),
                            "chain": pair.get("chainId"),
                            "dex": pair.get("dexId"),
                            "liquidity_usd": float((pair.get("liquidity") or {}).get("usd", 0) or 0),
                            "fdv": float(pair.get("fdv") or 0),
                            "mcap": float(pair.get("marketCap") or 0),
                            "price_change": pair.get("priceChange") or {},
                            "volume": pair.get("volume") or {},
                            "txns": pair.get("txns") or {},
                            "url": pair.get("url") or "",
                        }
                except Exception:
                    continue
                time.sleep(0.25)
            time.sleep(TOKEN_POLL_SEC)

    def snapshot(self) -> Tuple[pd.DataFrame, Dict[str, pd.DataFrame], dict, Dict[str, dict]]:
        with self.lock:
            btc_df = pd.DataFrame([{"time": p.t, "price": p.price, "vol": p.vol} for p in list(self.btc)])
            tok_dfs = {
                sym: pd.DataFrame([{"time": p.t, "price": p.price, "vol": p.vol} for p in list(series)])
                for sym, series in self.tokens.items()
            }
            return btc_df, tok_dfs, dict(self.btc_meta), {k: dict(v) for k, v in self.token_meta.items()}

# ── ANALYSIS ─────────────────────────────────────────────────────────────────
@dataclass
class SignalPack:
    trend: str
    momentum: str
    volume: str
    bias: str
    confidence: int
    key_levels: List[float]

def compute_key_levels(close: pd.Series, n: int = 120) -> List[float]:
    """Very simple pivots from recent swing highs/lows."""
    if close.empty:
        return []
    s = close.tail(n)
    # pivots: local max/min
    vals = s.values
    pivots = []
    for i in range(2, len(vals)-2):
        if vals[i] > vals[i-1] and vals[i] > vals[i+1] and vals[i] > vals[i-2] and vals[i] > vals[i+2]:
            pivots.append(vals[i])
        if vals[i] < vals[i-1] and vals[i] < vals[i+1] and vals[i] < vals[i-2] and vals[i] < vals[i+2]:
            pivots.append(vals[i])
    if not pivots:
        # fallback: quartiles
        pivots = [float(np.quantile(s, q)) for q in (0.25, 0.5, 0.75)]
    # cluster nearby levels
    pivots = sorted(pivots)
    clustered = []
    for v in pivots:
        if not clustered or abs(v - clustered[-1]) / max(1e-9, clustered[-1]) > 0.0025:
            clustered.append(float(v))
    # return up to 6 nearest levels around last
    last = float(s.iloc[-1])
    clustered.sort(key=lambda x: abs(x - last))
    return sorted(clustered[:6])

def signals_from_series(df: pd.DataFrame, is_btc: bool = False) -> SignalPack:
    if df.empty or len(df) < 30:
        return SignalPack("—", "—", "—", "WAIT", 0, [])

    close = df["price"].astype(float)
    e_fast = ema(close, 21)
    e_slow = ema(close, 55)
    r = rsi(close, 14)
    _, _, hist = macd(close)

    trend = "BULL" if e_fast.iloc[-1] > e_slow.iloc[-1] else "BEAR"
    slope = e_fast.diff().tail(10).mean()
    trend = "BULL" if trend == "BULL" and slope > 0 else ("BEAR" if trend == "BEAR" and slope < 0 else "SIDE")

    mom = "UP" if (r.iloc[-1] > 55 and hist.iloc[-1] > 0) else ("DOWN" if (r.iloc[-1] < 45 and hist.iloc[-1] < 0) else "NEUTRAL")

    vol_sig = "—"
    if is_btc and "vol" in df.columns:
        v = df["vol"].astype(float).fillna(0)
        v_ma = v.rolling(30).mean()
        if len(v_ma) and not np.isnan(v_ma.iloc[-1]) and v_ma.iloc[-1] > 0:
            ratio = v.iloc[-1] / v_ma.iloc[-1]
            vol_sig = "SPIKE" if ratio > 1.6 else ("HEAVY" if ratio > 1.15 else ("LIGHT" if ratio < 0.85 else "NORMAL"))
        else:
            vol_sig = "NORMAL"

    # bias score
    score = 0
    score += 2 if trend == "BULL" else (-2 if trend == "BEAR" else 0)
    score += 2 if mom == "UP" else (-2 if mom == "DOWN" else 0)
    score += 1 if vol_sig in ("SPIKE", "HEAVY") else 0

    bias = "LONG" if score >= 3 else ("SHORT" if score <= -3 else "NEUTRAL")
    conf = int(clamp(abs(score) / 5 * 100, 0, 100))

    levels = compute_key_levels(close)

    return SignalPack(
        trend=f"{trend} (EMA21/55)",
        momentum=f"{mom} (RSI/MACD)",
        volume=(vol_sig if is_btc else "DEX VOL"),
        bias=bias,
        confidence=conf,
        key_levels=levels,
    )

def divergence_series(btc_df: pd.DataFrame, tok_df: pd.DataFrame) -> pd.DataFrame:
    """Return token return minus BTC return over the overlapping window."""
    if btc_df.empty or tok_df.empty:
        return pd.DataFrame()
    a = btc_df[["time", "price"]].dropna().copy()
    b = tok_df[["time", "price"]].dropna().copy()

    # Align by nearest time (asof merge)
    a = a.sort_values("time")
    b = b.sort_values("time")
    merged = pd.merge_asof(b, a, on="time", direction="nearest", tolerance=pd.Timedelta("90s"), suffixes=("_tok", "_btc"))
    merged = merged.dropna()
    if merged.empty:
        return pd.DataFrame()

    b0 = float(merged["price_btc"].iloc[0])
    t0 = float(merged["price_tok"].iloc[0])
    merged["ret_btc"] = (merged["price_btc"] / b0 - 1) * 100
    merged["ret_tok"] = (merged["price_tok"] / t0 - 1) * 100
    merged["div"] = merged["ret_tok"] - merged["ret_btc"]
    return merged[["time", "ret_btc", "ret_tok", "div"]]

def rank_opportunities(btc_df: pd.DataFrame, tok_dfs: Dict[str, pd.DataFrame], token_meta: Dict[str, dict]) -> List[dict]:
    out = []
    for sym, tdf in tok_dfs.items():
        div_df = divergence_series(btc_df, tdf)
        if div_df.empty or len(div_df) < 10:
            continue
        div = float(div_df["div"].iloc[-1])
        abs_div = abs(div)

        # liquidity filter (avoid obvious junk signals)
        liq = float((token_meta.get(sym) or {}).get("liquidity_usd", 0) or 0)
        if liq > 0 and liq < 5_000:  # very low liquidity
            continue

        if abs_div >= STRONG:
            strength = "STRONG"
            score = 100
        elif abs_div >= MODERATE:
            strength = "MODERATE"
            score = 75
        elif abs_div >= WEAK:
            strength = "WEAK"
            score = 50
        else:
            strength = "NEUTRAL"
            score = 0

        # Suggested legs (pair trade style)
        # Positive div => token outperformed BTC => mean reversion suggests SHORT token / LONG BTC
        # Negative div => token underperformed BTC => mean reversion suggests LONG token / SHORT BTC
        if score > 0:
            if div > 0:
                setup = f"SHORT {sym} / LONG BTC"
                rationale = "Token is rich vs BTC (divergence +)."
            else:
                setup = f"LONG {sym} / SHORT BTC"
                rationale = "Token is cheap vs BTC (divergence −)."
        else:
            setup = "MONITOR"
            rationale = "No meaningful divergence."

        out.append({
            "symbol": sym,
            "div": div,
            "abs_div": abs_div,
            "strength": strength,
            "score": score,
            "setup": setup,
            "rationale": rationale,
            "liquidity_usd": liq,
        })

    out.sort(key=lambda x: (x["score"], x["abs_div"]), reverse=True)
    return out

# ── CHARTS ────────────────────────────────────────────────────────────────────
def build_main_chart(
    btc_df: pd.DataFrame,
    tok_dfs: Dict[str, pd.DataFrame],
    view: str = "Percent Change (All)",
) -> alt.Chart:
    # Returns an Altair line chart.
    # Views:
    #   - Percent Change (All): % change from start of visible window for BTC + tokens
    #   - Spread vs BTC (All): divergence series per token (token % change - BTC % change)

    empty = alt.Chart(pd.DataFrame({"time": [], "value": [], "series": []})).mark_line().properties(height=520)

    if btc_df.empty:
        return empty

    b = btc_df.dropna().sort_values("time")
    if len(b) < 5:
        return empty

    rows = []
    if view.startswith("Percent"):
        b0 = float(b["price"].iloc[0])
        for t, p in zip(b["time"], b["price"]):
            rows.append({"time": t, "value": (float(p) / b0 - 1.0) * 100.0, "series": "BTC"})
        for sym, tdf in tok_dfs.items():
            if tdf is None or tdf.empty:
                continue
            tdf2 = tdf.dropna().sort_values("time")
            if len(tdf2) < 5:
                continue
            t0 = float(tdf2["price"].iloc[0])
            for t, p in zip(tdf2["time"], tdf2["price"]):
                rows.append({"time": t, "value": (float(p) / t0 - 1.0) * 100.0, "series": sym})
        y_title = "% change (from start of window)"
    else:
        for sym, tdf in tok_dfs.items():
            if tdf is None or tdf.empty:
                continue
            div_df = divergence_series(b, tdf)
            if div_df.empty or len(div_df) < 10:
                continue
            for t, v in zip(div_df["time"], div_df["div"]):
                rows.append({"time": t, "value": float(v), "series": f"{sym} − BTC"})
        y_title = "Return spread vs BTC (%)"

    df = pd.DataFrame(rows)
    if df.empty:
        return empty

    base = (
        alt.Chart(df)
        .mark_line(interpolate="monotone", strokeWidth=2)
        .encode(
            x=alt.X("time:T", title=None),
            y=alt.Y("value:Q", title=y_title),
            color=alt.Color("series:N", legend=alt.Legend(orient="top", title=None)),
            tooltip=[
                alt.Tooltip("time:T", title="Time"),
                alt.Tooltip("series:N", title="Series"),
                alt.Tooltip("value:Q", title=y_title, format=".2f"),
            ],
        )
        .properties(height=520)
    )

    def _apply_config(chart):
        return (
            chart.configure_view(strokeOpacity=0)
            .configure_axis(
                grid=True,
                gridOpacity=0.10,
                labelColor="rgba(255,255,255,0.35)",
                titleColor="rgba(255,255,255,0.55)",
                tickColor="rgba(255,255,255,0.10)",
            )
            .configure_legend(
                labelColor="rgba(255,255,255,0.55)",
                titleColor="rgba(255,255,255,0.55)",
            )
        )

    if not view.startswith("Percent"):
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(strokeDash=[4, 4], color="rgba(255,255,255,0.3)").encode(y="y:Q")
        return _apply_config((base + zero).properties(height=520))

    return _apply_config(base)

    if view == "Normalized Prices":
        # Normalize to first point
        b = btc_df.dropna().sort_values("time")
        b0 = float(b["price"].iloc[0])
        fig.add_trace(go.Scatter(
            x=b["time"], y=(b["price"]/b0 - 1)*100,
            name="BTC",
            mode="lines",
            line=dict(width=2, color="rgba(192,132,252,0.95)"),
        ))
        for sym, tdf in tok_dfs.items():
            if tdf.empty:
                continue
            t = tdf.dropna().sort_values("time")
            if len(t) < 5:
                continue
            t0 = float(t["price"].iloc[0])
            fig.add_trace(go.Scatter(
                x=t["time"], y=(t["price"]/t0 - 1)*100,
                name=sym,
                mode="lines",
                line=dict(width=1.5),
                opacity=0.85,
            ))
        fig.update_yaxes(title_text="% change (from start of window)")
    else:
        # Divergence vs BTC per token
        b = btc_df.dropna().sort_values("time")
        for sym, tdf in tok_dfs.items():
            div_df = divergence_series(b, tdf)
            if div_df.empty or len(div_df) < 10:
                continue
            fig.add_trace(go.Scatter(
                x=div_df["time"], y=div_df["div"],
                name=f"{sym} − BTC",
                mode="lines",
                line=dict(width=2),
            ))
        fig.add_hline(y=0, line=dict(color="rgba(255,255,255,0.14)", dash="dot"))
        fig.update_yaxes(title_text="Divergence (% return spread)")

    return fig

# ── HELPERS ───────────────────────────────────────────────────────────────────
def build_token_setup(sym: str, tdf: pd.DataFrame, btc_df: pd.DataFrame,
                      btc_sig: SignalPack, token_meta: dict) -> dict:
    """Return a dict with all display data for a single token's signal card."""
    tok_sig = signals_from_series(tdf, is_btc=False)
    div_now = None
    div_df = divergence_series(btc_df, tdf)
    if not div_df.empty:
        div_now = float(div_df["div"].iloc[-1])

    setup_lines = []
    alert_level = "none"  # none | watch | signal | strong
    if div_now is None:
        setup_lines.append("Need more live data (wait ~1–2 min).")
    else:
        abs_div = abs(div_now)
        if abs_div >= STRONG:
            alert_level = "strong"
            if div_now < 0 and btc_sig.bias == "LONG":
                setup_lines.append(f"🔥 Mean reversion: LONG {sym} (lagging badly) · optional hedge SHORT BTC.")
            elif div_now > 0 and btc_sig.bias == "SHORT":
                setup_lines.append(f"🔥 Mean reversion: SHORT {sym} (very rich vs BTC) · optional hedge LONG BTC.")
            else:
                setup_lines.append(f"🔥 Pair trade: {('LONG '+sym+' / SHORT BTC') if div_now<0 else ('SHORT '+sym+' / LONG BTC')}")
        elif abs_div >= MODERATE:
            alert_level = "signal"
            if div_now < 0 and btc_sig.bias == "LONG":
                setup_lines.append(f"⚡ Mean reversion: LONG {sym} · hedge SHORT BTC if you want neutrality.")
            elif div_now > 0 and btc_sig.bias == "SHORT":
                setup_lines.append(f"⚡ Mean reversion: SHORT {sym} · hedge LONG BTC if you want neutrality.")
            else:
                setup_lines.append(f"⚡ Pair trade: {('LONG '+sym+' / SHORT BTC') if div_now<0 else ('SHORT '+sym+' / LONG BTC')}")
        elif abs_div >= WEAK:
            alert_level = "watch"
            setup_lines.append(f"👀 Divergence building — momentum/trend trade only.")
        else:
            setup_lines.append("Divergence small — monitor only.")

        if tok_sig.bias in ("LONG", "SHORT") and tok_sig.confidence >= 60:
            setup_lines.append(f"Directional overlay: <b>{tok_sig.bias}</b> ({tok_sig.confidence}% confidence).")
        else:
            setup_lines.append("Directional overlay: NEUTRAL (wait for alignment).")

    meta = token_meta.get(sym, {})
    pc = meta.get("price_change") or {}
    vol = meta.get("volume") or {}

    return {
        "sym": sym,
        "tok_sig": tok_sig,
        "div_now": div_now,
        "setup_lines": setup_lines,
        "alert_level": alert_level,
        "meta": meta,
        "pc": pc,
        "vol": vol,
    }


def render_token_card(d: dict):
    """Render one token's signal card with animations based on alert level."""
    sym = d["sym"]
    tok_sig = d["tok_sig"]
    div_now = d["div_now"]
    setup_lines = d["setup_lines"]
    alert_level = d["alert_level"]
    meta = d["meta"]
    pc = d["pc"]
    vol = d["vol"]

    # Alert-level colours + animation classes
    alert_styles = {
        "none":   ("rgba(255,255,255,0.04)", "rgba(255,255,255,0.08)", ""),
        "watch":  ("rgba(250,204,21,0.06)",  "rgba(250,204,21,0.20)",  "card-watch"),
        "signal": ("rgba(168,85,247,0.10)",  "rgba(168,85,247,0.35)",  "card-signal"),
        "strong": ("rgba(251,113,133,0.12)", "rgba(251,113,133,0.45)", "card-strong"),
    }
    bg, border, anim_class = alert_styles.get(alert_level, alert_styles["none"])

    bias_color = {
        "LONG": "#34d399", "SHORT": "#fb7185", "NEUTRAL": "rgba(255,255,255,0.55)", "WAIT": "rgba(255,255,255,0.3)"
    }.get(tok_sig.bias, "rgba(255,255,255,0.55)")

    div_str = f"{div_now:+.2f}%" if div_now is not None else "—"
    div_color = "#34d399" if (div_now or 0) >= 0 else "#fb7185"
    ch24 = float(pc.get("h24", 0) or 0)
    ch24_color = "#34d399" if ch24 >= 0 else "#fb7185"
    liq = float(meta.get("liquidity_usd", 0) or 0)
    vol24 = float(vol.get("h24", 0) or 0)
    setup_html = "<br>".join(setup_lines)

    # Alert banner
    alert_banners = {
        "watch":  '<div class="alert-banner watch-banner">👀 WATCHING — divergence building</div>',
        "signal": '<div class="alert-banner signal-banner">⚡ SIGNAL ACTIVE — trade setup ready</div>',
        "strong": '<div class="alert-banner strong-banner">🔥 STRONG SIGNAL — high divergence detected!</div>',
    }
    banner_html = alert_banners.get(alert_level, "")

    st.markdown(
        f"""
<div class="glass-card token-card {anim_class}" style="background:{bg}; border-color:{border};">
  {banner_html}
  <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
    <div style="font-size:15px; font-weight:700; letter-spacing:.5px;">{sym}</div>
    <div style="font-size:12px; font-weight:600; color:{bias_color}; background:rgba(0,0,0,0.25); padding:3px 10px; border-radius:999px; border:1px solid {bias_color}33;">{tok_sig.bias}</div>
  </div>
  <div class="kpi-grid">
    <div class="kpi">
      <div class="label">Div vs BTC</div>
      <div class="value" style="color:{div_color};">{div_str}</div>
      <div class="sub">live window</div>
    </div>
    <div class="kpi">
      <div class="label">24h Change</div>
      <div class="value" style="color:{ch24_color};">{ch24:+.2f}%</div>
      <div class="sub">DexScreener</div>
    </div>
    <div class="kpi">
      <div class="label">Liquidity</div>
      <div class="value">{fmt_money(liq)}</div>
      <div class="sub">{meta.get("chain","—")} · {meta.get("dex","—")}</div>
    </div>
    <div class="kpi">
      <div class="label">24h Volume</div>
      <div class="value">{fmt_money(vol24)}</div>
      <div class="sub">DexScreener</div>
    </div>
  </div>
  <hr class="soft">
  <div class="mini"><b>Trend:</b> {tok_sig.trend} &nbsp;·&nbsp; <b>Momentum:</b> {tok_sig.momentum}</div>
  <div class="mini" style="margin-top:8px; line-height:1.6;">{setup_html}</div>
</div>
""",
        unsafe_allow_html=True,
    )


# ── STREAMLIT APP ─────────────────────────────────────────────────────────────
def ensure_store() -> MultiLiveStore:
    if "store" not in st.session_state:
        st.session_state["store"] = MultiLiveStore()
        st.session_state["store"].start()
    return st.session_state["store"]

store = ensure_store()
btc_df, tok_dfs, btc_meta, token_meta = store.snapshot()

# Compute signals once
btc_sig = signals_from_series(btc_df, is_btc=True)
opps = rank_opportunities(btc_df, tok_dfs, token_meta)

# Count active signals for chart annotation
active_signals = {o["symbol"]: o for o in opps if o["score"] > 0}
has_strong = any(o["strength"] == "STRONG" for o in opps)
has_signal = any(o["strength"] in ("STRONG", "MODERATE") for o in opps)

# Extra CSS for animated token cards
st.markdown("""
<style>
.token-card { transition: border-color 0.4s ease, background 0.4s ease; }

/* Watch: subtle gold pulse */
.card-watch {
    animation: watchPulse 3s ease-in-out infinite;
}
@keyframes watchPulse {
    0%,100% { box-shadow: 0 0 0 0 rgba(250,204,21,0); }
    50%      { box-shadow: 0 0 18px 4px rgba(250,204,21,0.18); }
}

/* Signal: purple glow */
.card-signal {
    animation: signalPulse 1.8s ease-in-out infinite;
}
@keyframes signalPulse {
    0%,100% { box-shadow: 0 0 0 0 rgba(168,85,247,0); }
    50%      { box-shadow: 0 0 24px 6px rgba(168,85,247,0.30); }
}

/* Strong: red urgent flash */
.card-strong {
    animation: strongFlash 0.9s ease-in-out infinite;
}
@keyframes strongFlash {
    0%,100% { box-shadow: 0 0 0 0 rgba(251,113,133,0); border-color: rgba(251,113,133,0.45); }
    50%      { box-shadow: 0 0 32px 8px rgba(251,113,133,0.40); border-color: rgba(251,113,133,0.80); }
}

/* Alert banners */
.alert-banner {
    font-size: 11px; font-weight: 700; letter-spacing: .8px; text-transform: uppercase;
    padding: 5px 12px; border-radius: 8px; margin-bottom: 10px;
    display: inline-block;
}
.watch-banner  { background: rgba(250,204,21,0.12); color: #fde68a; border: 1px solid rgba(250,204,21,0.3); }
.signal-banner { background: rgba(168,85,247,0.15); color: #d8b4fe; border: 1px solid rgba(168,85,247,0.4);
    animation: bannerBlink 1.8s ease-in-out infinite; }
.strong-banner { background: rgba(251,113,133,0.18); color: #fda4af; border: 1px solid rgba(251,113,133,0.5);
    animation: bannerBlink 0.9s ease-in-out infinite; }
@keyframes bannerBlink {
    0%,100% { opacity:1; } 50% { opacity:0.6; }
}

/* Chart signal overlay dot animation */
.chart-signal-dot {
    width: 10px; height: 10px; border-radius: 50%;
    background: #c084fc;
    animation: dotRing 1.5s ease-out infinite;
    display: inline-block; margin-right: 6px;
}
@keyframes dotRing {
    0%   { box-shadow: 0 0 0 0 rgba(192,132,252,0.7); }
    70%  { box-shadow: 0 0 0 10px rgba(192,132,252,0); }
    100% { box-shadow: 0 0 0 0 rgba(192,132,252,0); }
}

/* Market map table styling */
.signal-row-strong { background: rgba(251,113,133,0.08) !important; }
.signal-row-signal { background: rgba(168,85,247,0.08) !important; }
</style>
""", unsafe_allow_html=True)

# Layout
left, right = st.columns([1.65, 1], gap="large")

with left:
    # Header card
    last_btc = float(btc_df["price"].iloc[-1]) if not btc_df.empty else 0.0
    ch24 = float(btc_meta.get("priceChangePercent", 0) or 0)
    vol24 = float(btc_meta.get("quoteVolume", 0) or 0)

    st.markdown(
        f"""
<div class="glass-card">
  <div class="header-row">
    <div style="display:flex; gap:14px; align-items:center;">
      <div class="btc-orb">₿</div>
      <div>
        <div style="font-size:12px; color:rgba(255,255,255,0.48); letter-spacing:1px; text-transform:uppercase;">BTC / USDT</div>
        <div style="font-size:34px; font-weight:800; margin-top:2px;">{fmt_money(last_btc)}</div>
        <div class="mini" style="margin-top:4px;">24h: <b style="color: {'#34d399' if ch24>=0 else '#fb7185'};">{ch24:+.2f}%</b> · Vol: {fmt_money(vol24)}</div>
      </div>
    </div>
    <div style="display:flex; align-items:center; gap:10px;">
      {"<div class='alert-banner strong-banner'>🔥 STRONG SIGNAL</div>" if has_strong else ("<div class='alert-banner signal-banner'>⚡ SIGNAL ACTIVE</div>" if has_signal else "")}
      <div class="live-pill"><span class="live-dot"></span>LIVE</div>
    </div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )

    c1, c2 = st.columns([1, 1], gap="medium")
    with c1:
        view = st.selectbox("Main graph view", ["Percent Change (All)", "Spread vs BTC (All)"], index=0)
    with c2:
        refresh = st.slider("UI refresh (sec)", 1, 10, 2)

    # Signal annotation above chart
    if active_signals:
        sig_labels = []
        for sym, opp in active_signals.items():
            color = "#fb7185" if opp["strength"] == "STRONG" else "#c084fc"
            sig_labels.append(
                f'<span style="color:{color}; font-weight:700;">'
                f'<span class="chart-signal-dot"></span>{sym} {opp["div"]:+.1f}%</span>'
            )
        st.markdown(
            f'<div style="font-size:12px; padding:4px 0 8px 0; display:flex; gap:16px; flex-wrap:wrap;">'
            f'<span style="color:rgba(255,255,255,0.4); font-size:11px; text-transform:uppercase; letter-spacing:.5px; align-self:center;">Active signals:</span>'
            + " ".join(sig_labels) + "</div>",
            unsafe_allow_html=True,
        )

    fig = build_main_chart(btc_df, tok_dfs, view=view)
    st.markdown('<div class="glass-card">', unsafe_allow_html=True)
    st.altair_chart(fig, use_container_width=True)
    st.markdown('</div>', unsafe_allow_html=True)

    # Market map table
    rows = []
    for o in opps:
        meta = token_meta.get(o["symbol"], {})
        pc = (meta.get("price_change") or {})
        rows.append({
            "Token": o["symbol"],
            "Div%": round(o["div"], 2),
            "Strength": o["strength"],
            "Suggested": o["setup"],
            "Liq(USD)": int(o["liquidity_usd"] or 0),
            "24h%": float(pc.get("h24", 0) or 0),
        })
    if rows:
        st.markdown('<div class="glass-card">', unsafe_allow_html=True)
        st.markdown("### Market Map (ranked by divergence)")
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        st.markdown('</div>', unsafe_allow_html=True)

with right:
    # Best opportunity widget
    st.markdown('<div class="glass-card">', unsafe_allow_html=True)
    st.markdown("### Best Arbitrage Opportunity")
    if opps and opps[0]["score"] > 0:
        best = opps[0]
        sym = best["symbol"]
        div = best["div"]
        strength = best["strength"]
        liq = float((token_meta.get(sym) or {}).get("liquidity_usd", 0) or 0)
        badge_color = "#fb7185" if strength == "STRONG" else "#c084fc"
        st.markdown(
            f"""
<div class="badge"><span style="width:8px;height:8px;border-radius:50%;background:{badge_color};display:inline-block;animation:pulse 1.2s infinite;"></span>
<b>{sym}</b> · <span style="color:{badge_color};">{strength}</span></div>
<hr class="soft">
<div style="display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap;">
  <div class="kpi" style="flex:1; min-width:140px;">
    <div class="label">Divergence</div>
    <div class="value" style="color:{'#34d399' if div>=0 else '#fb7185'};">{div:+.2f}%</div>
    <div class="sub">Token return − BTC return</div>
  </div>
  <div class="kpi" style="flex:1; min-width:140px;">
    <div class="label">Liquidity</div>
    <div class="value">{fmt_money(liq)}</div>
    <div class="sub">DexScreener pair</div>
  </div>
</div>
<hr class="soft">
<div class="mini"><b>Suggested:</b> {best["setup"]}</div>
<div class="mini" style="margin-top:6px;">{best["rationale"]}</div>
""",
            unsafe_allow_html=True,
        )
    else:
        st.markdown('<div class="mini">No strong divergence right now. Keep collecting data for a few minutes.</div>', unsafe_allow_html=True)
    st.markdown('</div>', unsafe_allow_html=True)

    # ── Per-coin signal cards (one for every token) ──────────────────────────
    st.markdown(
        '<div style="font-size:13px; font-weight:600; color:rgba(255,255,255,0.55); '
        'letter-spacing:.6px; text-transform:uppercase; margin:14px 0 8px 0;">'
        '📡 Token Signals</div>',
        unsafe_allow_html=True,
    )

    # Sort: active signals first, then by divergence magnitude
    token_data = []
    for t in TOKENS:
        sym = t["symbol"]
        tdf = tok_dfs.get(sym, pd.DataFrame())
        d = build_token_setup(sym, tdf, btc_df, btc_sig, token_meta)
        token_data.append(d)

    alert_order = {"strong": 0, "signal": 1, "watch": 2, "none": 3}
    token_data.sort(key=lambda x: (alert_order[x["alert_level"]], -abs(x["div_now"] or 0)))

    for d in token_data:
        render_token_card(d)

    # Auto-refresh loop
    st.markdown(f"<div class='mini' style='margin-top:8px;'>Auto-refreshing every {refresh}s…</div>", unsafe_allow_html=True)
    time.sleep(refresh)
    st.rerun()
