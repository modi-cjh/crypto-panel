#!/usr/bin/env python3
"""M2a 24/7 只读影子引擎（新加坡服务器 okx-live-sg 专用）。

只使用 OKX 公共行情接口（无 API Key、无下单能力、不触碰实盘与手动仓位）。
每根 15m K 线收盘后约 20 秒做开仓/移动止损判断；每 30 秒轮询公共 ticker 检查实时止损并刷新浮盈。
"""
import argparse
import json
import math
import os
import signal
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m2a_engine as eng  # noqa: E402

BAR_MS = 15 * 60 * 1000
PRICE_POLL_S = 30
CLOSE_DELAY_S = 20
KEEP_BARS = 2400  # ~25 天 15m K 线（>3.5x EMA672 预热，内存占用极低）
UTC7 = timezone(timedelta(hours=7))
OKX_BASE = "https://www.okx.com"
UA = "MODI-M2a-Shadow/1.0"

RULES_ZH = [
    "18 个高流动性 OKX USDT 永续合约池",
    "BTC 大周期过滤：72h EMA 与 168h EMA 同向且现价同侧（偏多只做多 / 偏空只做空 / 矛盾观望）",
    "15m 收盘突破 48h 通道 + 个币顺 168h EMA + 突破偏离不超过 1.5×1H ATR（防追高）",
    "初始止损 2.5×1H ATR（限制在 1.5%~8%），无固定止盈，采用 24h 反向通道只收紧移动止损",
    "组合风控：总仓≤6、同向≤4、4h 相关性≥0.55 同向≤2，止损后冷却 4 小时（16 根 15m）",
    "启动前已突破币种标记为旧突破不补开，仅跟踪启动后的新突破",
]


# ---- UG-155: 曲线 / 参数 / 健康（只读，不改变任何交易判断） ----
CURVE_MAX = 500
CURVE_FILE = "curve.json"
MASTER_SWITCH_FILE = Path("/var/lib/modi-okx-control/master_switch.json")
HEARTBEAT_ALERT_S = 180
BAR_LAG_ALERT_MIN = 20
MEM_ALERT_MB = 100  # 服务内存上限 120M


def parse_utc7(text):
    """'YYYY-MM-DD HH:MM:SS UTC+7' -> epoch ms（解析失败返回 None）。"""
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.strptime(text.replace(" UTC+7", "").strip(), "%Y-%m-%d %H:%M:%S")
        return int(dt.replace(tzinfo=UTC7).timestamp() * 1000)
    except ValueError:
        return None


def rss_mb():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return None


def strategy_params():
    """直接从引擎配置 eng.CFG / eng.INSTS 读取，保证与实际运行参数一致。"""
    c = eng.CFG
    return {
        "source": "engine_config",
        "timeframe": "15m",
        "bar_minutes": 15,
        "close_delay_sec": CLOSE_DELAY_S,
        "price_poll_sec": PRICE_POLL_S,
        "macro_filter": {
            "basis": "BTC",
            "ema_fast_hours": 72,
            "ema_slow_hours": 168,
            "rule": "72h EMA 在 168h EMA 上方且 BTC 现价在 168h EMA 上方 = 偏多只做多；两者反向且现价在下方 = 偏空只做空；其余观望不开新仓",
        },
        "entry": {
            "channel_hours": 48,
            "trend_ema_hours": 168,
            "max_extension_atr": c["extAtr"],
            "rule": "15m 收盘突破过去 48 小时高点（做多）/ 跌破过去 48 小时低点（做空），个币须顺自身 168h EMA，突破偏离不超过上限×1H ATR",
        },
        "stop": {
            "init_atr_mult": c["stopAtr"],
            "min_stop_pct": round(c["minStopPct"] * 100, 2),
            "max_stop_pct": round(c["maxStopPct"] * 100, 2),
            "trail_channel_hours": 24,
            "trail_rule": "无固定止盈；每根 15m 收盘按过去 24 小时反向通道只收紧移动止损",
            "realtime_check_sec": PRICE_POLL_S,
        },
        "risk": {
            "max_total": c["maxTotal"],
            "max_same_side": c["maxSameSide"],
            "corr_threshold": c["corrTh"],
            "corr_max_same_side": c["corrMax"],
            "cooldown_bars": c["coolBars"],
            "cooldown_hours": round(c["coolBars"] * 15 / 60, 2),
            "round_trip_cost_pct": round(eng.COST_RT * 100, 3),
        },
        "universe_size": len(eng.INSTS),
        "universe": [short_coin(x) for x in eng.INSTS],
        "execution_mode": "shadow_only",
        "execution_mode_text": "只读影子观察，零实盘下单",
        "live_orders_enabled": False,
    }


def now_ms():
    return int(time.time() * 1000)


def fmt_utc(ms=None):
    dt = datetime.fromtimestamp((ms if ms is not None else now_ms()) / 1000.0, timezone.utc)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def fmt_utc7(ms=None):
    dt = datetime.fromtimestamp((ms if ms is not None else now_ms()) / 1000.0, UTC7)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC+7")


def short_coin(inst):
    return inst.replace("-USDT-SWAP", "")


def side_name(side):
    return "多" if side == 1 else ("空" if side == -1 else "无")


def r_prec(x, digits=6):
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return round(float(x), digits)


def r_sig(x, sig=8):
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(f"{float(x):.{sig}g}")


def atomic_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def http_get_json(url, timeout=15):
    last_err = None
    for k in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("code") != "0":
                raise RuntimeError(f"okx code {data.get('code')} {data.get('msg')}")
            return data.get("data", [])
        except Exception as e:
            last_err = e
            if k < 3:
                time.sleep(0.8 * (k + 1))
    raise last_err


def fetch_swap_tickers():
    rows = http_get_json(f"{OKX_BASE}/api/v5/market/tickers?instType=SWAP")
    out = {}
    want = set(eng.INSTS)
    for r in rows:
        inst = r.get("instId")
        if inst in want:
            try:
                out[inst] = float(r["last"])
            except (KeyError, ValueError, TypeError):
                pass
    return out


class M2aShadow:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.candles_dir = self.data_dir / "candles"
        self.state_path = self.data_dir / "state.json"
        self.status_path = self.data_dir / "status.json"
        self.events_path = self.data_dir / "events.jsonl"
        self.err_path = self.data_dir / "errors.log"
        self.raw = {}
        self.st = eng.new_state()
        self.last_processed_ts = None
        self.started_at = None
        self.saved_cooldown_ts = {}
        self.recent_judges = []
        self.last_marks = {}
        self.tick_closes = []
        self.curve_path = self.data_dir / CURVE_FILE
        self.curve = []
        self.curve_seeded = False
        self.last_error = None
        self.last_error_ms = None

    def log_event(self, ev):
        row = {"time": fmt_utc7(), **ev}
        if "inst" in row:
            row["coin"] = short_coin(row["inst"])
        if "side" in row and row["side"] is not None:
            row["direction"] = side_name(row["side"])
        if "barTs" in row and row["barTs"] is not None:
            row["bar_open"] = fmt_utc7(row["barTs"])
            row["bar_close"] = fmt_utc7(row["barTs"] + BAR_MS)
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def log_err(self, msg):
        self.last_error = str(msg)[:200]
        self.last_error_ms = now_ms()
        self.err_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.err_path, "a", encoding="utf-8") as f:
            f.write(f"{fmt_utc7()} {msg}\n")

    def load_candles(self):
        self.candles_dir.mkdir(parents=True, exist_ok=True)
        for inst in eng.INSTS:
            p = self.candles_dir / f"{inst}_15m.json"
            if p.exists():
                self.raw[inst] = json.loads(p.read_text(encoding="utf-8"))
            else:
                self.raw[inst] = []

    def save_candles(self):
        self.candles_dir.mkdir(parents=True, exist_ok=True)
        for inst in eng.INSTS:
            rows = self.raw[inst]
            if len(rows) > KEEP_BARS:
                rows = rows[-KEEP_BARS:]
                self.raw[inst] = rows
            atomic_json(self.candles_dir / f"{inst}_15m.json", rows)

    def refresh_candles(self, backfill_if_short=False):
        added = 0
        for inst in eng.INSTS:
            mp = {int(r[0]): r for r in self.raw.get(inst, [])}
            rows = http_get_json(f"{OKX_BASE}/api/v5/market/candles?instId={inst}&bar=15m&limit=300")
            for r in rows:
                if len(r) < 9 or r[8] != "1":
                    continue
                t = int(r[0])
                if t not in mp:
                    mp[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])]
                    added += 1
            if backfill_if_short and len(mp) < 1200:
                for _ in range(4):
                    if len(mp) >= 1200:
                        break
                    oldest = min(mp.keys())
                    more = http_get_json(f"{OKX_BASE}/api/v5/market/history-candles?instId={inst}&bar=15m&after={oldest}&limit=300")
                    if not more:
                        break
                    for r in more:
                        if len(r) < 9 or r[8] != "1":
                            continue
                        t = int(r[0])
                        if t not in mp:
                            mp[t] = [t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])]
                            added += 1
                    time.sleep(0.12)
            sorted_rows = [mp[k] for k in sorted(mp.keys())]
            if len(sorted_rows) > KEEP_BARS:
                sorted_rows = sorted_rows[-KEEP_BARS:]
            self.raw[inst] = sorted_rows
            time.sleep(0.1)
        if added > 0:
            self.save_candles()
        return added

    def common_last_ts(self):
        return min(self.raw[inst][-1][0] for inst in eng.INSTS)

    def cooldown_to_ts(self, ds):
        out = {}
        n = ds["N"]
        for inst, idx in self.st["cooldown"].items():
            if idx < n:
                out[inst] = ds["ts"][idx]
            else:
                out[inst] = ds["ts"][n - 1] + (idx - (n - 1)) * BAR_MS
        return out

    def cooldown_from_ts(self, ds, obj):
        self.st["cooldown"] = {}
        n = ds["N"]
        ts_idx = {t: i for i, t in enumerate(ds["ts"])}
        for inst, t in (obj or {}).items():
            t = int(t)
            if t in ts_idx:
                self.st["cooldown"][inst] = ts_idx[t]
            else:
                self.st["cooldown"][inst] = n - 1 + round((t - ds["ts"][n - 1]) / BAR_MS)

    def load_state(self, ds):
        if not self.state_path.exists():
            return False
        s = json.loads(self.state_path.read_text(encoding="utf-8"))
        sa = s.get("startedAt")
        self.started_at = fmt_utc7(sa) if isinstance(sa, (int, float)) else (sa or fmt_utc7())
        self.last_processed_ts = s.get("lastProcessedTs")
        self.st["positions"] = s.get("positions") or {}
        self.st["trades"] = s.get("trades") or []
        self.st["stale"] = s.get("stale") or {}
        self.saved_cooldown_ts = s.get("cooldownTs") or {}
        self.recent_judges = s.get("recentJudges") or []
        self.cooldown_from_ts(ds, self.saved_cooldown_ts)
        return True

    def save_state(self, ds=None):
        if ds is not None:
            self.saved_cooldown_ts = self.cooldown_to_ts(ds)
        atomic_json(self.state_path, {
            "startedAt": self.started_at,
            "lastProcessedTs": self.last_processed_ts,
            "positions": self.st["positions"],
            "cooldownTs": self.saved_cooldown_ts,
            "trades": self.st["trades"],
            "stale": self.st["stale"],
            "recentJudges": self.recent_judges[-12:],
        })

    def write_status(self, ds=None, marks=None):
        if marks:
            self.last_marks.update(marks)
        bm = None
        btc_px = btc_e72 = btc_e168 = None
        if ds is not None and self.last_processed_ts is not None:
            try:
                i = ds["ts"].index(self.last_processed_ts)
            except ValueError:
                i = ds["N"] - 1
            bm = eng.btc_macro(ds, i)
            btc_px = ds["d"]["BTC-USDT-SWAP"]["c"][i]
            btc_e72 = ds["f"]["BTC-USDT-SWAP"]["ema288"][i]
            btc_e168 = ds["f"]["BTC-USDT-SWAP"]["ema672"][i]
        bm_text = "偏多，只做多" if bm == 1 else ("偏空，只做空" if bm == -1 else ("震荡观望，不开新仓" if bm == 0 else "等待初始化"))

        positions_view = []
        unrealized_r = 0.0
        long_cnt = short_cnt = 0
        for inst, p in self.st["positions"].items():
            side = p["side"]
            if side == 1:
                long_cnt += 1
            else:
                short_cnt += 1
            mark = self.last_marks.get(inst)
            if mark is None and ds is not None:
                mark = ds["d"][inst]["c"][-1]
            upl_pct = None
            upl_r = None
            if mark is not None and p["entry"] > 0 and p["risk"] > 0:
                diff = (mark - p["entry"]) if side == 1 else (p["entry"] - mark)
                upl_pct = round(diff / p["entry"] * 100.0, 2)
                upl_r = round(diff / p["risk"], 2)
                unrealized_r += diff / p["risk"]
            trailed = (p["stop"] > p["initStop"]) if side == 1 else (p["stop"] < p["initStop"])
            positions_view.append({
                "inst": inst,
                "coin": short_coin(inst),
                "side": side,
                "direction": side_name(side),
                "entry": r_sig(p["entry"]),
                "mark": r_sig(mark),
                "stop": r_sig(p["stop"]),
                "init_stop": r_sig(p["initStop"]),
                "stop_pct": round(p["stopPct"] * 100.0, 2),
                "upl_pct": upl_pct,
                "upl_r": upl_r,
                "trailed": trailed,
                "entry_ts": p["entryTs"],
                "entry_utc7": fmt_utc7(p["entryTs"]),
            })

        trades = self.st["trades"]
        realized_r = sum(float(t.get("netR", 0.0)) for t in trades)
        wins = sum(1 for t in trades if float(t.get("netR", 0.0)) > 0)
        losses = sum(1 for t in trades if float(t.get("netR", 0.0)) <= 0)
        closed_view = []
        for t in reversed(trades[-30:]):
            closed_view.append({
                "inst": t["inst"],
                "coin": short_coin(t["inst"]),
                "side": t["side"],
                "direction": side_name(t["side"]),
                "entry": r_sig(t.get("entry")),
                "exit": r_sig(t.get("exit")),
                "net_r": round(float(t.get("netR", 0.0)), 2),
                "stop_pct": round(float(t.get("stopPct", 0.0)) * 100.0, 2),
                "entry_utc7": fmt_utc7(t["entryTs"]) if t.get("entryTs") else None,
                "exit_utc7": fmt_utc7(t["exitTs"]) if t.get("exitTs") else None,
                "via": t.get("via", "15m收盘/止损"),
            })

        now = now_ms()
        doc = {
            "strategy": "M2a",
            "strategy_name": "M2a 趋势突破 · 移动止损",
            "execution_mode": "shadow_only",
            "live_orders_enabled": False,
            "live_trading_note": "实盘自动开单已暂停，当前在新加坡服务器 24/7 只读影子运行（零实盘下单，不触碰手动仓位）",
            "host": "okx-live-sg",
            "updated_at": fmt_utc(now),
            "updated_utc7": fmt_utc7(now),
            "heartbeat_utc7": fmt_utc7(now),
            "started_at_utc7": self.started_at,
            "last_closed_bar_open_utc7": fmt_utc7(self.last_processed_ts) if self.last_processed_ts else None,
            "last_closed_bar_close_utc7": fmt_utc7(self.last_processed_ts + BAR_MS) if self.last_processed_ts else None,
            "btc_macro": bm,
            "btc_macro_text": bm_text,
            "btc_price": r_sig(self.last_marks.get("BTC-USDT-SWAP") or btc_px),
            "btc_ema72h": r_sig(btc_e72),
            "btc_ema168h": r_sig(btc_e168),
            "summary": {
                "open_count": len(positions_view),
                "long_count": long_cnt,
                "short_count": short_cnt,
                "max_total": eng.CFG["maxTotal"],
                "max_same_side": eng.CFG["maxSameSide"],
                "closed_count": len(trades),
                "win_count": wins,
                "loss_count": losses,
                "realized_r": round(realized_r, 2),
                "unrealized_r": round(unrealized_r, 2),
                "net_r": round(realized_r + unrealized_r, 2),
            },
            "positions": positions_view,
            "closed_trades": closed_view,
            "recent_judges": list(reversed(self.recent_judges[-8:])),
            "stale_breakouts_not_backfilled": [
                {"coin": short_coin(k), "direction": side_name(v)} for k, v in self.st["stale"].items()
            ],
            "universe": [short_coin(x) for x in eng.INSTS],
            "rules": RULES_ZH,
            "cadence": "每根 15 分钟 K 线收盘后约 20 秒判断开仓与移动止损；每 30 秒用最新成交价检查实时止损",
        }
        try:
            doc["params"] = strategy_params()
            doc["curve"] = self.curve_view()
            doc["health"] = self.health_view()
        except Exception as e:
            self.log_err(f"status extras: {e}")
        atomic_json(self.status_path, doc)

    # ---- UG-155 曲线 ----
    def load_curve(self):
        try:
            doc = json.loads(self.curve_path.read_text(encoding="utf-8"))
            pts = doc.get("points") if isinstance(doc, dict) else doc
            self.curve = [p for p in (pts or []) if isinstance(p, dict) and isinstance(p.get("t"), (int, float))]
            self.curve.sort(key=lambda p: p["t"])
            self.curve_seeded = bool(isinstance(doc, dict) and doc.get("seeded"))
        except Exception:
            self.curve = []
            self.curve_seeded = False

    def save_curve(self):
        if len(self.curve) > CURVE_MAX:
            self.curve = self.curve[-CURVE_MAX:]
        atomic_json(self.curve_path, {"seeded": self.curve_seeded, "points": self.curve})

    def _legs(self):
        """所有影子仓位（持仓中 + 已平仓），用于按 15m 收盘价还原历史净值。"""
        legs = []
        for inst, p in self.st["positions"].items():
            legs.append({"inst": inst, "side": p["side"], "entry": p["entry"], "risk": p["risk"],
                         "entryTs": p["entryTs"], "exitTs": None, "netR": 0.0})
        for t in self.st["trades"]:
            risk = t.get("risk")
            if not risk:
                risk = float(t.get("entry", 0.0)) * float(t.get("stopPct", 0.0))
            legs.append({"inst": t["inst"], "side": t["side"], "entry": t["entry"], "risk": risk,
                         "entryTs": t["entryTs"], "exitTs": t.get("exitTs"), "netR": float(t.get("netR", 0.0))})
        return [l for l in legs if l["inst"] in eng.INSTS and l.get("risk")]

    def rebuild_curve_points(self, ds, after_close_ms=None):
        """用已保存的 15m 收盘价 + 实际影子成交记录，逐根还原每根已收盘 K 线时的 净R = 已实现 + 浮盈。"""
        if ds is None or self.last_processed_ts is None:
            return []
        legs = self._legs()
        start_ms = parse_utc7(self.started_at)
        first_entry = min((l["entryTs"] for l in legs), default=None)
        out = []
        for i, ts in enumerate(ds["ts"]):
            close_ms = ts + BAR_MS
            if ts > self.last_processed_ts:
                break
            if start_ms is not None and close_ms < start_ms:
                continue
            if start_ms is None and first_entry is not None and ts < first_entry:
                continue
            if after_close_ms is not None and close_ms <= after_close_ms:
                continue
            realized = 0.0
            unreal = 0.0
            open_count = 0
            for l in legs:
                if l["entryTs"] > ts:
                    continue  # 该仓位在这根收盘后才开
                if l["exitTs"] is not None and l["exitTs"] < close_ms:
                    realized += l["netR"]
                    continue
                c = ds["d"][l["inst"]]["c"][i]
                diff = (c - l["entry"]) if l["side"] == 1 else (l["entry"] - c)
                unreal += diff / l["risk"]
                open_count += 1
            bm = eng.btc_macro(ds, i)
            out.append({
                "t": close_ms,
                "time_utc7": fmt_utc7(close_ms),
                "realized_r": round(realized, 3),
                "unrealized_r": round(unreal, 3),
                "net_r": round(realized + unreal, 3),
                "open_count": open_count,
                "btc_macro": bm,
            })
        return out

    def update_curve(self, ds, seed=False):
        try:
            if seed and not self.curve_seeded:
                pts = self.rebuild_curve_points(ds)
                if pts:
                    self.curve = pts
                    self.curve_seeded = True
            else:
                last_t = self.curve[-1]["t"] if self.curve else None
                new = self.rebuild_curve_points(ds, after_close_ms=last_t)
                if new:
                    self.curve.extend(new)
            self.save_curve()
        except Exception as e:
            self.log_err(f"curve: {e}")

    def curve_view(self):
        pts = self.curve[-CURVE_MAX:]
        peak = None
        max_dd = 0.0
        for p in pts:
            v = float(p.get("net_r", 0.0))
            peak = v if peak is None else max(peak, v)
            max_dd = max(max_dd, peak - v)
        return {
            "unit": "R",
            "basis": "每个点 = 一根 15 分钟 K 线收盘时的影子净收益（已实现 + 按收盘价计算的浮盈），单位 R（单笔初始风险）",
            "seeded_from_history": self.curve_seeded,
            "max_points": CURVE_MAX,
            "count": len(pts),
            "max_drawdown_r": round(max_dd, 2),
            "points": pts,
        }

    def health_view(self):
        now = now_ms()
        return {
            "heartbeat_ms": now,
            "last_bar_close_ms": (self.last_processed_ts + BAR_MS) if self.last_processed_ts else None,
            "mem_mb": rss_mb(),
            "mem_limit_mb": 120,
            "manual_isolation": True,
            "manual_isolation_text": "已开启 · 仅只读，不触碰手动仓位",
            "last_error": self.last_error,
            "last_error_utc7": fmt_utc7(self.last_error_ms) if self.last_error_ms else None,
            "thresholds": {"heartbeat_sec": HEARTBEAT_ALERT_S, "bar_lag_min": BAR_LAG_ALERT_MIN, "mem_mb": MEM_ALERT_MB},
        }

    def _record_judge(self, ev):
        row = {
            "bar_close_utc7": fmt_utc7(ev["barTs"] + BAR_MS),
            "btc_macro": ev["btcMacro"],
            "btc_macro_text": "偏多" if ev["btcMacro"] == 1 else ("偏空" if ev["btcMacro"] == -1 else "震荡"),
            "opened": [short_coin(x) for x in ev.get("opened", [])],
            "candidates": [{"coin": short_coin(c["inst"]), "direction": side_name(c["side"]), "score": round(c["score"], 2)} for c in ev.get("candidates", [])[:6]],
            "rejected": [{"coin": short_coin(r["inst"]), "direction": side_name(r["side"]), "reason": r["reason"]} for r in ev.get("rejected", [])[:8]],
            "note": ev.get("note", ""),
        }
        self.recent_judges.append(row)
        if len(self.recent_judges) > 12:
            self.recent_judges = self.recent_judges[-12:]

    def check_realtime_stops(self):
        marks = fetch_swap_tickers()
        self.last_marks.update(marks)
        if not self.st["positions"]:
            return False
        closed_any = False
        for inst in list(self.st["positions"].keys()):
            px = marks.get(inst)
            if px is None:
                continue
            pos = self.st["positions"][inst]
            hit = (px <= pos["stop"]) if pos["side"] == 1 else (px >= pos["stop"])
            if not hit:
                continue
            fill = px
            gross_r = (fill - pos["entry"]) / pos["risk"] if pos["side"] == 1 else (pos["entry"] - fill) / pos["risk"]
            net_r = gross_r - eng.COST_RT / pos["stopPct"]
            trailed = (pos["stop"] > pos["initStop"]) if pos["side"] == 1 else (pos["stop"] < pos["initStop"])
            reason = "实时价格触发移动止损" if trailed else "实时价格触发初始止损"
            self.st["trades"].append({
                "inst": inst, "side": pos["side"], "entryTs": pos["entryTs"], "exitTs": now_ms(),
                "entry": pos["entry"], "exit": fill, "netR": net_r, "stopPct": pos["stopPct"], "via": "实时价格30秒轮询",
            })
            self.log_event({
                "type": "close", "inst": inst, "side": pos["side"], "price": fill,
                "stop": pos["stop"], "entry": pos["entry"], "grossR": r_prec(gross_r, 4),
                "netR": r_prec(net_r, 4), "reason": reason, "via": "实时价格30秒轮询",
            })
            del self.st["positions"][inst]
            self.tick_closes.append(inst)
            closed_any = True
        return closed_any

    def on_bar_close(self):
        self.refresh_candles(backfill_if_short=False)
        ds = eng.build_dataset(self.raw)
        if self.saved_cooldown_ts:
            self.cooldown_from_ts(ds, self.saved_cooldown_ts)
        last_ts = self.common_last_ts()
        try:
            end_i = ds["ts"].index(last_ts)
        except ValueError:
            return ds
        if self.tick_closes:
            for inst in self.tick_closes:
                self.st["cooldown"][inst] = end_i + eng.CFG["coolBars"]
            self.tick_closes.clear()
        start_i = end_i
        if self.last_processed_ts is not None:
            try:
                start_i = ds["ts"].index(self.last_processed_ts) + 1
            except ValueError:
                start_i = end_i
        if start_i > end_i:
            self.write_status(ds)
            return ds
        for i in range(start_i, end_i + 1):
            evs = eng.step_bar(ds, self.st, i, allow_entries=True, use_stale=True)
            for e in evs:
                self.log_event(e)
                if e.get("type") == "judge":
                    self._record_judge(e)
            self.last_processed_ts = ds["ts"][i]
        self.save_state(ds)
        try:
            marks = fetch_swap_tickers()
        except Exception:
            marks = None
        self.update_curve(ds)
        self.write_status(ds, marks=marks)
        return ds

    def startup(self):
        self.load_curve()
        self.load_candles()
        self.refresh_candles(backfill_if_short=True)
        ds = eng.build_dataset(self.raw)
        last_ts = self.common_last_ts()
        end_i = ds["ts"].index(last_ts)
        if self.load_state(ds):
            self.log_event({"type": "resume", "barTs": last_ts, "openPositions": len(self.st["positions"])})
            # 补跑停机期间漏掉的已收盘 K 线（如有）
            if self.last_processed_ts is not None and self.last_processed_ts < last_ts:
                try:
                    start_i = ds["ts"].index(self.last_processed_ts) + 1
                except ValueError:
                    start_i = end_i + 1
                for i in range(start_i, end_i + 1):
                    evs = eng.step_bar(ds, self.st, i, allow_entries=True, use_stale=True)
                    for e in evs:
                        self.log_event(e)
                        if e.get("type") == "judge":
                            self._record_judge(e)
                    self.last_processed_ts = ds["ts"][i]
        else:
            self.started_at = fmt_utc7()
            stale_list = eng.mark_stale_at_startup(ds, self.st, end_i)
            self.last_processed_ts = last_ts
            self.log_event({
                "type": "startup", "barTs": last_ts, "btcMacro": eng.btc_macro(ds, end_i),
                "stale_not_backfilled": [short_coin(x["inst"]) + side_name(x["side"]) for x in stale_list],
                "note": "新加坡服务器 M2a 24/7 只读影子启动，启动前已突破不补开，零实盘下单",
            })
        self.save_state(ds)
        try:
            marks = fetch_swap_tickers()
        except Exception:
            marks = None
        self.update_curve(ds, seed=True)
        self.write_status(ds, marks=marks)
        return ds

    def run_forever(self):
        stop = False
        def _sig(signum, _frame):
            nonlocal stop
            stop = True
        signal.signal(signal.SIGTERM, _sig)
        signal.signal(signal.SIGINT, _sig)

        ds = self.startup()
        next_bar_close = ((now_ms() // BAR_MS) + 1) * BAR_MS + CLOSE_DELAY_S * 1000
        next_poll = now_ms() + PRICE_POLL_S * 1000

        while not stop:
            now = now_ms()
            if now >= next_bar_close:
                try:
                    ds = self.on_bar_close()
                except Exception as e:
                    self.log_err(f"on_bar_close: {e}")
                next_bar_close = ((now_ms() // BAR_MS) + 1) * BAR_MS + CLOSE_DELAY_S * 1000
                next_poll = now_ms() + PRICE_POLL_S * 1000
            elif now >= next_poll:
                try:
                    closed = self.check_realtime_stops()
                    if closed:
                        self.save_state(ds)
                    self.write_status(ds)
                except Exception as e:
                    self.log_err(f"poll: {e}")
                next_poll = now_ms() + PRICE_POLL_S * 1000
            else:
                sleep_s = max(0.5, min(2.0, (min(next_bar_close, next_poll) - now) / 1000.0))
                time.sleep(sleep_s)


def public_view(doc):
    """Sanitized public view for /m2a.json."""
    if not isinstance(doc, dict) or doc.get("strategy") != "M2a":
        return None
    allow = (
        "strategy", "strategy_name", "execution_mode", "live_orders_enabled", "live_trading_note",
        "host", "updated_at", "updated_utc7", "heartbeat_utc7", "started_at_utc7",
        "last_closed_bar_open_utc7", "last_closed_bar_close_utc7",
        "btc_macro", "btc_macro_text", "btc_price", "btc_ema72h", "btc_ema168h",
        "summary", "positions", "closed_trades", "recent_judges",
        "stale_breakouts_not_backfilled", "universe", "rules", "cadence",
        "params", "curve",
    )
    out = {k: doc[k] for k in allow if k in doc}
    out["health"] = public_health(doc)
    return out


def _read_master_switch():
    try:
        m = json.loads(MASTER_SWITCH_FILE.read_text(encoding="utf-8"))
        v = m.get("master")
        return v if v in ("on", "off") else "unknown"
    except Exception:
        return None


def public_health(doc):
    """在接口读取时计算心跳/延迟，保证是实时值。"""
    now = now_ms()
    h = doc.get("health") if isinstance(doc.get("health"), dict) else {}
    hb = h.get("heartbeat_ms")
    if not isinstance(hb, (int, float)):
        try:
            hb = int(datetime.fromisoformat(str(doc.get("updated_at")).replace("Z", "+00:00")).timestamp() * 1000)
        except Exception:
            hb = None
    bar_close = h.get("last_bar_close_ms")
    if not isinstance(bar_close, (int, float)):
        bar_close = parse_utc7(doc.get("last_closed_bar_close_utc7"))
    hb_age = round((now - hb) / 1000.0) if hb else None
    # K 线滞后：当前时刻距离“最近一根应当已处理的收盘”的分钟数
    expected_close = (now // BAR_MS) * BAR_MS
    bar_lag = round((now - bar_close) / 60000.0, 1) if bar_close else None
    behind = round((expected_close - bar_close) / 60000.0, 1) if bar_close else None
    mem = h.get("mem_mb")
    master = _read_master_switch()
    alerts = []
    if hb_age is None or hb_age > HEARTBEAT_ALERT_S:
        alerts.append({"severity": "critical", "code": "heartbeat_stale",
                       "message": "影子服务心跳超时" + (f"（{hb_age} 秒未更新）" if hb_age is not None else "")})
    if behind is not None and behind > BAR_LAG_ALERT_MIN:
        alerts.append({"severity": "warning", "code": "bar_lag", "message": f"15 分钟 K 线同步滞后约 {behind:.0f} 分钟"})
    if isinstance(mem, (int, float)) and mem > MEM_ALERT_MB:
        alerts.append({"severity": "warning", "code": "mem_high", "message": f"影子服务内存偏高（{mem} MB）"})
    err_ms = parse_utc7(h.get("last_error_utc7"))
    if h.get("last_error") and err_ms and now - err_ms < 30 * 60 * 1000:
        alerts.append({"severity": "warning", "code": "engine_error", "message": "影子服务最近 30 分钟内出现错误：" + str(h.get("last_error"))[:120]})
    if master == "on":
        alerts.append({"severity": "warning", "code": "master_on", "message": "实盘自动开单总开关当前为开启"})
    if doc.get("live_orders_enabled"):
        alerts.append({"severity": "critical", "code": "live_orders", "message": "影子服务报告实盘下单已启用"})
    curve = doc.get("curve") if isinstance(doc.get("curve"), dict) else {}
    return {
        "checked_utc7": fmt_utc7(now),
        "heartbeat_age_sec": hb_age,
        "heartbeat_utc7": doc.get("heartbeat_utc7"),
        "bar_lag_min": bar_lag,
        "bar_behind_min": behind,
        "last_closed_bar_close_utc7": doc.get("last_closed_bar_close_utc7"),
        "mem_mb": mem,
        "mem_limit_mb": h.get("mem_limit_mb", 120),
        "master_switch": master,
        "master_switch_text": "已暂停（OFF）" if master == "off" else ("开启（ON）" if master == "on" else "未知"),
        "manual_isolation": True,
        "shadow_service": "active" if (hb_age is not None and hb_age <= HEARTBEAT_ALERT_S) else "stale",
        "execution_mode": doc.get("execution_mode"),
        "live_orders_enabled": bool(doc.get("live_orders_enabled")),
        "curve_max_drawdown_r": curve.get("max_drawdown_r"),
        "thresholds": {"heartbeat_sec": HEARTBEAT_ALERT_S, "bar_lag_min": BAR_LAG_ALERT_MIN, "mem_mb": MEM_ALERT_MB},
        "alert_count": len(alerts),
        "alerts": alerts,
        "ok": not alerts,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=Path("/var/lib/modi-okx-m2a"))
    ap.add_argument("--once", action="store_true", help="运行一次启动/更新并退出（用于验证）")
    args = ap.parse_args(argv)
    runner = M2aShadow(args.data)
    if args.once:
        runner.startup()
        print("M2a shadow --once OK:", args.data / "status.json")
        return 0
    runner.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
