#!/usr/bin/env python3
"""Self-evolving strategies: one run = update data → evolve N generations → pick the champion → paper-trade it.

Outputs in <data>/evolve/:
  state.json      full engine state (population, lineage, hall of fame, paper account)
  dashboard.json  what the dashboard's 策略进化 page reads (lineage nodes without genes / curves, to stay small on phones)
  nodes.json      every node's genes, summary and out-of-sample curve; the page loads it when a node is opened
  signals.json    the champion's paper positions, in the format tools/okx_demo_trader.py mirrors to OKX demo

--bar 15m (the 15-minute lab, 2026-12-04): the same run on OKX 15m candles, in <data>/evolve-15m/ (own candle cache,
state, dashboard, nodes and signals; universe.json is shared and only read). Genomes may also draw the 15m timeframe;
fills, stops and targets run on 15m bars. Nothing reads evolve-15m/signals.json yet: the live / demo follower keeps
following evolve/signals.json (the 1H system), and the demo price check is not run (its ranges are only read).
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data as D                      # noqa: E402
import evolution as E                 # noqa: E402
import paper as P                     # noqa: E402
from genome import describe, SPECIES_NAMES, GENES  # noqa: E402


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def previous_last_bar(path):
    """The last bar the previous run replayed: the last point of the paper curve in its dashboard.json (None if unknown).
    Passed to paper.update; with `now` (every run.py run since the NEXT-HOUR RULE) the stamps use the effective bar instead."""
    try:
        return int(json.loads(Path(path).read_text())['paper']['curve'][-1][0])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


GRAPH_KEYS = ('id', 'gen', 'born', 'died', 'species', 'parents', 'how', 'origin', 'fitness', 'qualified', 'train', 'test', 'final', 'test_ok', 'final_ok', 'oos_dd')


def node_view(n, curves=False, slim=False, state=None):
    v = {k: n[k] for k in GRAPH_KEYS if k in n}
    v['genes'] = n['genes']                    # kept even when slim: pages from before nodes.json require genes on every node
    if state is not None:
        v['entry_gate'] = E.entry_gate(n, state=state)
    if slim:                                   # summary and curves live in nodes.json
        return v
    v['summary'] = describe(n['genes'])
    v['test_curve'] = n.get('test_curve', [])[:: max(1, len(n.get('test_curve', [])) // 20)]
    if curves:
        v['train_curve'], v['test_curve'] = n.get('train_curve', []), n.get('test_curve', [])
    return v


def node_details(state):
    keep = ('genes', 'summary', 'test_curve', 'entry_gate', 'oos_dd')
    return dict(schema=1, generation=state['generation'], updated_at=iso(int(time.time() * 1000)),
                nodes={nid: {k: v for k, v in node_view(n, state=state).items() if k in keep} for nid, n in state['nodes'].items()})


def dashboard(state, series, split, obs, paper_view, timing, bar='1H'):
    s = next(iter(series.values()))
    start, cut, mid, end = split
    nodes, champ = state['nodes'], state['champion']
    seated = {m['id'] for m in state.get('team', [])} | {champ}
    return dict(
        schema=1, details='nodes.json', updated_at=iso(int(time.time() * 1000)), generation=state['generation'], population=state['population'],
        stats=dict(state['stats'], population=len(state['population']), elites=E.ELITES, offspring=E.POPULATION - E.ELITES, hall=len(state['hall'])),
        data=dict(instruments=list(series), bar=bar, bars=s.n, train_from=iso(s.ts[start]), train_to=iso(s.ts[cut - 1]),
                  test_from=iso(s.ts[cut]), test_to=iso(s.ts[mid - 1]), final_from=iso(s.ts[mid]), final_to=iso(s.ts[end - 1]),
                  train_share=D.TRAIN_SHARE, test_share=D.TEST_SHARE),
        gate=E.GATE, final_gate=E.FINAL_GATE, volatility=obs, history=state['history'][-500:], timing=timing,
        species_names=SPECIES_NAMES, gene_bounds={k: [v[1], v[2]] if v[0] != 'choice' else v[1] for k, v in GENES.items()},
        nodes=[node_view(n, curves=n['id'] == champ, slim=n['id'] not in seated, state=state) for n in nodes.values()],
        hall=state['hall'], champion=node_view(nodes[champ], curves=True, state=state) if champ in nodes else None,
        champion_since=iso(state['champion_since']) if state.get('champion_since') else None,
        champion_rules=dict(min_tenure_hours=E.MIN_TENURE // 3600_000, streak=E.STREAK, retain=E.RETAIN, margin=E.SWITCH_MARGIN,
                            team_size=E.TEAM_SIZE, species_cap=E.TEAM_SPECIES_CAP, direction_cap=E.TEAM_DIRECTION_CAP,
                            short_tf_seats=E.TEAM_SHORT_TF_SEATS, short_tfs=list(E.SHORT_TFS) + (list(E.LAB_SHORT_TFS) if bar != '1H' else [])),
        entry_rules=dict(streak=E.ENTRY_STREAK, max_dd=E.ENTRY_MAX_DD, generations_per_run=5,
                         note='每个 Actions 运行最多进化 5 代；每个席位各自按代累计守擂、跨运行保留。同一策略连续 5 代留在组合且样本外合格，即可在一次运行内满门槛；样本外失败或退出组合则清零。refresh 不加代。三项全过才开新仓；不过则持仓走完，账户持有现金，不会改用未过关的策略。'),
        team=[dict(node_view(nodes[m['id']], state=state), since=iso(m['since'])) for m in state.get('team', []) if m['id'] in nodes],
        challengers=[dict(id=nid, species=nodes[nid]['species'], fitness=nodes[nid]['fitness'], test=nodes[nid]['test'],
                          streak=state.get('streaks', {}).get(nid, 0), entry_gate=E.entry_gate(nodes[nid], state=state))
                     for nid in state['hall'] if nid not in {m['id'] for m in state.get('team', [])} and nid in nodes][:5],
        paper=paper_view)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--generations', type=int, default=5)
    ap.add_argument('--budget', type=float, default=420, help='seconds; stop breeding early when exceeded')
    ap.add_argument('--reset', action='store_true')
    ap.add_argument('--candles', type=Path, help='candle cache directory (default <data>/evolve/candles; 15m: <data>/evolve-15m/candles)')
    ap.add_argument('--bar', choices=sorted(D.BARS), default='1H',
                    help='base bar: 1H (default, the live system) or 15m (the 15-minute lab, writes <data>/evolve-15m/)')
    args = ap.parse_args(argv)
    t0, now = time.time(), int(time.time() * 1000)
    lab = args.bar != '1H'
    out = args.data / D.out_dir(args.bar); out.mkdir(parents=True, exist_ok=True)
    series = D.load_series(args.data, now, cache_dir=args.candles, bar=args.bar)
    print(f'{len(series)} 个币 · {next(iter(series.values())).n} 根 {args.bar} K 线 · 数据用时 {time.time() - t0:.0f}s')
    split = D.split(series)
    state_path = out / 'state.json'
    if args.reset or not state_path.exists():
        state = E.init_state(seed=now % 1_000_000, series=series, split=split, bar=args.bar if lab else None)
    else:
        state = json.loads(state_path.read_text())
        E.refresh(state, series, split)
    migrants_path = Path(__file__).with_name('migrants.json')
    if migrants_path.exists():
        for nid in E.add_migrants(state, json.loads(migrants_path.read_text()), series, split):
            print(f"旧系统迁入 {nid} · {state['nodes'][nid].get('origin')}")
    obs, rows = None, []
    for _ in range(args.generations):
        obs = D.observe_volatility(series)            # observe first, then breed
        rows.append(E.generation(state, series, split, obs))
        if time.time() - t0 > args.budget:
            break
    obs = obs or D.observe_volatility(series)
    changes = E.choose_team(state, now)
    champion, switched = state['champion'], bool(changes)
    real_universe = (out / 'universe.json').exists()          # offline tests trade a fixed list and have no demo market to compare with
    # NEXT-HOUR RULE (paper.py): every change of this run takes effect on bar C = floor(now, 1 h) + 1 h, read here (after
    # the evolution, seconds before the commit) so the hourly server signals never see it on a bar they already traded.
    # price_off ranges are stamped on their first FILL bar, C + 1 h.
    now_eff = int(time.time() * 1000)
    step = P.bar_ms(series)
    eff = P.effective_bar(now_eff, step)
    if lab:            # the 15-minute lab never stamps the shared universe.json: it only reads the 1H system's ranges
        price_off = json.loads((args.data / 'evolve' / 'universe.json').read_text()).get('price_off', {}) if (args.data / 'evolve' / 'universe.json').exists() else {}
        off_now = {}
    else:
        price_off, off_now = D.price_check(args.data, eff + P.HOUR) if real_universe else ({}, {})
    if off_now:
        print('模拟盘价格偏离真实行情 > 1%，暂停开新仓：' + '、'.join(f"{k.split('-')[0]} {v * 100:+.0f}%" if v is not None else k.split('-')[0] for k, v in off_now.items()))
    paper_view, signals = P.update(state, series, changes, price_off, prev_last=previous_last_bar(out / 'dashboard.json'), now=now_eff)
    exits = paper_view.pop('exits', {})
    # PRICE_OFF LIVE (paper._price_off_live): signals refused only by the demo price check, for the OKX live follower only
    price_off_live, price_off_live_exits = paper_view.pop('price_off_live', {}), paper_view.pop('price_off_live_exits', {})
    E.prune(state)
    timing = dict(seconds=round(time.time() - t0, 1), generations=len(rows), switched=switched, changes=[dict(slot=c[0], old=c[1], new=c[2], reason=c[3]) for c in changes],
                  effective_bar=iso(eff))
    state_path.write_text(json.dumps(state, separators=(',', ':')))
    (out / 'dashboard.json').write_text(json.dumps(dashboard(state, series, split, obs, paper_view, timing, bar=args.bar), ensure_ascii=False, separators=(',', ':')))
    (out / 'nodes.json').write_text(json.dumps(node_details(state), ensure_ascii=False, separators=(',', ':')))
    (out / 'signals.json').write_text(json.dumps(dict(updated_at=iso(now), champion=champion, team=[m['id'] for m in state.get('team', [])],
                                                  instruments=list(series), positions=signals, exits=exits,
                                                  price_off_live=price_off_live, price_off_live_exits=price_off_live_exits), indent=1))
    for r in rows:
        print(f"第 {r['gen']} 代 · 波动 {r['regime']} ({r['vol']}) · 最佳适应度 {r['best']} · 平均 {r['mean']} · 合格 {r['qualified']} · 新生 {r['born']} · 淘汰 {r['killed']}")
    for c in changes:
        print(f"席位 {c[0] + 1}: {c[1] or '空'} → {c[2]}（{c[3]}）")
    print(f"本轮改动从 {iso(eff)} 这根 K 线起生效（收盘出信号，{iso(eff + step)} 开盘成交）· 待生效 {len(paper_view.get('scheduled') or [])} 项")
    print(f"冠军组合 {[m['id'] for m in state.get('team', [])]} · 领头 {champion} · 纸面权益 {paper_view['equity']} · 用时 {timing['seconds']}s")


if __name__ == '__main__':
    main()
