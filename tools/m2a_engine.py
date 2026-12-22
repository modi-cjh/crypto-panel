#!/usr/bin/env python3
"""M2a 规则引擎（Python 3.12 标准库实现）：逐行对应 m2a_engine.mjs。

只做纯计算，不联网、不读密钥、不下单。
"""
import math
from collections import deque

INSTS = [
    "BTC-USDT-SWAP", "SOL-USDT-SWAP", "ENA-USDT-SWAP", "ICP-USDT-SWAP",
    "MAGIC-USDT-SWAP", "ACT-USDT-SWAP", "ETH-USDT-SWAP", "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP", "SUI-USDT-SWAP", "BNB-USDT-SWAP", "LINK-USDT-SWAP",
    "AAVE-USDT-SWAP", "AVAX-USDT-SWAP", "OP-USDT-SWAP", "ARB-USDT-SWAP",
    "NEAR-USDT-SWAP", "ADA-USDT-SWAP",
]

CFG = {
    "maxTotal": 6,
    "maxSameSide": 4,
    "corrTh": 0.55,
    "corrMax": 2,
    "minStopPct": 0.015,
    "maxStopPct": 0.08,
    "coolBars": 16,
    "extAtr": 1.5,
    "stopAtr": 2.5,
}
COST_RT = 0.0016


def ema(arr, p):
    n = len(arr)
    out = [0.0] * n
    if n == 0:
        return out
    k = 2.0 / (p + 1)
    k1 = 1.0 - k
    out[0] = float(arr[0])
    for i in range(1, n):
        out[i] = arr[i] * k + out[i - 1] * k1
    return out


def sma(arr, p):
    n = len(arr)
    out = [0.0] * n
    s = 0.0
    for i in range(n):
        s += arr[i]
        if i >= p:
            s -= arr[i - p]
        out[i] = s / p if i >= p - 1 else s / (i + 1)
    return out


def r_max(arr, p):
    n = len(arr)
    out = [0.0] * n
    dq = deque()
    for i in range(n):
        v = arr[i]
        while dq and arr[dq[-1]] <= v:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - p:
            dq.popleft()
        out[i] = arr[dq[0]]
    return out


def r_min(arr, p):
    n = len(arr)
    out = [0.0] * n
    dq = deque()
    for i in range(n):
        v = arr[i]
        while dq and arr[dq[-1]] >= v:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - p:
            dq.popleft()
        out[i] = arr[dq[0]]
    return out


def build_dataset(raw):
    """raw: {inst: [[ts,o,h,l,c,v], ...]} 按 BTC 时间轴对齐，缺失用上一收盘补。"""
    ts = [int(r[0]) for r in raw["BTC-USDT-SWAP"]]
    n = len(ts)
    d = {}
    f = {}
    r4h = {}
    for inst in INSTS:
        rows = raw[inst]
        mp = {int(r[0]): r for r in rows}
        o = [0.0] * n
        h = [0.0] * n
        l = [0.0] * n
        c = [0.0] * n
        lc = float(rows[0][4])
        for i in range(n):
            r = mp.get(ts[i])
            if r is not None:
                o[i] = float(r[1])
                h[i] = float(r[2])
                l[i] = float(r[3])
                c[i] = float(r[4])
                lc = c[i]
            else:
                o[i] = lc
                h[i] = lc
                l[i] = lc
                c[i] = lc
        d[inst] = {"o": o, "h": h, "l": l, "c": c}
        tr1h = [0.0] * n
        for i in range(3, n):
            hi = max(h[i], h[i - 1], h[i - 2], h[i - 3])
            lo = min(l[i], l[i - 1], l[i - 2], l[i - 3])
            tr1h[i] = hi - lo
        f[inst] = {
            "ema288": ema(c, 288),
            "ema672": ema(c, 672),
            "atr1h": sma(tr1h, 96),
            "hi96": r_max(h, 96),
            "lo96": r_min(l, 96),
            "hi192": r_max(h, 192),
            "lo192": r_min(l, 192),
        }
        rr = [0.0] * n
        for i in range(16, n):
            rr[i] = math.log(c[i] / c[i - 16]) if c[i - 16] > 0 and c[i] > 0 else 0.0
        r4h[inst] = rr
    return {"ts": ts, "N": n, "d": d, "f": f, "r4h": r4h}


def corr(r4h, a, b, i):
    if a == b:
        return 1.0
    ra = r4h[a]
    rb = r4h[b]
    sx = sy = sxx = syy = sxy = 0.0
    cnt = 0
    for k in range(36):
        idx = i - k * 16
        if idx < 16:
            break
        x = ra[idx]
        y = rb[idx]
        sx += x
        sy += y
        sxx += x * x
        syy += y * y
        sxy += x * y
        cnt += 1
    if cnt < 12:
        return 0.0
    cov = sxy - sx * sy / cnt
    vx = sxx - sx * sx / cnt
    vy = syy - sy * sy / cnt
    return cov / math.sqrt(vx * vy) if vx > 0.0 and vy > 0.0 else 0.0


def btc_macro(ds, i):
    bf = ds["f"]["BTC-USDT-SWAP"]
    bc = ds["d"]["BTC-USDT-SWAP"]["c"][i]
    if bf["ema288"][i] > bf["ema672"][i] and bc > bf["ema672"][i]:
        return 1
    if bf["ema288"][i] < bf["ema672"][i] and bc < bf["ema672"][i]:
        return -1
    return 0


def new_state():
    return {"positions": {}, "cooldown": {}, "trades": [], "stale": {}}


def step_bar(ds, st, i, allow_entries=True, use_stale=False):
    ev = []
    ts = ds["ts"][i]
    for inst in list(st["positions"].keys()):
        pos = st["positions"][inst]
        dd = ds["d"][inst]
        ff = ds["f"][inst]
        side = pos["side"]
        hit = (dd["l"][i] <= pos["stop"]) if side == 1 else (dd["h"][i] >= pos["stop"])
        if hit:
            fill = min(dd["o"][i], pos["stop"]) if side == 1 else max(dd["o"][i], pos["stop"])
            gross_r = (fill - pos["entry"]) / pos["risk"] if side == 1 else (pos["entry"] - fill) / pos["risk"]
            net_r = gross_r - COST_RT / pos["stopPct"]
            trailed = (pos["stop"] > pos["initStop"]) if side == 1 else (pos["stop"] < pos["initStop"])
            reason = "移动止损触发" if trailed else "初始止损触发"
            st["trades"].append({
                "inst": inst, "side": side, "entryTs": pos["entryTs"], "exitTs": ts,
                "entry": pos["entry"], "exit": fill, "netR": net_r, "stopPct": pos["stopPct"],
            })
            ev.append({
                "type": "close", "inst": inst, "side": side, "barTs": ts,
                "price": fill, "stop": pos["stop"], "entry": pos["entry"],
                "grossR": gross_r, "netR": net_r, "reason": reason, "via": "15m收盘K线",
            })
            del st["positions"][inst]
            st["cooldown"][inst] = i + CFG["coolBars"]
            continue
        ch = ff["lo96"][i] if side == 1 else ff["hi96"][i]
        ns = max(pos["stop"], ch) if side == 1 else min(pos["stop"], ch)
        if ns != pos["stop"]:
            ev.append({
                "type": "trail", "inst": inst, "side": side, "barTs": ts,
                "oldStop": pos["stop"], "stop": ns, "close": dd["c"][i],
                "reason": "24小时反向通道移动止损",
            })
            pos["stop"] = ns

    if use_stale:
        for inst in list(st["stale"].keys()):
            s = st["stale"][inst]
            ff = ds["f"][inst]
            px = ds["d"][inst]["c"][i]
            still = (px > ff["hi192"][i - 1]) if s == 1 else (px < ff["lo192"][i - 1])
            if not still:
                del st["stale"][inst]
                ev.append({
                    "type": "stale_clear", "inst": inst, "side": s, "barTs": ts,
                    "reason": "收盘回到48小时通道内，旧突破结束",
                })

    bm = btc_macro(ds, i)
    judg = {"type": "judge", "barTs": ts, "btcMacro": bm, "candidates": [], "rejected": [], "opened": [], "waiting": []}
    if len(st["positions"]) >= CFG["maxTotal"]:
        judg["note"] = "持仓已满6个，本根不开新仓"
        ev.append(judg)
        return ev

    cands = []
    for inst in INSTS:
        if inst in st["positions"] or st["cooldown"].get(inst, 0) > i:
            continue
        dd = ds["d"][inst]
        ff = ds["f"][inst]
        px = dd["c"][i]
        atr = ff["atr1h"][i]
        if atr <= 0:
            continue
        if bm == 0:
            continue
        ch_hi = ff["hi192"][i - 1]
        ch_lo = ff["lo192"][i - 1]
        side = 0
        if px > ch_hi and px > ff["ema672"][i] and bm == 1:
            side = 1
        elif px < ch_lo and px < ff["ema672"][i] and bm == -1:
            side = -1
        if side == 0:
            if bm == 1 and px > ch_hi and not (px > ff["ema672"][i]):
                judg["rejected"].append({"inst": inst, "side": 1, "reason": "突破48h高点，但个币在自身168h EMA下方"})
            if bm == -1 and px < ch_lo and not (px < ff["ema672"][i]):
                judg["rejected"].append({"inst": inst, "side": -1, "reason": "跌破48h低点，但个币在自身168h EMA上方"})
            continue
        ext = (px - ch_hi) / atr if side == 1 else (ch_lo - px) / atr
        if ext > CFG["extAtr"]:
            judg["rejected"].append({"inst": inst, "side": side, "ext": ext, "reason": "突破偏离通道超过1.5×1H ATR，不追"})
            continue
        stop = px - CFG["stopAtr"] * atr if side == 1 else px + CFG["stopAtr"] * atr
        score = abs(px - ff["ema672"][i]) / atr
        risk = abs(px - stop)
        stop_pct = risk / px if px > 0 else float("inf")
        if not math.isfinite(stop_pct) or stop_pct < CFG["minStopPct"] or stop_pct > CFG["maxStopPct"]:
            judg["rejected"].append({"inst": inst, "side": side, "stopPct": stop_pct, "reason": "止损距离不在1.5%~8%"})
            continue
        if side == 1 and stop >= px:
            continue
        if side == -1 and stop <= px:
            continue
        if use_stale and st["stale"].get(inst) == side:
            judg["rejected"].append({"inst": inst, "side": side, "reason": "启动前已突破且一直未回到通道内，不补开，等新的突破"})
            continue
        cands.append({"inst": inst, "side": side, "entry": px, "stop": stop, "risk": risk, "stopPct": stop_pct, "score": score, "ext": ext})

    if not allow_entries:
        for c in cands:
            judg["waiting"].append({"inst": c["inst"], "side": c["side"], "reason": "历史回放不开仓"})
        ev.append(judg)
        return ev

    cands.sort(key=lambda c: -c["score"])
    judg["candidates"] = [{"inst": c["inst"], "side": c["side"], "score": c["score"]} for c in cands]
    for c in cands:
        if len(st["positions"]) >= CFG["maxTotal"]:
            judg["rejected"].append({"inst": c["inst"], "side": c["side"], "reason": "总仓已满6"})
            break
        ss = 0
        cs = 0
        for oi, op in st["positions"].items():
            if op["side"] == c["side"]:
                ss += 1
                if corr(ds["r4h"], c["inst"], oi, i) >= CFG["corrTh"]:
                    cs += 1
        if ss >= CFG["maxSameSide"]:
            judg["rejected"].append({"inst": c["inst"], "side": c["side"], "reason": "同向已满4"})
            continue
        if cs >= CFG["corrMax"]:
            judg["rejected"].append({"inst": c["inst"], "side": c["side"], "reason": "4h相关>=0.55的同向代表已有2个"})
            continue
        st["positions"][c["inst"]] = {
            "side": c["side"], "entry": c["entry"], "stop": c["stop"], "initStop": c["stop"],
            "risk": c["risk"], "stopPct": c["stopPct"], "entryTs": ts, "entryIdx": i,
        }
        judg["opened"].append(c["inst"])
        ev.append({
            "type": "open", "inst": c["inst"], "side": c["side"], "barTs": ts,
            "price": c["entry"], "stop": c["stop"], "stopPct": c["stopPct"],
            "ext": c["ext"], "score": c["score"],
            "reason": ("收盘突破过去48小时高点" if c["side"] == 1 else "收盘跌破过去48小时低点") + "，BTC大周期" + ("偏多" if bm == 1 else "偏空"),
        })
    if not judg["opened"]:
        judg["note"] = "等待：BTC大周期方向矛盾，不开新仓" if bm == 0 else "等待：本根收盘没有符合条件的新突破"
    ev.append(judg)
    return ev


def mark_stale_at_startup(ds, st, i):
    out = []
    for inst in INSTS:
        ff = ds["f"][inst]
        px = ds["d"][inst]["c"][i]
        if px > ff["hi192"][i - 1]:
            st["stale"][inst] = 1
            out.append({"inst": inst, "side": 1})
        elif px < ff["lo192"][i - 1]:
            st["stale"][inst] = -1
            out.append({"inst": inst, "side": -1})
    return out
