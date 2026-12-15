# OKX 实盘跟单（新加坡服务器）

实盘就是原来的 OKX 模拟盘跟单程序 `tools/okx_demo_trader.py`，只是切换了模式：

| 环境变量 | 取值 | 作用 |
| --- | --- | --- |
| `OKX_TRADING_MODE` | `demo`（默认）/ `live` | `demo` 每个请求带 `x-simulated-trading: 1`，状态在 `<data>/okx_demo/`；`live` 去掉该请求头、走真实账户，状态在 `<data>/okx_live/`（两边状态互不读取，混用会拒绝运行）。 |
| `OKX_DRY_RUN` | 实盘默认开 | `live` 时**只有精确等于 `0` 才会真实下单**；不写、写 `1`、`false`、`off` 等都按 dry-run。dry-run 只读账户、把“本来会下的单”写进 `okx_live/dry_run_preview.json`，不发任何订单——OKX 客户端本身会拒绝所有非 GET 请求。 |
| `OKX_API_KEY` / `OKX_API_SECRET` / `OKX_API_PASSPHRASE` | 实盘密钥 | 只从环境变量读取，经 stdin 交给 curl，不打印、不写日志、不写文件。 |

实盘与 OKX 模拟盘跟单共用 `tools/okx_demo_trader.py` 的同一套常量，不另设参数：全仓、强制交易所止损、止盈由基因决定、杠杆 1–20× 再受币种上限、单笔风险 5–10%（`RISK_RANGE = (.05, .10)`，缺风险时默认 5%；主流币加倍仍 ≤ 10%，`MAX_TRADE_RISK = .10`）、同方向最多 20 仓、同方向合计风险不设上限、同向已开不到 10 仓按满风险 / ≥10 仓下一单减半（`CROWD_STEPS = ((10, .5),)`）、日亏 25% 停手、扫描信号列表前 50 个币、只跟冠军组合的信号。`LEADER_RISK` 跟随 `MAX_TRADE_RISK` 为 10%（只是上限）。纸面与进化（`tools/evolve/`）使用同样的 5–10% / 单笔 10% / 满 10 仓减半（2026-11-20 由 5–20% / 20% 下调），信号来源与跟单规则一致。移动止损 / 风险系数（2026-11-21）：浮盈 ≥ 0.5R 起移动止损，R = min(纸面 dist, 实盘 |入场 − 初始止损|)（state 里 `init_stop` / `live_dist`，旧记录用纸面 dist）；同冠军同 K 线同向合并风险与新任 / 离任席位半风险由纸面算出，经 signals.json `risk_factor` 乘到实盘风险上（缺省 1，可低于 5%）。

额外的实盘保护：

- 在 GitHub Actions（`GITHUB_ACTIONS=true`）或 `runtime/` 常驻服务里以 `live` 启动会直接拒绝。GitHub 上的定时任务继续跑模拟盘，不受影响。
- 实盘只跟随 `evolve/signals.json`，文件缺失或 `updated_at` 超过 9 小时（每小时信号模式 `OKX_SIGNAL_MODE=hourly`：2 小时 15 分）就不操作（交易所止损仍在）；不会退回已退役的旧策略引擎。
- 新的实盘状态默认暂停：即使关掉 dry-run，也要再明确执行一次 `resume` 才会开新仓。
- 冒烟测试 `okx_demo_smoke.py`（会真实开平一笔 BTC）只允许在模拟盘运行。
- 密钥开了提现权限会拒绝运行（原有检查）。

## 运行方式

- 进化与信号仍由 GitHub Actions 每 4 小时生成，发布到公开的 `paper-data` 分支。
- 服务器上的 `okx-live.timer` 每 15 分钟（:11 / :26 / :41 / :56 UTC，2026-12-15 起；原为每小时 :50）运行一次 `okx-live@run.service`：先用 `tools/fetch_signals.py` 下载并校验 `evolve/signals.json`，再运行跟单程序。没有新信号的那几次只核对止损、平仓和日亏停手。见下文“每 15 分钟扫描”。
- 实盘账户摘要只保存在服务器 `/var/lib/modi-okx-live/okx_live/`，**不会**发布到 `paper-data` 或公开看板。

## 每 15 分钟扫描（2026-12-15）

`okx-live.timer` 由每小时 :50 改为 **:11 / :26 / :41 / :56（UTC）**；每小时信号模式下 `okx-signals.service`（H:01:30）跑完仍用
`OnSuccess=` / `OnFailure=` 触发一次 `okx-live@run`（约 H:02），合计每小时 5 次、间隔 6–15 分钟。时间这样选：每小时信号的整个时间窗
（H:01:30 起，K 线截止 H:05、看门狗 H:09:30）里定时器不启动，避免和信号脚本（峰值约 409 MiB）同时占内存；避开新闻 :20、AI 节点状态 :55，
与 AI 监督员（:03 / :13 / … / :53）错开 2–3 分钟。所有触发都是同一个 `okx-live@run.service`：systemd 不会同时跑两次，跟单程序另持
`/var/lib/modi-okx-live/.trader.lock`（不同实例也互斥，最多等 240 秒）。跟单本身从不 push 到 GitHub；看板数据仍由本地机器的 `live_sync.py` 每小时推送一次。

扫描变频繁不会比以前多开仓、也不会推迟以前下一轮就会开的单（`tools/ai_supervisor.py` 的 15-MINUTE SCANS）：

- **每轮的限制和以前完全一样**：每轮最多批准 `OKX_AI_GATE_MAX_NEW` 单、模型给的 `order_count`（本轮取最小）、每轮模型调用 ≤ 8 次 / 150 秒，
  每次运行都重新开始。所以以前在 01:01 因 `ai_round_limit` 没轮到、要等 01:50 那一轮的信号（例如 MAGIC），现在最晚在下一次 15 分钟扫描就会被审批。
  配置值不变。
- **另加滚动 60 分钟上限**（不是 UTC 整点清零）：任意 60 分钟内最多批准 2 × `max_new` 单（默认 6）、最多调用模型 16 次（= 2 × 8）。
  以前一小时两轮（约 H:02 和 H:50），任意 60 分钟里最多两轮，所以以前也最多 2 × `max_new`；用滚动窗口是因为按整点清零时
  H:56 和 H+1:02 可以各用满一小时额度（6 分钟内 4 × `max_new`），以前不可能。超过时跳过原因 `ai_gate_hourly_cap`，不问模型。
- 同一个信号（`币种|开仓时间`）60 分钟内最多问模型 2 次。模型审过的信号 60 分钟内：
  - 拒绝 = 最终，任何情况都不会从缓存开仓（照旧）；
  - 批准但没开（`ai_round_limit` / `ai_zero_ratio` / 上限 / 后续检查没过）= 之后的扫描**沿用原批准和夹紧后的尺寸**（日志 `ai_cached=true`，
    journal `model_called=false`），不再问模型；开之前照常重新检查最多 6 仓 / 同向 4 仓 / 每轮批准数与 `order_count` / 60 分钟上限 / 25% 日亏硬停 /
    严重异动，跟单再按距硬停的剩余与当前风险定尺寸；
  - 输入明显变化（价格相对上次询问移动 ≥ 0.5 × 止损距离、信号止损移动 ≥ 0.1 × 止损距离、盘中异动级别变化、标注该币的新新闻）= 重新问模型，旧批准不再使用。
  - 在问模型之前就被跳过的信号（例如本轮 `ai_round_limit`）没有决定，之后的扫描正常审批。
- 记录在 `okx_live/ai_supervisor/gate_hourly.json`（批准 / 调用时间戳与各信号的最近决定，只保留 60 分钟；dry-run 用 `gate_hourly.dry.json`，
  预演不占实盘预算）；文件缺失 / 损坏 / 旧格式 = 空记录。
- 不变：总开关、paused / halted、单笔风险上限、杠杆、最多 6 仓 / 同向 4 仓 / 每轮 3 单的数值、25% 日亏硬停、人工仓位从不动。
- 移动止损仍只按已收盘 1H K 线计算，一小时内多次扫描不会重复改单；反向信号平掉接管仓后“等一轮”现在是约 15 分钟。

安装（服务器上，代码已合并到 master 之后）：

```bash
sudo git -C /opt/modi-okx-live pull --ff-only
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-live.timer /etc/systemd/system/okx-live.timer
sudo systemctl daemon-reload
sudo systemctl restart okx-live.timer
systemctl list-timers okx-live.timer okx-signals.timer     # NEXT 应是 :11 / :26 / :41 / :56 之一
journalctl -u okx-live@run --since -1h | grep -E 'ai_cached|ai_round_limit|ai_gate_hourly_cap'   # 观察：同一信号 60 分钟内只问一次
sudo -u modi-live cat /var/lib/modi-okx-live/okx_live/ai_supervisor/gate_hourly.json
```

回退到每小时 :50（代码不用回退：每轮的限制与以前相同，两轮之间相隔 ≥ 12 分钟时 60 分钟上限也不会比以前更严）：

```bash
sudo tee /etc/systemd/system/okx-live.timer >/dev/null <<'UNIT'
[Unit]
Description=MODI OKX live mirror, hourly

[Timer]
OnCalendar=*-*-* *:50:00 UTC
Persistent=false
Unit=okx-live@run.service

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload && sudo systemctl restart okx-live.timer
```

## 每小时信号（可选，默认不启用）

### 新信号立即跟单（信号监视，okx-signal-watch）

以前跟单只在 `okx-live.timer` 的每小时 :50 运行，GitHub 发布的新信号平均要等约 32 分钟（最长近 1 小时）。
`tools/signal_watch.py`（`okx-signal-watch.service`，用户 `modi-live`，**不读密钥文件**）每 30 秒做一次 `git ls-remote`
（只读、几百字节，不占 GitHub REST API 额度、从不 push）。`paper-data` 有新提交时下载**该提交**的 `evolve/signals.json`
（避开分支地址最多 5 分钟的 CDN 缓存），格式正确、比上次触发的更新、没过期才写 `/var/lib/modi-okx-watch/trigger`；
`okx-signal-watch.path` 随即启动 `okx-live@run.service`——和 :50 完全同一个单元，所以开仓开关（paused）、DeepSeek AI 开仓审批、
25% 日亏硬停、信号新鲜度等全部照旧。`fetch_signals.py` 会按 `/var/lib/modi-okx-watch/latest.json` 的提交下载（只会更新、不会更旧）。
同一个信号只触发一次（按 updated_at 去重，重启后也记得）；systemd 不会同时跑两个 `okx-live@run`，跟单程序另持
`/var/lib/modi-okx-live/.trader.lock`（不同实例也互斥，最多等 240 秒，否则本轮不操作）。若跟单副本 2 分钟后仍是旧信号，最多再触发 3 次。
出错时退避（60 秒起翻倍到 15 分钟），什么都不做；:50 定时器保留为兜底。

```bash
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-signal-watch.service /opt/modi-okx-live/deploy/live/okx-signal-watch.path /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now okx-signal-watch.service okx-signal-watch.path
journalctl -u okx-signal-watch -n 20          # 每次触发一行
sudo systemctl disable --now okx-signal-watch.path okx-signal-watch.service   # 回到只有 :50
```

剩下的延迟主要在**信号本身**：`paper-trading.yml` 的 cron 是每 4 小时（:17），但 GitHub 的定时任务经常推迟或丢弃，实际大约一天两次、时间不固定。
要更快更稳，下一步是 `okx-signals.service` 的服务器每小时信号（H:01:30，见 docs/shadow-run-plan.md）；切到 hourly 模式后不需要本监视器。

`okx-signals.service` / `.timer`（正式）与 `okx-signals-shadow.service` / `.timer`（影子）在 H:01:30 运行 `tools/evolve/signals_hourly.py`：只用公共数据重放 GitHub 已发布的纸面账户，不读 `okx-live.env`（`/etc/modi-okx-live` 对它不可见）、不持有密钥，以独立的低权限用户 `modi-signals` 运行，状态在 `/var/lib/modi-okx-signals/`。影子只写 `signals.shadow.json`、不触发跟单；正式单元写 `signals.json` 并以 `OnSuccess=` / `OnFailure=` 触发 `okx-live@run`。只有安装 drop-in `okx-live-hourly.conf`（`OKX_SIGNAL_MODE=hourly`）后，跟单才改用本地每小时信号（2 h 15 min / 2 h）；不装就是现状（GitHub 信号，9 h / 5 h），`okx-live@.service` 本身没有改。hourly 模式下信号过期时 `okx-live@run` 不运行，但 `okx-live@pause`（只设置暂停，不按过期信号管理仓位）和 `okx-live@snapshot` 照常，`okx-live-stop` 始终可用。安装、影子 2–3 天、对账、验收、切换与回退：[`docs/shadow-run-plan.md`](../../docs/shadow-run-plan.md)。

## 部署步骤（Ubuntu 24.04，139.180.146.42）

> 只能在这台服务器上操作：实盘 API Key 绑定它的 IP。以下命令都在服务器上执行。

1. **创建 OKX 实盘 API Key**：权限只勾“读取”和“交易”，**不要勾“提现”**；IP 白名单只填 `139.180.146.42`。账户切到“合约模式”（单币种保证金或以上）。

2. **安装代码与用户**（Python 3.12 与 curl 为系统自带；工具只用标准库，不需要 venv）：

   ```bash
   sudo apt-get install -y git curl python3
   sudo useradd --system --home /var/lib/modi-okx-live --shell /usr/sbin/nologin modi-live
   sudo git clone https://github.com/modi-cjh/crypto-panel.git /opt/modi-okx-live
   sudo chown -R root:root /opt/modi-okx-live && sudo chmod -R a+rX,go-w /opt/modi-okx-live
   ```

   之后更新代码：`sudo git -C /opt/modi-okx-live pull --ff-only`（只拉 `master`，即审过、合并后的版本）。

3. **写环境文件**（密钥只在这里，root 所有、0600）。用 `sudoedit` 填写，不要用 `echo 密钥 >>`（会进 shell 历史）：

   ```bash
   sudo install -d -m 700 /etc/modi-okx-live
   sudo install -m 600 -o root -g root /opt/modi-okx-live/deploy/live/okx-live.env.example /etc/modi-okx-live/okx-live.env
   sudoedit /etc/modi-okx-live/okx-live.env      # 填三项密钥；保持 OKX_TRADING_MODE=live、OKX_DRY_RUN=1
   ```

   systemd 以 root 读取该文件后把变量交给服务进程；服务用户 `modi-live` 读不到文件本身。不要把这个文件复制进仓库目录，也不要发到聊天、PR 或截图。

4. **安装 systemd 单元**：

   ```bash
   sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-live@.service /opt/modi-okx-live/deploy/live/okx-live.timer \
     /opt/modi-okx-live/deploy/live/okx-live-stop.service /opt/modi-okx-live/deploy/live/okx-live-check.service /etc/systemd/system/
   sudo systemctl daemon-reload
   ```

5. **只读检查密钥**（不下单）：

   ```bash
   sudo systemctl start okx-live-check && journalctl -u okx-live-check -n 20 --no-pager
   ```

   应看到“✅ 密钥有效，已连上 OKX 实盘”、权限不含 withdraw、合约模式和 USDT 余额。

6. **dry-run 观察**（默认状态，不下单）：

   ```bash
   sudo systemctl start okx-live@run && journalctl -u okx-live@run -n 50 --no-pager
   sudo cat /var/lib/modi-okx-live/okx_live/dry_run_preview.json
   sudo systemctl enable --now okx-live.timer      # 每小时继续 dry-run，观察一段时间
   ```

   日志第一行是“OKX 实盘 · dry-run（只读账户、记录意图，不发送任何订单）”。核对 preview 里的 `open` / `skip`：币种、方向、张数、杠杆、止损与模拟盘同一信号的结果一致，再进入下一步。

## 从 dry-run 切换到真实下单

1. `sudoedit /etc/modi-okx-live/okx-live.env`，把 `OKX_DRY_RUN=1` 改为 `OKX_DRY_RUN=0`。
2. 下一次运行（或 `sudo systemctl start okx-live@run`）日志变为“OKX 实盘 · 真实下单”，并创建 `okx_live/state.json`，**仍处于暂停**，只管理、不开新仓。
3. 确认后恢复：`sudo systemctl start okx-live@resume`。此后定时任务按信号真实下单。

## 暂停、全部平仓、退回 dry-run

```bash
sudo systemctl start okx-live@pause          # 停止开新仓，已有仓位继续由程序管理止损 / 平仓（需 OKX_DRY_RUN=0 才会保存）
sudo systemctl start okx-live-stop           # 平掉程序自己开的全部仓位并暂停（人工仓位不动）；需 OKX_DRY_RUN=0
sudo systemctl disable --now okx-live.timer  # 停止定时运行
```

- 退回 dry-run：先 `okx-live-stop` 平仓（或确认程序没有持仓），再把 `OKX_DRY_RUN` 改回 `1`。dry-run 下程序不会管理已有仓位的平仓（只读），交易所止损仍在。
- 服务器断网 / 宕机时程序无法操作，只能依赖已挂在交易所的止损，并通过 OKX App / 网页人工处理。
- 在程序持有的币上**不要手动开同方向仓**：程序按币种和方向识别自己的仓位，平仓会连同手动部分一起平。其它币上的人工仓位不受影响。

## 接管一个人工仓位（OKX_ADOPT，可选，默认不启用）

默认（变量不设或为空）行为与之前完全相同：人工仓位只显示、不管理。设置后，程序只接管**列出的那一个**仓位（instId + posSide，配置了 posId 时还要 posId 相同），其它人工仓位照旧不动。

```bash
sudoedit /etc/modi-okx-live/okx-live.env     # 加一行（整段 JSON 用单引号；r_dist 由仓位所有人决定，下面只是示例）
OKX_ADOPT='[{"inst":"BTC-USDT-SWAP","posId":"4121814466832101378","posSide":"long","side":1,"stop":62300,"algoId":"4125258999062327297","r_dist":1500}]'
```

- 字段：`stop` = 止损底线（交易所止损永远不会比它更松）；`algoId` = 已挂的止损单；`r_dist` = 1R 的价格距离（移动止损用；缺失或无效时只保护底线、不移动，日志记一次 `adopt_no_r_dist_no_trail`）。无效的条目会被忽略，不会接管任何仓位。
- 每轮：仓位消失 → 记为完成（`closed_on_exchange`，`strategy: adopted`），同一 posId 不再接管；找不到止损单 → 先按当前止损（不低于底线）补挂 reduce-only、closeFraction=1 的条件止损，只有价格已越过止损才市价平；纸面在接管之后出现该币**反方向**新信号 → `close-position` 平掉（`reverse_signal`），同一轮不开反向仓，下一轮按正常规则跟随；否则按策略仓同一套移动止损（浮盈 ≥ 0.5R 后止损 = 接管后收盘 1H K 线最高价 − 1R），只用 `amend-algos` 改原止损单、只收紧；改单失败只记错误，原止损不动。程序从不调用撤单接口、不改杠杆 / 保证金模式 / 数量。
- 不算策略仓：不计入同向 20 单与拥挤降风险，不是第一名；全仓开仓检查仍按人工仓位计入它的保证金。日亏 25% 硬停**不会**平掉它（交易所止损仍在）；`okx-live-stop`（全部平仓并停止）和 `okx-live@flatten` **会**平掉它；`pause` 时与策略仓一样继续移动止损。
- 验证：`sudo systemctl start okx-live@dry-run` 后看 `okx_live/dry_run_preview.json` 里有 `adopt` 一行；正式运行后 `state.json` 的 `mirrored` 中有 `adopt|BTC-USDT-SWAP|4121814466832101378`（`adopted: true`），`summary.json` 的该持仓 `ours: true, adopted: true`。
- 回退：删掉 `OKX_ADOPT` 一行即可。下一轮该条记录改为 `released`（日志 `adopt_release`），不向交易所发任何请求，仓位和当时的止损原样交还人工；之后不再移动止损、不按信号平仓。重新加回变量会重新接管（以当时的均价、底线和止损为准）。`okx-live-stop` 不读这个变量，按 state 里仍为 open 的接管记录处理。

## AI 监督员（DeepSeek，可选，默认不启用）

`tools/ai_supervisor.py` 让 DeepSeek 盯着实盘账户和行情，**只能让系统更保守**：提醒、暂停开新仓（30–360 分钟，到期自动解除）、把新开仓风险降到 ×0.5 / ×0.25（60–720 分钟）。它不会开仓、平仓、改止损或杠杆，也不能解除你手动设的暂停；已有仓位的止损 / 移动止损照常。完整设计：[`docs/llm-supervisor-plan.md`](../../docs/llm-supervisor-plan.md)。

- 每 10 分钟先做代码预筛（`live_alert` 的告警、BTC 15 分钟 ±3% / 1 小时 ±5%、持仓 15 分钟逆向 ≥ 1R、资金费率 ≥ 0.1%、同向 ≥ 15 仓、日亏 ≥ 15%、7 日回撤 ≥ 20%）；每小时例行调用一次模型，有新的 2 / 3 级触发时立即调用（同一触发 1 小时内只调用一次，每天最多 80 次）。
- 模型输出必须是 JSON，再经代码校验：动作白名单按模式、信心 < 60 或理由没有引用具体数字 → 只提醒、24 小时内 AI 暂停累计 ≥ 12 小时 → 只提醒；解析失败 / 调用失败 / 没有密钥 → 不干预。
- 跟单程序只在 `okx-live.env` 设置了 `OKX_AI_LATCH` 时才读开关文件；文件缺失或损坏 = 无影响。被 AI 暂停时日志为 `skip … reason=ai_paused`，降风险时开仓记录带 `ai_risk_scale`。
- 会把账户权益、持仓、最近成交和报错摘要发给 DeepSeek；不会发送任何密钥。监督员服务不加载 `okx-live.env`，OKX 密钥对它不可见；跟单服务 `okx-live@` 另外加载 `ai-supervisor.env`（可选），开仓审批才拿得到 DeepSeek 密钥。
- 文件：`/var/lib/modi-okx-live/okx_live/ai_supervisor/`（`latch.json` 开关、`status.json` 状态、`journal.jsonl` 每次调用的输入 / 输出 / 校验结果、`memory.json` 复盘教训、`review.json` 最近一次复盘）。`summary.json` 里多一个 `ai_supervisor` 字段（模式、最近决策、暂停到期时间）。

启用（建议先 `shadow` 跑 1–2 周看 `journal.jsonl`，再改 `notify` → `pause` → `risk`）：

```bash
sudo install -m 600 -o root -g root /opt/modi-okx-live/deploy/live/ai-supervisor.env.example /etc/modi-okx-live/ai-supervisor.env
sudoedit /etc/modi-okx-live/ai-supervisor.env       # 填 DEEPSEEK_API_KEY；OKX_AI_SUPERVISOR=shadow；要 AI 审批开仓就保留 OKX_AI_GATE=1，否则删掉
sudoedit /etc/modi-okx-live/okx-live.env            # 去掉 OKX_AI_LATCH 那一行的注释（pause / risk 模式才需要，shadow 可不设）
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-ai-supervisor@.service /opt/modi-okx-live/deploy/live/okx-ai-supervisor.timer \
  /opt/modi-okx-live/deploy/live/okx-ai-review.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo -u modi-live env OKX_AI_SUPERVISOR=shadow python3 /opt/modi-okx-live/tools/ai_supervisor.py --data /var/lib/modi-okx-live --print-prompt   # 先看看会发什么
sudo systemctl enable --now okx-ai-supervisor.timer okx-ai-review.timer
```

服务器需要能访问 `api.deepseek.com`（HTTPS 出站）。

日常：

```bash
sudo tail -n 5 /var/lib/modi-okx-live/okx_live/ai_supervisor/journal.jsonl     # 最近的判断与理由
sudo systemctl start okx-ai-supervisor@check                                     # 立即检查一次
sudo -u modi-live python3 /opt/modi-okx-live/tools/ai_supervisor.py --data /var/lib/modi-okx-live --clear   # 立即解除 AI 暂停 / 降风险，6 小时内不再生效
```

关闭：`OKX_AI_SUPERVISOR=off`（下一轮清空开关文件）或删掉 `okx-live.env` 里的 `OKX_AI_LATCH`（跟单程序立即完全忽略 AI），再 `sudo systemctl disable --now okx-ai-supervisor.timer okx-ai-review.timer`。

### AI 开仓审批（OKX_AI_GATE=1）

开启后，进化策略发出的每个新开仓信号（含 price_off_live）都要先经过 DeepSeek 批准才下单。实盘总开关关闭时，跟单器与独立的 `okx-ai-supervisor@` 定时任务都会跳过 AI 检查和复盘；开关缺失时保持旧配置行为，内容损坏时按关闭处理。流程：代码照常做完所有检查（价格、止损距离、止盈、规格、杠杆上限）→ 先看数量上限（程序持仓 ≥ 6、同方向 ≥ 4、本轮已批准 3 单或已达模型给的 order_count、或 60 分钟内已批准 6 单 → 不问、不开；同一信号 60 分钟内模型审过且输入无明显变化 → 不再问（批准未开的沿用原批准），见“每 15 分钟扫描”）→ 把这一单（币种、方向、入场 / 止损 / 止盈、盈亏比、策略、信号时长）、账户（权益、当日盈亏、已有持仓的方向与浮动 R）、该币与 BTC 的 15m / 1H / 4H / 24H 涨跌和资金费率、复盘教训发给 DeepSeek → 只有 `approve` 且信心 ≥ 60 且理由引用了具体数字才开。

- **止损 / 止盈 / 杠杆仍由代码计算**，AI 不能改；批准的单子亏到止损最多 `OKX_AI_GATE_RISK`（默认 2%）× 权益（再乘纸面的 `risk_factor` 和监督员的降风险系数），主流币不再翻倍，只会比策略原尺寸小。
- **AI 拒绝** = 这个信号不再跟（日志 `skip … reason=ai_rejected`，带 `ai_confidence` / `ai_reason`）；**AI 不可用**（没密钥、报错、超时、格式不对、本轮 8 次 / 150 秒用完）= 这一轮不开（`reason=ai_unavailable`），下一轮信号仍在跟单窗口内会再问（同一信号每小时最多问 2 次、全部候选每小时最多 16 次）。
- 开仓记录带 `ai_confidence` / `ai_reason`；每次审批的输入输出在 `okx_live/ai_supervisor/journal.jsonl`（`kind=gate`）。
- 已有仓位的平仓、止损、移动止损、反向信号平仓、25% 日亏硬停都不经过 AI，照常执行。25% 硬停在 `open()` 下单前（AI 审批与尺寸之后）再查一次，模型返回什么都绕不过。
- 关闭：`OKX_AI_GATE` 改成 `0` 或删掉，下一轮起恢复按策略信号开仓。

单笔 2% / 最多 6 仓 / 同向 4 仓的理由：同方向 4 仓一起止损约亏 8%，6 仓全部止损约亏 12%（加滑点约 13–14%），离 25% 日亏硬停还有一半距离（2026-12-15 曾改为 20%，同日改回 25%）；连亏 10 笔约亏 18%。

## AI 节点状态（看板首页面板，可选）

看板“AI 节点状态”显示两个分析节点，各有绿 / 红圆点、最近检查时间（UTC+7）和一句话结果：

- **DeepSeek V4 Flash（OpenRouter）**：`tools/ai_status.py refresh` 用一次 `GET https://openrouter.ai/api/v1/key`（或 `DEEPSEEK_BASE_URL` + `/key`）检查 `DEEPSEEK_API_KEY` 是否有效，记录延迟与额度（不保存密钥与 label），再读 `okx_live/ai_supervisor/journal.jsonl` 末尾 500 行得到最近一次审批 / 监督调用与是否报错。绿 = 密钥有效且最近一次调用没报错（或还没有调用）。
- **Grok 智能体**：没有 API，由它自己写心跳 `okx_live/grok_status.json`。绿 = 24 小时内有交付且联网检查正常。

结果写在 `okx_live/ai_status.json`（0600）。跟单每次写 `summary.json` 时会刷新一次（`summary['ai_status']`）；但信号过期时跟单提前退出，所以另有每小时 :55 的定时器。它只读文件 + 一次 OpenRouter GET，不读写交易状态、不推送 GitHub。只读接口 `modi-okx-readapi` 每 60 秒重读这两个文件（不联网），Grok 心跳约 1 分钟内就会出现在看板上。

安装定时器：

```bash
sudo git -C /opt/modi-okx-live pull --ff-only
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-ai-status.service /opt/modi-okx-live/deploy/live/okx-ai-status.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start okx-ai-status.service          # 立即检查一次
sudo -u modi-live python3 /opt/modi-okx-live/tools/ai_status.py --data /var/lib/modi-okx-live show
sudo systemctl enable --now okx-ai-status.timer
sudo git -C /opt/modi-okx-readapi pull --ff-only && sudo systemctl restart modi-okx-readapi   # 接口带上 ai_status
```

需要 `ai-supervisor.env` 里有 `DEEPSEEK_API_KEY`（没有时 DeepSeek 显示红色“未配置 DeepSeek 密钥”，不发请求）。

设置 Grok 心跳（Grok 每次交付后执行；root 运行时文件会自动 chown 给 `modi-live`）：

```bash
sudo python3 /opt/modi-okx-live/tools/grok_status.py --data /var/lib/modi-okx-live set --summary "最新新闻情绪：中性" --web-ok 1
sudo python3 /opt/modi-okx-live/tools/grok_status.py --data /var/lib/modi-okx-live set --summary "联网失败" --web-ok 0 --delivered 0   # 只记录检查，不算交付
sudo python3 /opt/modi-okx-live/tools/grok_status.py --data /var/lib/modi-okx-live set --kind news --mood bearish --delivered-at 2026-12-15T06:32:00+07:00 --summary "最新新闻情绪：偏空" --web-ok 1   # 带类型 / 时间 / 情绪（可选）
sudo python3 /opt/modi-okx-live/tools/grok_status.py --data /var/lib/modi-okx-live show
```

服务器置顶（显示在机器人面板“我的置顶”，带“Grok 置顶”标记）：`grok_status.py --data /var/lib/modi-okx-live pin --ref <交付 id>` 或 `pin --note "文字"`，取消 `unpin --id <置顶 id 或交付 id>`；`--point "要点"` 可重复（今日新闻摘要的要点，最多 5 条）。

--kind：news 新闻情绪 / web 联网分析 / signal_review 信号复核 / evolution 策略进化 / latency 开仓延迟实测 / other（默认）；--mood：bearish / bullish / neutral / warning / info（决定机器人表情）；--delivered-at 默认现在。文件保留最近 20 条交付，看板与机器人“Grok”标签页显示最近 10 条，新交付在机器人气泡里只播一次。

摘要会去掉控制字符、压成一行、最多 120 字，像密钥的片段会被替换成 “…”。停用：`sudo systemctl disable --now okx-ai-status.timer`（面板保留最后一次结果，3 小时后显示红色“超过 3 小时未检查”）。

## 日志与排查

```bash
systemctl list-timers okx-live.timer
journalctl -u 'okx-live@*' --since today --no-pager
sudo tail -n 20 /var/lib/modi-okx-live/okx_live/actions.jsonl
```

日志只有动作、币种、价格、数量和交易所错误码，没有密钥。常见错误：`50101`/`50113` 类（密钥或环境不匹配：模拟盘密钥不能用于实盘）、`50110`（IP 不在白名单）、`signals.json 已过期`（GitHub 定时任务停了或延迟，检查 Actions）。

## 只读 HTTPS 接口（看板每分钟刷新）

`tools/live_readapi.py` 以 `modi-live` 身份常驻（`modi-okx-readapi.service`），每 60 秒用同一个只交易 key **只读**账户（OKX 客户端强制 dry-run），合并 `okx_live/` 的文件并用 `live_sync.py` 白名单生成 `/live.json`。除 GET 路由外，唯一写操作是 `POST /control/master`，只能切换总开关；口令由 systemd `LoadCredential` 提供，控制文件与审计日志在独立的 `/var/lib/modi-okx-control/`。HTTP 只监听 `127.0.0.1:8787`，由 Caddy 提供 HTTPS；其它写方法 / 路径仍拒绝。

```bash
# 代码放在独立目录，升级接口不会改动交易程序的 /opt/modi-okx-live
sudo git clone https://github.com/modi-cjh/crypto-panel.git /opt/modi-okx-readapi
sudo chown -R root:root /opt/modi-okx-readapi && sudo chmod -R a+rX,go-w /opt/modi-okx-readapi
# 单独创建控制口令（随机强口令，禁止放入仓库）；systemd 要求源文件 root:root 0600。
sudo install -o root -g root -m 0600 /dev/null /etc/modi-okx-live/panel-control.token
sudoedit /etc/modi-okx-live/panel-control.token
sudo install -m 644 /opt/modi-okx-readapi/deploy/live/modi-okx-readapi.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now modi-okx-readapi
curl -s http://127.0.0.1:8787/healthz

# HTTPS（Ubuntu 自带 caddy 2.6；证书用 443 的 TLS-ALPN 验证，不需要开 80）
sudo apt-get install -y caddy
sudo install -m 644 /opt/modi-okx-readapi/deploy/live/Caddyfile.readapi /etc/caddy/Caddyfile
sudo systemctl restart caddy

# 防火墙：只新增 443；22 必须保持开放（先确认 `ufw status` 里有 22/tcp，再另开一个 ssh 验证能登录）
sudo ufw allow 443/tcp
```

看板从 `https://modi-cjh.github.io` 发起控制请求；口令只保存在用户本机浏览器 localStorage。关闭写入版本号，总开关每小时由交易器读取；开启时 AI 审批强制开启。交易器 `/etc/modi-okx-live/okx-live.env` 中需设置 `OKX_MASTER_SWITCH_FILE=/var/lib/modi-okx-control/master_switch.json`（`okx-live@.service` 的模板示例已包含）。控制文件每次切换递增 `rev`，审计记录在同目录 `master_switch.jsonl`。

另有两条公共行情路由（不碰私有 key）：`/candles`（K 线备用源，参数白名单，同键 4 秒缓存）与 `/stream`（SSE 实时推送持仓标记价，约每秒一条；有人连着才每秒读一次 OKX 公共标记价；最多 50 个连接）。Caddy 对 `/stream` 用 `flush_interval -1` 不缓冲。

升级：`sudo git -C /opt/modi-okx-readapi pull --ff-only && sudo systemctl restart modi-okx-readapi`（Caddyfile 有变化时再 `sudo install -m 644 /opt/modi-okx-readapi/deploy/live/Caddyfile.readapi /etc/caddy/Caddyfile && sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy`）。
停用：`sudo systemctl disable --now modi-okx-readapi caddy && sudo ufw delete allow 443/tcp`（看板自动退回 GitHub live-data）。
排查：`journalctl -u modi-okx-readapi -n 20 --no-pager`（只有“状态：正常 / OKX 读取失败”这类短句，没有数据和密钥）。

## 总开关即时生效（okx-master-apply）

安装：`sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-master-apply.service /opt/modi-okx-live/deploy/live/okx-master-apply.path /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now okx-master-apply.path`。
`master_switch.json` 变化后几秒内，`tools/master_apply.py apply` 拿跟单锁并把开关写进 `okx_live/state.json`（不交易、不连 OKX、不读密钥）。
查看：`journalctl -u okx-master-apply.service -n 20 --no-pager`。回退：`sudo systemctl disable --now okx-master-apply.path`。

## 实时盯盘（okx-rt-watch，影子模式，2026-12-15）

`tools/rt_watch.py` 常驻（`okx-rt-watch.service`，`modi-live` 身份，无 EnvironmentFile → 看不到任何 OKX / DeepSeek 密钥，
`InaccessiblePaths=-/etc/modi-okx-live`，`MemoryMax=60M`、`CPUWeight=20`、`Nice=10`）。每 3 秒一次 OKX **公共**行情
`GET /api/v5/market/tickers?instType=SWAP`（www.okx.com，失败换 aws.okx.com；不签名、不调私有接口），只读
`/var/lib/modi-okx-live/okx_live/summary.json`。程序仓位 = `open_mirrors` 里、在 `positions` 中有 `ours=true` 对应仓位的记录；
人工仓位（例如 ETH，`ours=false`）从不参与止损 / 急动判断，只计入账户权益估算（交易所权益本来就含它）。

| 触发 | 阈值 | 目标 |
| --- | --- | --- |
| `day_loss` | 估算权益（summary 权益 + 各仓 合约数 × 面值 × 价格变化）≤ 当日开盘 × 0.78（硬停 25% 前 3 个百分点）；summary 不是今天（UTC+7）或已 halted 时不算 | 跟单 |
| `near_stop` | 程序仓位价格距止损 ≤ 0.2R（R = `live_dist`，缺失时用 \|entry − init_stop\|；越过止损也算） | 跟单 |
| `adverse_r` | 5 分钟内逆向 ≥ 0.5R | 跟单 |
| `sharp_move` | 逆向 1 分钟 ≥ 1.5% 或 5 分钟 ≥ 3%（BTC/ETH/SOL/BNB/XRP/DOGE：0.8% / 1.5%） | 跟单 |
| `stop_missing` | 程序仓位在 summary 里没有止损 | 跟单 |
| `btc_shock` | BTC 5 分钟 ≥ 1.5% 或 15 分钟 ≥ 3%（任一方向，市场级，单独计数） | AI 监督员 |

限额（每个目标各自计算，代码写死）：两次启动间隔 ≥ 5 分钟、滚动 1 小时 ≤ 4 次、每个 UTC 日 ≤ 30 次；同一仓位同一触发冷却 30 分钟；
H:01:30–H:10:00（UTC，每小时信号任务占内存）只有 `day_loss` 算数；summary 超过 20 分钟或 30 秒没读到行情 → 不判断、只记一条 `stale`。
同一轮里同一目标的多个事件合并为一次启动。被限额挡住的事件也记录（`would_trigger: false`、`suppressed` = `cooldown` / `signal_window` /
`min_gap` / `hourly_cap` / `daily_cap`），同一事件同一原因 5 分钟内只记一次。限额状态存在 `limits.json`，重启不清零。

**影子模式（默认；`OKX_RT_MODE` 不设或不是 `trigger` 都是影子）**：只写日志，**从不**写触发文件、不启动任何单元、不改止损、不下单 / 撤单。
文件都在 `/var/lib/modi-okx-rt/`（0700，`okx_live` 里不新增任何东西）：

- `events.jsonl`：每个“本应触发”一行（`ts`、`mode`、`type`、`inst`、`target`、`would_trigger`、`suppressed`、`signal_window` 和判断用的数字）；
  超过 2 MB 改名为 `events.jsonl.1`（只留一份旧文件，合计约 4 MB）。只有小写键、币种、数字和时间，不会触发 live.json 的密钥检查。
- `status.json`：每 30 秒心跳（`count_day: "utc"`：今日计数按 **UTC** 日，与每日上限一致；`would_trigger_today`、`suppressed_today`、
  `prices_ok`、`summary_ok`、`stale`、估算权益 / 日亏、`last_event`）。
- 看板：读服务器 `/rt.json`（`live_readapi.py` 白名单：模式、今日次数、健康状态、最近事件，不含权益）→ MODI 抽屉顶部节点行“盯盘”。
  文件不存在时 `/rt.json` 返回 `{"error":"no rt"}`，看板不显示这个节点。

安装（影子，代码合并到 master 之后）：

```bash
sudo git -C /opt/modi-okx-live pull --ff-only
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-rt-watch.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now okx-rt-watch.service
# 不要安装 / 启用 okx-rt-watch.path、okx-rt-supervisor.path（影子模式不需要）
# 看板节点（可选）：readapi 也要更新（它从自己的代码目录 import rt_watch），Caddy 放行 /rt.json
sudo git -C /opt/modi-okx-readapi pull --ff-only
sudo install -m 644 /opt/modi-okx-readapi/deploy/live/modi-okx-readapi.service /etc/systemd/system/
sudo install -m 644 /opt/modi-okx-readapi/deploy/live/Caddyfile.readapi /etc/caddy/Caddyfile && sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl daemon-reload && sudo systemctl restart modi-okx-readapi && sudo systemctl reload caddy
```

监控（影子期建议 3–7 天）：

```bash
systemctl status okx-rt-watch --no-pager; systemctl show okx-rt-watch -p MemoryCurrent
sudo cat /var/lib/modi-okx-rt/status.json
sudo tail -n 20 /var/lib/modi-okx-rt/events.jsonl
sudo grep -c '"would_trigger":true' /var/lib/modi-okx-rt/events.jsonl      # 本应触发几次
sudo grep '"would_trigger":true' /var/lib/modi-okx-rt/events.jsonl | grep -o '"type":"[a-z_]*"' | sort | uniq -c
curl -s http://127.0.0.1:8787/rt.json
systemctl list-units 'okx-rt-*.path' --all --no-pager                       # 影子期应为空 / inactive
```

看点：本应触发的次数（每天几次是合理的，接近 30 次说明阈值太敏感）、`stale` 是否频繁（行情或 summary 断档）、`signal_window` / `min_gap`
被挡的事件事后看是否重要、内存是否远低于 60M。

切换到触发模式（影子期结束、确认日志合理之后；这一步会让它真的提前启动 `okx-live@run`）：

```bash
sudo install -D -m 644 /opt/modi-okx-live/deploy/live/okx-rt-trigger.conf /etc/systemd/system/okx-rt-watch.service.d/trigger.conf
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-rt-watch.path /etc/systemd/system/
sudo install -m 644 /opt/modi-okx-live/deploy/live/okx-rt-supervisor.path /etc/systemd/system/    # 可选：BTC 异动提前叫 AI 监督员
sudo systemctl daemon-reload
sudo systemctl enable --now okx-rt-watch.path        # 可选再加 okx-rt-supervisor.path
sudo systemctl restart okx-rt-watch.service          # 之后 events.jsonl 的 mode 变成 "trigger"
```

触发模式下它写 `/var/lib/modi-okx-rt/trigger`（或 `trigger-supervisor`），路径单元启动 `okx-live@run.service` / `okx-ai-supervisor@check.service`：
同一个单元，总开关、AI 审批、25% 日亏硬停、交易锁、dry-run 全部照旧；盯盘本身从不下单、不改止损、不读密钥。

回退：

```bash
# 回到影子模式
sudo systemctl disable --now okx-rt-watch.path okx-rt-supervisor.path
sudo rm -f /etc/systemd/system/okx-rt-watch.service.d/trigger.conf
sudo systemctl daemon-reload && sudo systemctl restart okx-rt-watch.service
# 完全停用
sudo systemctl disable --now okx-rt-watch.service okx-rt-watch.path okx-rt-supervisor.path
# （可选）删除日志：sudo rm -rf /var/lib/modi-okx-rt
```
