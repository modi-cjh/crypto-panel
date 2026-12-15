# UG-115 回滚（2026-12-15，用户语音要求，保留两个 4% 上限）

用户 2026-12-15 18:44（UTC+7）在语音里要求回滚 UG-115（PR #141，合并提交 5e06f97），只保留两个单笔上限为 4%。

## 回滚后的状态（与 7920e2b / PR #140 相同，除两个上限外）

| 项目 | 值 |
|---|---|
| BTC 168h 趋势过滤 | `BTC_TREND_FILTER = True`，只顺 BTC 168h 均线方向开新仓，逆势 / K 线拿不到 = 不开（UG-111 拦截模式） |
| 止损 | 进化信号的 stop_atr × ATR14（PRICE_OFF LIVE 用真实 K 线 ATR） |
| 入场 | 只看进化信号（没有 4H RSI / 突破条件） |
| 仓位 | 策略风险基因 5–10%（主流币 ×2、按保证金计算），再被下面两个上限夹住 |
| 交易程序单笔亏损上限 `TRADER_MAX_LOSS_FRAC` | **0.04**（7920e2b 为 0.02，用户 2026-12-15 调高后保留） |
| AI 审批单笔上限 `OKX_AI_GATE_RISK`（代码默认 + 服务器 ai-supervisor.env） | **0.04**（7920e2b 为 0.02） |
| 25% 日亏硬停、AI 审批、实时盯盘、15 分钟扫描 | 不变 |

风险：单笔 4%，连亏 3 笔最多约 −12%（2% 时约 −6%）。

## 改动

- `tools/okx_demo_trader.py`、`tools/ai_supervisor.py`：恢复为 7920e2b，只把 `TRADER_MAX_LOSS_FRAC` 和 `GATE_DEFAULTS['risk']` 默认值改为 0.04（注释写明是用户 2026-12-15 调高）。
- 测试：删除 `tests/test_ug115_high_yield.py`；`tests/ug111_legacy.py` 恢复为 7920e2b；`tests/test_ug111_entry_filter.py` 恢复 UG-111 拦截模式测试，2% 断言改为 4%（3 笔连亏 ≤ 12%）；`tests/test_daily_stop_sizing.py` 里 AI 审批上限断言 0.02 → 0.04。
- 服务器 `/etc/modi-okx-live/ai-supervisor.env`：`OKX_AI_GATE_RISK=0.04`。
- UG-115 期间用波段止损开的仓：没有（UG-115 上线期间没有新开仓）。

## 再回到 UG-115（如需要）

服务器上，root：

```
for r in modi-okx-live modi-okx-readapi; do git -C /opt/$r checkout 5e06f97 -- tools/okx_demo_trader.py tools/ai_supervisor.py; done && systemctl daemon-reload && systemctl restart modi-okx-readapi
```

（env 文件两种版本都是 `OKX_AI_GATE_RISK=0.04`，不用改。）回滚前的 UG-115 文件备份为 `/root/<文件名>.<仓库>.bak-pre-ug115revert-<UTC 时间戳>`。
