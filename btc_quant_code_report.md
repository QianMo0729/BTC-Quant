# BTC/USDT 量化代码详细报告

生成时间：2026-05-24  
审计对象：`/Users/qianmo/Desktop/赚钱/btc-quant-sim`  
结论类型：本地代码审计 + 当前 SQLite 缓存状态读取 + 单元测试验证  

> 说明：这是一套 BTC/USDT 现货量化模拟盘代码，不连接交易所账户，不真实下单。以下内容是对当前本地代码和本地数据库状态的技术报告，不构成投资建议。

## 1. 总体结论

当前项目是一个本地运行的 BTC/USDT 现货模拟交易系统，核心目标是用 OKX 公共行情数据做单标的多因子择时、模拟交易、回测研究和前端可视化。系统默认账户为 50 USDT，只做 BTC/USDT 现货，不做合约、杠杆、借贷或实盘下单。

从代码现状看，项目同时存在两套实现：

| 路径 | 状态 | 说明 |
| --- | --- | --- |
| `app.py` + `btc_quant/*` | 模块化 v2.0 | 前端和 `pyproject.toml` 描述的 14 因子、市场状态检测、智能仓位管理主要在这里实现 |
| `server.py` | 单文件旧实现 | README 仍写 `python3 server.py`，测试也 import `server`，但该文件默认权重只有 8 个核心因子，未包含模块化 v2 的全部能力 |

因此，当前代码最重要的工程结论是：策略核心已经拆成 v2 模块，但项目入口和测试仍部分指向旧的 `server.py`。如果用户按照 README 启动，实际运行的是旧单文件服务；如果按照 `pyproject.toml` 或 `app.py` 启动，才会使用更完整的 v2 模块化能力。

当前缓存状态显示，最近一次行情来源是 OKX，BTC/USDT 最近价格约为 76,947.40 USDT，信号评分 101.42，判定为 `buy`。本地模拟账户已有一笔 BTC 持仓：0.00022752 BTC，成本 17.52 USDT，当前净资产约 49.96 USDT，较初始 50 USDT 略低，主要受手续费和浮亏影响。

## 2. 项目结构与职责

```text
btc-quant-sim/
  app.py                  # 模块化 v2 服务入口，默认端口 8128
  server.py               # 单文件旧服务入口，README 和测试仍使用它
  pyproject.toml          # 项目元信息，依赖 numpy，脚本入口 btc-sim = app:main
  README.md               # 使用说明，但运行命令仍指向 server.py
  data/btc_sim.sqlite     # SQLite 本地账户、持仓、交易、缓存和资产曲线
  static/
    index.html            # 前端页面
    app.js                # 前端渲染、图表、按钮 API 调用
    styles.css            # 前端样式
  btc_quant/
    config.py             # 默认参数、样例 K 线、路径与精度常量
    market.py             # OKX 行情拉取、分页历史 K 线、样例降级
    indicators.py         # EMA、RSI、ATR、ADX、Hurst、VWAP、MACD 等指标
    signal.py             # 14 因子信号引擎和状态自适应权重
    regime.py             # 趋势/震荡/不确定市场状态检测
    timeframes.py         # 1H、4H、日线多时间框架趋势确认
    execution.py          # 成交价、手续费、滑点、仓位、止盈止损和交易执行
    backtest.py           # 防未来函数回测、基准、参数搜索、研究输出
    montecarlo.py         # 交易 PnL 蒙特卡洛验证
    db.py                 # SQLite 初始化、设置、账户、缓存、事件
    router.py             # HTTP API 和静态文件服务
    utils.py              # 时间、Decimal 精度、HTTP JSON 工具
  tests/test_engine.py    # 现有单元测试，当前测试对象是 server.py
```

## 3. 运行方式与入口差异

### 3.1 README 指向的运行方式

README 写的是：

```bash
python3 server.py
```

这会启动 `server.py` 里的单文件服务。该服务也能完成行情、信号、回测和交易模拟，但它是旧结构，`DEFAULT_SETTINGS.factor_weights` 只包含 8 个因子：

- trend_alignment
- momentum_stack
- volatility_control
- volume_confirmation
- liquidity_spread
- rsi_balance
- drawdown_control
- cost_efficiency

### 3.2 v2 模块化运行方式

`app.py` 是模块化 v2 入口：

```bash
python3 app.py
```

或通过 `pyproject.toml` 中的脚本入口：

```text
btc-sim = "app:main"
```

模块化 v2 的 `DEFAULT_SETTINGS` 包含 14 个因子、智能仓位、市场状态、多时间框架、分级止盈等开关。前端页面标题和文案也写的是 v2.0。因此，如果目标是使用当前最完整的量化代码，应优先以 `app.py`/`btc_quant` 为准。

### 3.3 风险点

当前 README、测试、入口存在不一致：

| 问题 | 影响 |
| --- | --- |
| README 指向 `server.py` | 用户可能运行到旧版 8 因子逻辑，而不是 v2 的 14 因子模块 |
| 测试 import `server` | 测试通过不能证明 `btc_quant/*` 模块化 v2 全部逻辑都被覆盖 |
| `server.py` 与 `btc_quant/*` 有重复实现 | 后续修改可能只改一边，导致行为分叉 |

建议后续统一入口：要么将 `server.py` 改成 thin wrapper 调用 `app.main()`，要么把 README 和测试全部迁移到 `app.py`/`btc_quant`。

## 4. 系统数据流

```mermaid
flowchart TD
  A["前端按钮 / 自动刷新"] --> B["HTTP API: /api/state /api/refresh /api/step /api/backtest /api/reset"]
  B --> C["router.py"]
  C --> D["market.py 拉取 OKX ticker + 1H candles"]
  D --> E["失败时 sample_market 样例数据降级"]
  D --> F["regime.py 市场状态检测"]
  D --> G["timeframes.py 多时间框架趋势确认"]
  F --> H["signal.py 14 因子评分"]
  H --> I["execution.py 模拟买卖/持仓风控"]
  I --> J["db.py 写入 SQLite: account, position, trades, equity_snapshots"]
  C --> K["backtest.py 防泄漏回测 + 参数搜索 + 基准 + Monte Carlo"]
  J --> L["static/app.js 前端展示资产、信号、K线、回测、交易记录"]
```

核心流程分为三种：

1. `/api/refresh`：只刷新行情、计算信号、记录资产快照，不交易。
2. `/api/step`：刷新行情、计算信号、执行一次模拟策略判断，可能买入或卖出。
3. `/api/backtest`：拉取更长的 1H K 线，运行研究回测、买入持有基准、参数搜索和蒙特卡洛验证。

## 5. 数据源与行情处理

### 5.1 主数据源

当前代码默认使用 OKX 公共 market API：

| 数据 | API | 用途 |
| --- | --- | --- |
| ticker | `/api/v5/market/ticker?instId=BTC-USDT` | 最新价、买一、卖一、24H 高低、成交量 |
| 最新 K 线 | `/api/v5/market/candles` | 1H K 线 |
| 历史 K 线 | `/api/v5/market/history-candles` | 分页拉取更长历史，回测默认目标 1200 根 |

K 线字段统一为：

```text
ts, open, high, low, close, volume_btc, volume_usdt
```

### 5.2 分页逻辑

`fetch_okx_candles()` 首批最多拉 300 根 1H K 线；如果目标数量大于 300，会继续用 `history-candles` 根据最旧时间戳向前分页。每页之间 sleep 0.08 秒，避免过于密集请求。

### 5.3 样例降级

如果 OKX 网络、JSON、超时或返回为空，且 `sample_fallback = true`，系统会调用 `sample_market()` 生成样例 K 线。这可以保证前端和回测在离线时仍能跑通，但样例数据是人工构造的趋势 + 周期数据，不能代表真实 BTC 市场。

### 5.4 回测成交价的模拟 spread

实盘刷新使用 ticker 的 bid/ask；回测时没有盘口，`market_from_candles()` 用 `last * 0.00008` 估算 bid/ask spread。回测买卖执行时也按同样思路估算 spread，再叠加滑点和手续费。

## 6. 默认账户与参数

当前 SQLite settings 读取到的主要参数如下：

| 参数 | 当前值 | 含义 |
| --- | ---: | --- |
| symbol | BTC-USDT | 交易品种 |
| initial_cash | 50.0 | 初始模拟资金 |
| taker_fee_rate | 0.001 | taker 费率，0.1% |
| maker_fee_rate | 0.0008 | maker 费率，0.08% |
| use_taker_fee | true | 默认按 taker 成交 |
| slippage_rate | 0.0002 | 单边滑点，0.02% |
| min_trade_usdt | 5.0 | 最小交易额 |
| min_cash_buffer | 5.0 | 现金缓冲 |
| buy_cash_fraction | 0.35 | 单次买入最多使用现金比例 |
| max_position_pct | 0.7 | 最大仓位占初始资金比例 |
| buy_score_threshold | 66.0 | 买入信号阈值 |
| sell_score_threshold | 43.0 | 卖出弱信号阈值 |
| stop_loss_pct | -2.4 | 基础止损百分比 |
| take_profit_pct | 3.2 | 基础止盈百分比 |
| trailing_stop_pct | 1.8 | 从高点回撤移动止损 |
| max_hold_hours | 96 | 最长持仓小时数 |
| market_candle_limit | 160 | 普通行情 K 线数量 |
| backtest_candle_limit | 1200 | 回测目标 K 线数量 |
| backtest_warmup_bars | 80 | 回测指标热身 K 线 |
| smart_sizing_enabled | true | 启用智能仓位 |
| regime_filter_enabled | true | 启用市场状态检测 |
| multi_tf_enabled | true | 启用多时间框架信息 |
| tiered_tp_enabled | true | 启用分级止盈 |
| optimization_enabled | true | 启用参数搜索 |
| sample_fallback | true | 行情失败时使用样例数据 |

## 7. 技术指标库

指标集中在 `btc_quant/indicators.py`。当前指标分为基础指标和高级指标。

### 7.1 基础指标

| 指标 | 作用 | 当前用法 |
| --- | --- | --- |
| EMA | 指数移动均线 | EMA8、EMA21、EMA55 用于趋势排列 |
| RSI | 相对强弱指标 | RSI14 用于避免极端超买/超卖 |
| ATR | 平均真实波幅 | 波动过滤、ATR 仓位、分级止盈、Chandelier Exit |
| ret | N 根 K 线收益率 | 1H、4H、24H 动量 |
| score_band | 分段评分函数 | 将连续指标映射到 0 到 1 的因子得分 |

### 7.2 高级指标

| 指标 | 作用 | 说明 |
| --- | --- | --- |
| ADX | 趋势强度 | 用于市场状态和 ADX 因子 |
| Hurst exponent | 趋势/均值回归倾向 | `> 0.5` 偏趋势，`< 0.5` 偏均值回归 |
| Bollinger bandwidth | 波动率扩张/压缩 | 用于市场状态展示 |
| VWAP | 成交量加权均价 | 判断价格相对成交重心偏离 |
| MACD histogram | 动量加速度 | 柱状图和斜率用于 MACD 因子 |
| Stochastic RSI | 更敏感的 RSI | 用于短线超买超卖判断 |
| OBV trend | 量价趋势 | 用于量价背离因子 |
| Keltner position | 通道位置 | 当前实现了函数，但 v2 信号引擎暂未直接使用 |

### 7.3 score_band 评分机制

`score_band(value, low, ideal_low, ideal_high, high)` 是整个系统最核心的评分工具。其逻辑是：

- 小于等于 `low` 或大于等于 `high`：得 0 分。
- 落在 `ideal_low` 到 `ideal_high`：得满分 1。
- 在边界和理想区间之间：线性插值。

这种设计的优点是简单、稳定、可解释。缺点是区间边界高度依赖人工经验，并没有从历史数据中自动校准。

## 8. 14 因子信号策略

模块化 v2 的信号引擎在 `btc_quant/signal.py`，核心类是 `SignalEngine`。它把每个因子的原始得分乘以基础权重，再乘以市场状态乘数，最后求和得到总分。

总分规则：

```text
score = sum(raw_factor_score * base_weight * regime_multiplier)
```

信号判定：

| 条件 | 判定 | 含义 |
| --- | --- | --- |
| score >= 66 | buy | 趋势、动量、波动、成本等条件较好，允许买入 |
| score <= 43 | sell | 因子分过低，风险收益不合算 |
| 43 < score < 66 | hold | 观察 |

### 8.1 因子权重与市场状态乘数

当前 v2 默认因子如下：

| 因子 | 基础权重 | trending 乘数 | mean_reverting 乘数 | uncertain 乘数 | 作用 |
| --- | ---: | ---: | ---: | ---: | --- |
| trend_alignment | 14 | 1.5 | 0.6 | 1.0 | 趋势排列 |
| momentum_stack | 12 | 1.3 | 0.6 | 1.0 | 1H/4H/24H 动量 |
| volatility_control | 10 | 0.9 | 1.1 | 1.0 | ATR 波动是否适中 |
| volume_confirmation | 8 | 1.0 | 1.0 | 1.0 | 成交量确认 |
| liquidity_spread | 8 | 1.0 | 1.0 | 1.0 | 买卖价差流动性 |
| rsi_balance | 8 | 0.6 | 1.5 | 1.0 | RSI 均衡 |
| drawdown_control | 8 | 0.8 | 1.2 | 1.0 | 24H 回撤/反弹 |
| cost_efficiency | 8 | 1.0 | 1.0 | 1.0 | 手续费、滑点、价差成本 |
| adx_filter | 6 | 1.3 | 0.7 | 1.0 | 趋势强度 |
| vwap_bias | 6 | 1.1 | 1.1 | 1.0 | 相对 VWAP 偏离 |
| macd_momentum | 5 | 1.3 | 0.7 | 1.0 | MACD 动量 |
| stoch_rsi_signal | 5 | 0.8 | 1.3 | 1.0 | 随机 RSI |
| volume_divergence | 4 | 1.0 | 1.0 | 1.0 | OBV 与价格是否背离 |
| regime_confidence | 4 | 1.0 | 1.0 | 1.0 | 市场状态置信度 |

由于 trending 状态下多个因子会被放大，理论最大分数可能超过 100。当前缓存信号 101.42 就是这种情况，并不是归一化到 100 的百分制。

### 8.2 趋势一致因子 trend_alignment

使用三层趋势排列：

```text
0.45 * (last > EMA21)
+ 0.35 * (EMA8 > EMA21)
+ 0.20 * (EMA21 > EMA55)
```

含义：

- 当前价站上 EMA21，占 45%。
- EMA8 上穿 EMA21，占 35%。
- EMA21 高于 EMA55，占 20%。

这是典型的趋势跟踪结构，强调短中期均线的多头排列。

### 8.3 动量结构因子 momentum_stack

动量因子综合 1H、4H、24H 收益率：

```text
1H 动量权重 25%
4H 动量权重 35%
24H 动量权重 40%
```

各周期收益率都通过 `score_band` 映射到 0 到 1。设计上不追求越涨越好，而是偏好适度上涨：例如 24H 收益处于 -1.0% 到 5.5% 之间得分较高，涨幅过大也会降分，避免过热追高。

### 8.4 波动控制 volatility_control

使用 ATR14 占价格百分比：

```text
atr_pct = ATR14 / current_price * 100
```

评分区间为：

```text
low=0.15, ideal_low=0.45, ideal_high=1.8, high=4.5
```

含义是：波动太低可能没有交易空间，波动太高可能风险过大，适中波动得分最高。

### 8.5 成交量确认 volume_confirmation

计算当前 1H 成交额相对最近 24H 平均成交额的比例：

```text
vol_ratio = latest_volume_usdt / avg(volume_usdt[-24:])
```

理想区间大约是 0.8 到 2.5。成交量太低说明信号缺乏确认，成交量极端放大也可能意味着过热或异常。

### 8.6 价差流动性 liquidity_spread

计算 bid/ask spread：

```text
spread_pct = (ask - bid) / last * 100
```

价差越小越好，理想区间是 0 到 0.035%。当价差超过 0.18% 时给 0 分。

### 8.7 RSI 均衡 rsi_balance

使用 RSI14，偏好 38 到 64 的中性偏强区间。RSI 低于 22 或高于 82 时得 0 分。这个因子不是简单追涨，而是尽量避免极端超卖和极端超买。

### 8.8 回撤控制 drawdown_control

同时看 24H 高点回撤和 24H 低点反弹：

```text
drawdown24 = (last - high24) / high24 * 100
rebound = (last - low24) / low24 * 100
```

评分：

- 55% 来自高点回撤的绝对值，适度回撤更健康。
- 45% 来自低点反弹，适度反弹说明价格恢复。

### 8.9 成本效率 cost_efficiency

估算往返交易成本：

```text
cost = taker_fee * 2 * 100
     + slippage * 2 * 100
     + spread_pct
```

当前默认 taker 往返手续费为 0.2%，双边滑点为 0.04%，再加价差。若总成本在 0 到 0.38% 内较优，超过 0.9% 得 0 分。

### 8.10 ADX 趋势强度 adx_filter

使用 ADX 衡量趋势强度，20 到 40 为理想区间，过低说明趋势弱，过高也可能意味着趋势过热。

### 8.11 VWAP 偏离 vwap_bias

计算当前价相对 24H 滚动 VWAP 的偏离：

```text
deviation = (last - vwap) / vwap * 100
```

偏好价格略高于 VWAP 的结构，说明价格在成交重心上方但未严重脱离。

### 8.12 MACD 动量 macd_momentum

使用 MACD histogram 和 histogram slope：

- histogram > 0 且 slope > 0：最高，表示动量加速。
- histogram > 0 但 slope <= 0：中等。
- histogram < 0 但 slope > 0：低分但保留转强可能。
- 其他情况：很低。

### 8.13 Stochastic RSI stoch_rsi_signal

随机 RSI 更敏感。当前评分区间偏好 15 到 65，不喜欢极端超买。它在趋势状态下权重略降，在震荡状态下权重提高。

### 8.14 量价背离 volume_divergence

用 OBV 趋势与价格方向比较：

- OBV 与价格同向：0.9。
- OBV 接近中性：0.5。
- OBV 与价格背离：0.2。

### 8.15 市场状态置信度 regime_confidence

这个因子不直接由行情函数计算，而是由 `regime.py` 的检测结果传入。状态越清晰，分数越高。

## 9. 市场状态检测

市场状态在 `btc_quant/regime.py` 中实现，分为三类：

| 状态 | 判定 | 策略含义 |
| --- | --- | --- |
| trending | ADX > 25 且 Hurst > 0.55 | 趋势行情，放大趋势和动量因子 |
| mean_reverting | ADX < 20 且 Hurst < 0.45 | 震荡/均值回归，放大 RSI、回撤控制等因子 |
| uncertain | 其他 | 不确定行情，使用默认权重 |

同时还计算：

- ADX：趋势强度。
- Hurst：趋势/随机/均值回归倾向。
- Bollinger bandwidth：波动率宽度。
- EMA21 slope：趋势方向，分为 up/down/flat。
- confidence：状态置信度。

当前缓存信号中，交易原因显示处于 `trending` 模式，因此趋势、动量、ADX、MACD 等因子被放大。

## 10. 多时间框架分析

`btc_quant/timeframes.py` 将 1H K 线聚合为：

- 1H：直接用原始 K 线。
- 4H：每 4 根 1H 聚合。
- 日线：每 24 根 1H 聚合。

趋势方向通过 EMA 快慢线判断：

```text
EMA_fast > EMA_slow * 1.001 -> up
EMA_fast < EMA_slow * 0.999 -> down
otherwise -> flat
```

最终给出：

- trend_1h
- trend_4h
- trend_daily
- alignment_score
- can_trade
- dominant_trend

但要注意：当前 `router.py` 会计算并展示多时间框架信息，前端也展示它；不过 `maybe_trade()` 的买卖逻辑没有显式用 `tf_info.can_trade` 阻止交易。因此现在多时间框架更像是展示和辅助判断，并不是硬过滤条件。

## 11. 交易执行模型

交易执行逻辑在 `btc_quant/execution.py`。

### 11.1 成交价格

买入：

```text
quote_price = ask
fill_price = ask * (1 + slippage_rate)
```

卖出：

```text
quote_price = bid
fill_price = bid * (1 - slippage_rate)
```

所有价格按 0.01 USDT 四舍五入，BTC 数量按 0.00000001 BTC 向下取整。

### 11.2 手续费

如果 `use_taker_fee = true`：

```text
fee = notional * 0.001
```

否则：

```text
fee = notional * 0.0008
```

当前默认使用 taker。

### 11.3 买入金额限制

基础限制：

- 至少保留 5 USDT 现金。
- 最小交易额 5 USDT。
- 固定模式下，单次最多使用现金的 35%。
- 最大仓位为初始资金的 70%。

### 11.4 智能仓位

模块化 v2 默认启用 `smart_sizing_enabled`。智能仓位取多层约束中的最小值：

1. ATR 波动率调整仓位：每笔交易风险按权益的 2% 估算。
2. 信号强度缩放：分数越高，仓位越接近基础上限。
3. Quarter-Kelly 上限：如果交易统计足够，用胜率和平均盈亏估算；数据不足时默认 35% 权益上限。
4. 传统最大仓位：`max_position_pct`。

由于最终取最小值，仓位逻辑偏保守。

### 11.5 持仓记录

买入后写入 `position` 表：

- symbol
- quantity
- avg_fill_price
- avg_cost_price
- cost_amount
- opened_at
- high_water_price
- last_price

卖出会写入 `trades` 表，并更新：

- cash
- total_fees
- realized_pnl
- trade_count
- win_count
- gross_profit
- gross_loss

## 12. 风控与退出逻辑

当前退出逻辑包括多层：

| 风控 | 触发条件 |
| --- | --- |
| 分级止盈 | 盈亏达到 3x/5x/8x ATR，对应卖出 30%/50%/100% |
| 动态止损 | 基础止损根据市场状态和持仓时间调整 |
| 固定止盈 | 盈亏达到 `take_profit_pct` |
| Chandelier Exit | 当前价格跌破 high_water_price - 3 * ATR |
| 移动止损 | 从持仓高点回落超过 `trailing_stop_pct` |
| 弱信号卖出 | score <= sell_score_threshold |
| 最长持仓 | 持仓超过 96 小时且盈利，则降低暴露 |

动态止损规则：

| 市场状态 | 止损变化 |
| --- | --- |
| trending | 基础止损放宽 1.5 倍，给趋势更多空间 |
| mean_reverting | 基础止损收紧到 0.6 倍 |
| uncertain | 使用基础止损 |

时间衰减止损：持仓越久，止损越紧，但不会紧过初始止损的 40%。

## 13. 回测方法

回测在 `btc_quant/backtest.py` 中实现，设计重点是防未来函数。

### 13.1 防未来函数规则

核心时序：

```text
第 i 根 K 线收盘
只使用 candles[:i+1] 计算指标、市场状态和信号
第 i+1 根 K 线开盘模拟成交
第 i+1 根 K 线收盘标记权益
```

这避免了以下常见错误：

- 用未来 K 线高低点决定当前交易。
- 同一根 K 线收盘生成信号，又按同一根开盘成交。
- 用下一根收盘价提前判断当前信号。

### 13.2 回测设置

当前默认：

- K 线周期：1H。
- 回测目标：1200 根。
- 热身：80 根。
- 回测成交：下一根 open。
- 估算 spread：`open * 0.00008`。
- 手续费和滑点与模拟盘一致。

### 13.3 回测交易逻辑

回测中持仓时按以下顺序判断卖出：

1. 止损。
2. 止盈。
3. 移动止损。
4. 信号分低于卖出阈值。
5. 超过最大持仓时间且盈利。

空仓时，如果 score >= 买入阈值，则按现金、最小交易额、现金缓冲、最大仓位限制买入。

注意：当前回测买入仓位仍使用较固定的现金比例约束，并没有完全复用 `smart_position_size()` 的三层智能仓位逻辑。因此实盘模拟步进与回测仓位可能存在差异。

## 14. 回测指标

当前回测输出包括：

| 指标 | 含义 |
| --- | --- |
| final_assets | 最终净资产 |
| total_return_pct | 总收益率 |
| max_drawdown_pct | 最大回撤 |
| trade_count | 买卖交易记录总数 |
| closed_trades | 已闭合交易数，即卖出笔数 |
| win_rate_pct | 已闭合交易胜率 |
| total_fees | 总手续费 |
| last_score | 回测结束时最后信号分 |
| sharpe_ratio | 年化 Sharpe，按 1H 收益年化到 8760 小时 |
| sortino_ratio | 下行波动 Sortino |
| calmar_ratio | 总收益 / 最大回撤 |
| profit_factor | 毛利润 / 毛亏损 |
| avg_trade_duration_hours | 平均持仓小时数 |
| gross_profit | 总盈利 |
| gross_loss | 总亏损绝对值 |

年化 Sharpe 使用：

```text
mean(hourly_returns) / std(hourly_returns) * sqrt(8760)
```

对于加密资产 7x24 小时交易，8760 小时年化是合理的，但样本只有 1200 小时左右时，年化指标仍然容易被短样本放大。

## 15. 参数搜索

参数搜索在 `optimize_strategy_params()` 中实现。

### 15.1 切分方式

数据按时间顺序切分：

```text
前 65% K 线：训练筛选
后 35% K 线：验证
```

当前缓存中：

- split_index：780
- train_bars：700
- test_bars：420

### 15.2 搜索网格

当前搜索网格非常小：

| 参数 | 候选 |
| --- | --- |
| buy_score_threshold | 62.0, 68.0 |
| sell_score_threshold | 40.0, 45.0 |
| stop_loss_pct | -2.0, -3.0 |
| take_profit_pct | 3.2 |
| trailing_stop_pct | 1.8 |
| buy_cash_fraction | 0.35 |

实际组合数量很少，适合快速研究，但不能称为充分优化。

### 15.3 评分函数

`backtest_score()` 使用：

```text
score = calmar * 0.4
      + profit_factor * 0.3
      + win_rate * 0.2
      + total_return_pct * 0.1
      - insufficient_trade_penalty
```

这比单纯看收益率更稳健，因为引入了回撤、盈亏比和胜率。

### 15.4 验证通过条件

候选参数只有在以下条件都满足时才算 robust：

- 训练收益 > 0
- 验证收益 > 0
- 全样本收益 > 0
- 验证集至少有 1 笔闭合交易

当前缓存结果显示：

- `robust_candidate_found = false`
- 当前最佳训练参数：buy 62.0、sell 40.0、stop loss -2.0
- 验证集收益：-3.04%
- 全样本收益：1.38%

这说明当前参数搜索没有找到训练和验证都赚钱的稳健参数。

## 16. 买入持有基准

回测同时计算买入持有基准：

- 使用同样初始资金。
- 使用同样费用和滑点。
- 使用同样 70% 仓位上限。
- 从回测起点买入，回测终点卖出。

当前缓存结果：

| 指标 | 当前值 |
| --- | ---: |
| 买入持有收益 | 8.10% |
| 买入持有最终资产 | 54.05 USDT |
| 仓位上限 | 70.0% |
| 总费用 | 0.07 USDT |

相比之下，当前策略缓存回测收益只有 0.96%，明显跑输同期买入持有基准。

## 17. 蒙特卡洛验证

`montecarlo.py` 当前做法是：

1. 提取所有卖出交易的 PnL。
2. 用固定随机种子 42 打乱交易顺序。
3. 计算最终资金分布。
4. 输出中位数、5% 分位、95% 分位、盈利概率。

当前缓存结果：

| 指标 | 当前值 |
| --- | ---: |
| 模拟次数 | 1000 |
| 闭合交易数 | 29 |
| 中位收益 | 0.30% |
| 最差 5% | 0.30% |
| 最好 5% | 0.30% |
| 盈利概率 | 100.0% |

这个蒙特卡洛当前有一个重要方法缺陷：如果只是打乱固定 PnL 序列并只看最终总和，那么每次模拟的最终收益总和不会变，导致中位、最差、最好都相同。它没有评估路径风险、连续亏损、资金曲线最大回撤或重采样后的收益不确定性。

更合理的做法是：

- 使用有放回 bootstrap 抽样，而不是只打乱顺序。
- 统计每条模拟路径的最大回撤。
- 统计连续亏损长度。
- 统计破产概率或跌破阈值概率。
- 如果仍使用无放回打乱，应至少分析路径最大回撤，而不是只看最终收益。

## 18. 当前缓存状态

以下来自 `data/btc_sim.sqlite`，不是重新跑出来的未来预测。

### 18.1 当前行情缓存

| 项目 | 当前值 |
| --- | ---: |
| symbol | BTC-USDT |
| source | okx |
| last | 76,947.40 |
| bid | 76,947.30 |
| ask | 76,947.40 |
| high24h | 77,403.20 |
| low24h | 74,659.40 |
| change24h | 3.0598% |
| updated_at | 2026-05-24T17:36:09+08:00 |

### 18.2 当前信号缓存

| 项目 | 当前值 |
| --- | ---: |
| score | 101.42 |
| verdict | buy |
| reason | 趋势、动量、波动和成本因子通过，允许小仓位试探 |
| EMA8 | 76,785.09 |
| EMA21 | 76,464.20 |
| EMA55 | 76,422.60 |
| RSI14 | 65.81 |
| ATR14_pct | 0.495% |
| ret1h | 0.045% |
| ret4h | 0.068% |
| ret24h | 2.873% |
| drawdown24 | -0.589% |
| volume_ratio | 0.884 |
| spread_pct | 0.0001% |

当前因子贡献：

| 因子 | 加权分 |
| --- | ---: |
| trend_alignment | 21.00 |
| momentum_stack | 15.54 |
| volatility_control | 9.00 |
| volume_confirmation | 8.00 |
| liquidity_spread | 8.00 |
| rsi_balance | 4.32 |
| drawdown_control | 6.40 |
| cost_efficiency | 8.00 |
| adx_filter | 3.92 |
| vwap_bias | 6.60 |
| macd_momentum | 2.60 |
| stoch_rsi_signal | 4.00 |
| volume_divergence | 2.00 |
| regime_confidence | 2.04 |

### 18.3 当前账户与持仓

| 项目 | 当前值 |
| --- | ---: |
| cash | 32.48 USDT |
| realized_pnl | 0.00 USDT |
| total_fees | 0.02 USDT |
| trade_count | 0 |
| win_count | 0 |
| gross_profit | 0.00 |
| gross_loss | 0.00 |

当前持仓：

| 项目 | 当前值 |
| --- | ---: |
| symbol | BTC-USDT |
| quantity | 0.00022752 BTC |
| avg_fill_price | 76,931.18 |
| avg_cost_price | 77,004.22 |
| cost_amount | 17.52 USDT |
| opened_at | 2026-05-24T17:29:34+08:00 |
| high_water_price | 76,947.40 |
| last_price | 76,947.40 |

最近一笔交易：

| 项目 | 当前值 |
| --- | --- |
| side | buy |
| time | 2026-05-24T17:29:34+08:00 |
| fill_price | 76,931.18 |
| quantity | 0.00022752 BTC |
| notional | 17.50 USDT |
| fee | 0.02 USDT |
| reason | BTC 多因子评分 101.42（trending模式）：趋势、动量、波动和成本因子通过，允许小仓位试探 |

最近资产快照显示净资产约 49.96 USDT、现金 32.48 USDT、BTC 估值 17.51 USDT、未实现盈亏 -0.04 USDT。

## 19. 当前缓存回测结果

当前缓存回测覆盖：

- bars：1200
- warmup_bars：80
- tested_bars：1119
- trade_start_ts：2026-04-08T01:00:00+08:00
- trade_end_ts：2026-05-24T16:00:00+08:00

策略结果：

| 指标 | 当前值 |
| --- | ---: |
| initial_cash | 50.00 |
| final_assets | 50.48 |
| total_return_pct | 0.960% |
| max_drawdown_pct | -4.312% |
| trade_count | 59 |
| closed_trades | 29 |
| win_rate_pct | 41.38% |
| total_fees | 1.18 |
| last_score | 97.55 |
| sharpe_ratio | 0.827 |
| sortino_ratio | 1.231 |
| calmar_ratio | 0.223 |
| profit_factor | 1.031 |
| avg_trade_duration_hours | 35.6 |
| gross_profit | 5.05 |
| gross_loss | 4.90 |

解释：

- 策略略微盈利，但收益很薄。
- 最大回撤 4.312%，以 50 USDT 小账户看不大，但相对 0.96% 收益来说回撤偏高。
- Profit Factor 1.031 只略高于 1，说明盈亏边际很弱。
- 胜率 41.38%，依赖盈亏比维持收益。
- 手续费 1.18 USDT，占初始资金 2.36%，对 50 USDT 小账户影响很大。
- 同期买入持有收益 8.10%，策略明显跑输基准。

## 20. 前端展示能力

前端 `static/app.js` 展示：

- 净清算资产、BTC 价格、现金、净盈亏。
- Lightweight Charts K 线图、成交量、EMA8、EMA21。
- 买卖交易标记。
- 14 因子贡献条。
- 市场状态：ADX、Hurst、BB 宽度、趋势方向、多时间框架。
- 当前持仓：数量、成本价、估值、费用后盈亏、持仓时间。
- 核心指标：EMA、RSI、ATR、收益率、回撤、成交量比、价差。
- 回测结果：收益、回撤、交易/胜率、Sharpe、Sortino、Calmar、盈亏比。
- 买入持有基准、蒙特卡洛、参数搜索结果。
- 交易记录、费用模型、事件日志。

前端按钮：

| 按钮 | API | 作用 |
| --- | --- | --- |
| 刷新行情 | POST `/api/refresh` | 拉行情和信号，不交易 |
| 运行策略 | POST `/api/step` | 拉行情、算信号、执行一次模拟交易判断 |
| 运行回测 | POST `/api/backtest` | 运行研究回测 |
| 重置 | POST `/api/reset` | 清空账户和记录，恢复 50 USDT |

## 21. 数据库设计

SQLite 表：

| 表 | 用途 |
| --- | --- |
| settings | 策略参数和开关 |
| account | 账户现金、盈亏、手续费、交易统计 |
| position | 当前唯一持仓 |
| trades | 模拟成交记录 |
| market_cache | market/signal/backtest 缓存 |
| equity_snapshots | 资产曲线快照 |
| events | 事件日志和告警 |

模块化 v2 的 `db.py` 使用 `PRAGMA journal_mode=WAL`，并引入 `_db_lock` 避免多线程 HTTP server 同时写数据库导致冲突。这一点比单文件旧版更稳。

## 22. 测试覆盖

我已执行：

```bash
python3 -m unittest discover
```

结果：

```text
Ran 8 tests in 0.797s
OK
```

当前测试覆盖：

- 扩展因子存在。
- 买入手续费和滑点。
- 卖出手续费和滑点。
- 买入保留现金缓冲。
- 回测声明防泄漏。
- 回测成交时间在 warmup 后下一根 K 线。
- 样例数据默认 warmup 可回测。
- 研究回测包含基准和参数搜索。

但测试目前 import `server.py`，不是 `btc_quant/*` 模块化 v2。因此测试通过只能证明旧单文件实现没有明显坏掉，不能完全证明 v2 的市场状态检测、智能仓位、分级止盈、多时间框架、模块化 router 等路径都正确。

## 23. 主要优点

1. 交易对象明确：只做 BTC/USDT 现货，避免合约、杠杆和借贷风险。
2. 有成本模型：手续费、滑点、bid/ask spread 都进入执行价格或评分。
3. 回测时序正确：用第 i 根收盘信号，第 i+1 根开盘成交，明确防未来函数。
4. 因子可解释：每个因子都有权重、分数和前端展示，便于调参。
5. 有市场状态自适应：趋势/震荡/不确定三类状态会改变因子权重。
6. 风控层较完整：基础止损、止盈、移动止损、Chandelier、分级止盈、最长持仓。
7. 工程结构正在模块化：`btc_quant` 包职责拆分清楚，后续维护空间比单文件好。
8. 有基准对比：不只看策略自己收益，还和买入持有比较。
9. 有参数训练/验证切分：虽然简单，但避免只看全样本最优。

## 24. 主要问题与风险

### 24.1 入口和实现不一致

这是当前最大的工程风险。README 和测试指向 `server.py`，但更完整的逻辑在 `app.py` 和 `btc_quant/*`。这会导致：

- 用户以为在跑 v2，实际跑的是旧版。
- 修改 v2 后测试不一定失败。
- 两套逻辑参数和指标逐渐分叉。

### 24.2 策略当前跑输买入持有

缓存回测显示策略收益 0.96%，买入持有 8.10%。这说明当前择时并没有在该样本中提供明显优势，反而可能因为频繁进出和手续费拖累收益。

### 24.3 小账户手续费影响大

初始资金只有 50 USDT，回测手续费 1.18 USDT，占本金 2.36%。在小资金上，高频或中频交易很容易被手续费吞掉。

### 24.4 因子阈值多为人工设定

`score_band` 区间、权重、市场状态阈值都以经验设定为主。当前参数搜索只搜索少量交易阈值，没有系统校准 14 个因子本身。

### 24.5 多时间框架没有真正参与下单过滤

`multi_tf_confirmation()` 会输出 `can_trade`，但当前交易执行逻辑没有把它作为硬条件使用。这会让前端显示和真实交易逻辑不完全一致。

### 24.6 蒙特卡洛方法偏弱

当前蒙特卡洛只打乱交易 PnL 顺序并看最终收益，最终总和不变，无法反映路径风险。当前输出中位、最差 5%、最好 5% 全为 0.30%，就是这个问题的表现。

### 24.7 回测和模拟盘仓位逻辑不完全一致

模拟盘买入可用智能仓位，回测买入则仍按较固定的现金比例和上限计算。这会造成回测结果不能完全代表模拟盘实际执行。

### 24.8 缺少更多市场环境验证

目前默认只拉最近约 1200 小时，约 50 天数据。对 BTC 这种多周期资产来说，样本偏短，无法覆盖牛市、熊市、急跌、震荡、低波动等不同阶段。

### 24.9 未接入真实订单簿深度

当前使用 ticker bid/ask 或估算 spread，没有订单簿深度、冲击成本、最小下单规则、交易所实际精度限制等真实成交约束。

## 25. 策略改进建议

### 25.1 先统一入口和测试

优先级最高：

1. 将 `server.py` 改成调用 `app.main()` 的兼容入口。
2. README 改为 `python3 app.py` 或说明 `server.py` 只是兼容入口。
3. 测试从 `import server` 迁移到 `btc_quant` 模块。
4. 给 `regime.py`、`execution.py`、`backtest.py`、`router.py` 增加直接测试。

### 25.2 让回测与模拟盘使用同一仓位函数

当前实盘模拟和回测仓位不一致。建议把回测买入逻辑也接入 `smart_position_size()`，并确保传入同样的 trade_stats 或提供回测内统计版本。

### 25.3 把多时间框架变成真实过滤条件

可以增加参数：

```text
require_multi_tf_confirmation = true
```

然后当 `multi_tf_enabled` 且 `can_trade = false` 时，禁止新开仓或降低仓位。

### 25.4 重做蒙特卡洛

建议改成：

- 有放回 bootstrap 抽样 closed trade PnL。
- 每条路径计算最终收益、最大回撤、最长连续亏损。
- 输出 5% 最差最终收益、5% 最差最大回撤、亏损概率、跌破本金 95% 的概率。

### 25.5 引入更长历史与分市场状态回测

至少按以下区间分别评估：

- 单边上涨。
- 单边下跌。
- 高波动震荡。
- 低波动震荡。
- 极端急跌。
- 急涨后的回撤。

如果不同阶段表现差异很大，应按市场状态拆分参数，而不是只用一套阈值。

### 25.6 增加交易频率约束

可以考虑：

- 最短持仓时间。
- 冷却时间。
- 日内最大交易次数。
- 单日最大亏损停止交易。

这些约束对小账户尤其重要，因为手续费占比高。

### 25.7 使用更严谨的基准

除了买入持有，还可以增加：

- 空仓基准。
- 定投基准。
- EMA 交叉基准。
- RSI 均值回归基准。
- 只做趋势过滤不做复杂因子的基准。

如果复杂 14 因子长期跑不赢简单基准，就应减少因子或重新校准权重。

## 26. 当前代码可靠性评级

| 维度 | 评级 | 理由 |
| --- | --- | --- |
| 本地模拟运行 | 较好 | SQLite、前端、API、样例降级完整 |
| 策略可解释性 | 较好 | 因子、指标、分数都可展示 |
| 回测防泄漏 | 较好 | 时序设计正确，并有测试说明 |
| 工程一致性 | 一般 | v1/v2 入口和测试不一致 |
| 策略有效性 | 偏弱 | 当前缓存回测跑输买入持有 |
| 风控覆盖 | 较好 | 多层止损止盈，但回测/模拟盘部分不一致 |
| 稳健性验证 | 较弱 | 样本短，蒙特卡洛方法不足 |
| 实盘可迁移性 | 较弱 | 未处理真实账户、订单簿、交易所约束、异常重试 |

综合判断：这份代码适合作为本地研究型 BTC 量化模拟盘和策略可视化原型；还不适合直接扩展成实盘交易系统。下一步最应该做的是统一 v2 入口和测试，然后用更长历史数据验证策略是否真正跑赢简单基准。

## 27. 最短下一步清单

1. 统一入口：让 `server.py` 调用 `app.main()`，README 改为 v2。
2. 测试迁移：测试直接覆盖 `btc_quant` 模块。
3. 修复蒙特卡洛：改为 bootstrap + 路径回撤。
4. 对齐回测仓位：回测使用与模拟盘相同的智能仓位逻辑。
5. 强化多时间框架：将 `can_trade` 接入开仓条件。
6. 扩展回测历史：至少覆盖多个市场阶段。
7. 和基准比较：只有长期跑赢买入持有与简单规则，才继续增加复杂度。

