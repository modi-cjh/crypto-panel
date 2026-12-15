# UG-115 高收益改造（2026-12-15，用户语音批准，风险由用户承担）

> 已于 2026-12-15 18:44（UTC+7）按用户要求回滚，只保留两个 4% 上限，见 docs/ug115-revert.md。

用户 2026-12-15 18:04（UTC+7）在语音里明确批准执行「OKX 机器人高收益改造方案」五步，并要求 AI 审批的单笔风险上限与交易程序一致。范围取用户给出区间的下限（单笔上限 4%、单笔目标风险 2%）。手动 ETH-USDT-SWAP 100× 多单及其止损条件单、总开关、暂停 / 停机标记、25% 日亏硬停、AI 审批、实时盯盘、15 分钟扫描都不改。

## 参数

| 项目 | UG-111 基准（7920e2b） | UG-115 |
|---|---|---|
| BTC 168h 趋势（`BTC_TREND_MODE`） | `block`：逆势 / 未知 = 不开仓 | `halve`：逆势、持平或 K 线拿不到 = 单笔目标风险 × 0.5（`COUNTER_TREND_RISK_FACTOR`），不拦截 |
| 交易程序单笔亏损上限（`TRADER_MAX_LOSS_FRAC`） | 0.02 | **0.04** |
| 单笔目标风险（`TARGET_RISK_FRAC`） | 策略风险基因 5–10%（主流币 ×2、按保证金计算），再被 2% 上限夹住 | **0.02**（逆势 0.01），按止损距离计算张数；不再用风险基因、主流币加倍和按保证金计算。同向拥挤减半、纸面 risk_factor、AI 监督缩仓仍只会再缩小 |
| AI 审批单笔上限（`OKX_AI_GATE_RISK`，代码默认 + ai-supervisor.env） | 0.02 | **0.04**（上限仍夹在 0.05 以内） |
| 入场条件 | 进化信号 + 趋势过滤 | 进化信号 + 本币**已收盘 4H K 线**：多单 RSI(14, Wilder) < 30 且最后收盘 > 前 3 根最高价；空单 RSI > 70 且最后收盘 < 前 3 根最低价。两条都满足才开；K 线缺失 / 断档 / 过期 = 不开 |
| 止损 | 进化信号的 stop_atr × ATR14 | **波段止损**：多单 = 最近 12 根已收盘 4H 最低价 × (1 − 0.002)；空单 = 最高价 × (1 + 0.002)。在入场价错误一侧或拿不到 = 不开 |
| 止盈 | 纸面 tp | 入场价 ± 信号 target_rr × 波段止损距离（execution.take_profit），≤ 0 时不挂止盈 |
| 跟踪止损 | R = min(纸面距离, 实盘距离)，纸面止损更紧时跟纸面 | 保留保本 / 跟踪机制；UG-115 开的仓（`stop_rule='swing'`）R = 波段止损距离，不再被纸面 ATR 止损 / 纸面 tp 拉回 |

常量（`tools/okx_demo_trader.py`）：`RSI_PERIOD=14`、`RSI_LONG_MAX=30`、`RSI_SHORT_MIN=70`、`RESIST_LOOKBACK=3`、`SWING_LOOKBACK=12`、`SWING_BUFFER=0.002`、`ENTRY_BAR='4H'`、`ENTRY_MIN_BARS=60`（Wilder RSI 预热，连续已收盘根数）、`ENTRY_FETCH_BARS=100`。总开关：`UG115_RULES=True`。

## 执行顺序（open()）

1. AI 暂停 / 运行时暂停 / 价格检查（不变）。
2. UG-115：拉本币 4H K 线（每轮每币一次，公共接口），判断 RSI + 突破，算波段止损和止盈；不满足 → 记录跳过原因 `entry_rsi_not_met` / `entry_breakout_not_met` / `swing_stop_wrong_side` / `entry_4h_unavailable`，不问 DeepSeek。
3. 止损太近（< 0.2%）检查、止盈检查、规格、币种杠杆上限（不变）。
4. BTC 趋势：`halve` 模式下逆势 / 未知只减半。
5. AI 审批（DeepSeek，不变；单笔上限 4%）。
6. 目标风险 2% × 趋势系数 × 拥挤 / risk_factor / AI 缩仓 → 按止损距离算张数 → AI 审批夹紧 → 交易程序 4% 上限 → 全仓强平检查 → 25% 日亏硬停（最后一道，不变）。

开仓记录新增 `stop_rule: swing`、`entry_4h`（rsi / last_close / level / swing / bar），逆势时 `btc_trend`、`trend_risk_factor: 0.5`。

## 理由与风险（如实）

- 这是用户主动要求的高风险方案。UG-111 的只读分析显示：过去 30 天逆 BTC 趋势的 5 笔多单全部亏损（−25.63U），顺势信号胜率约 84%、逆势约 30%；趋势过滤 + 2% 上限的回放每笔 +0.84U。UG-115 重新放进逆势单（风险减半）。
- 单笔上限 4%：连亏 3 笔最多约 −12%，超过之前「3 笔 ≤ 8%」的目标。
- 新入场条件（超卖 + 突破前 3 根高点）同时满足的情况很少，开仓会明显变少；尚无该规则的回测，上线后要按周统计实际期望。
- 手动 ETH 100× 多单与机器人共用全仓保证金，仍是账户最大风险。

## 回滚

部署前每个改动文件都备份为 `/root/<文件名>.<仓库>.bak-pre-ug115-<UTC 时间戳>`，ai-supervisor.env 备份为 `/root/ai-supervisor.env.bak-pre-ug115-<UTC 时间戳>`，两个仓库的 HEAD 记在 `/root/<仓库>.HEAD.bak-pre-ug115-<UTC 时间戳>`（7920e2b）。

一键回滚（服务器上，root）：

```
for r in modi-okx-live modi-okx-readapi; do git -C /opt/$r checkout 7920e2b -- tools/okx_demo_trader.py tools/ai_supervisor.py; done && cp /root/ai-supervisor.env.bak-pre-ug115-<UTC 时间戳> /etc/modi-okx-live/ai-supervisor.env && systemctl daemon-reload && systemctl restart modi-okx-readapi
```

只想部分回滚：`BTC_TREND_MODE='block'` 恢复 UG-111 趋势拦截；`UG115_RULES=False` 关闭 4H 入场条件、波段止损和 2% 目标风险（回到风险基因 + ATR 止损）；`TRADER_MAX_LOSS_FRAC=.02` 和 `OKX_AI_GATE_RISK=0.02` 恢复 2% 上限。已用波段止损开的仓回滚后按纸面信号管理（纸面止损更紧时会收紧）。
