/* ── BTC/USDT 量化模拟盘 v2.0 前端 ── */

const $ = (id) => document.getElementById(id);
const moneyFmt = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "USD", minimumFractionDigits: 2 });

const factorLabels = {
  trend_alignment: "趋势一致", momentum_stack: "动量结构", volatility_control: "波动控制",
  volume_confirmation: "成交量确认", liquidity_spread: "价差流动性", rsi_balance: "RSI 均衡",
  drawdown_control: "回撤控制", cost_efficiency: "成本效率", adx_filter: "ADX 趋势强度",
  vwap_bias: "VWAP 偏离", macd_momentum: "MACD 动量", stoch_rsi_signal: "随机RSI",
  volume_divergence: "量价背离", regime_confidence: "状态置信度",
};

const indicatorLabels = {
  ema8: "EMA 8H", ema21: "EMA 21H", ema55: "EMA 55H", rsi14: "RSI 14H",
  atr14_pct: "ATR 14H", ret1h: "1H 涨跌", ret4h: "4H 涨跌", ret24h: "24H 涨跌",
  drawdown24: "24H 回撤", volume_ratio: "成交量比", spread_pct: "买卖价差",
};

const regimeLabels = { trending: "趋势行情", mean_reverting: "震荡行情", uncertain: "不确定" };

function usd(v) { return moneyFmt.format(Number(v || 0)); }
function num(v, d = 4) { return Number(v || 0).toLocaleString("zh-CN", { maximumFractionDigits: d }); }
function pct(v) { const n = Number(v || 0); return `${n >= 0 ? "+" : ""}${num(n, 3)}%`; }
function cls(v) { const n = Number(v || 0); return n > 0 ? "good" : n < 0 ? "bad" : ""; }

// ── TradingView Chart ──
let chart = null, candleSeries = null, volumeSeries = null, ema8Line = null, ema21Line = null;

function initChart() {
  const container = $("priceChart");
  if (!container || typeof LightweightCharts === "undefined") return;
  chart = LightweightCharts.createChart(container, {
    width: container.clientWidth, height: 340,
    layout: { background: { type: "solid", color: "#080c14" }, textColor: "#7a8ba0", fontSize: 11, fontFamily: "Inter" },
    grid: { vertLines: { color: "rgba(255,255,255,0.03)" }, horzLines: { color: "rgba(255,255,255,0.03)" } },
    crosshair: { mode: 0 },
    rightPriceScale: { borderColor: "rgba(255,255,255,0.06)", scaleMargins: { top: 0.1, bottom: 0.25 } },
    timeScale: { borderColor: "rgba(255,255,255,0.06)", timeVisible: true, secondsVisible: false },
  });
  candleSeries = chart.addCandlestickSeries({
    upColor: "#10b981", downColor: "#f43f5e", borderUpColor: "#10b981", borderDownColor: "#f43f5e",
    wickUpColor: "#10b981", wickDownColor: "#f43f5e",
  });
  volumeSeries = chart.addHistogramSeries({
    priceFormat: { type: "volume" }, priceScaleId: "",
    scaleMargins: { top: 0.8, bottom: 0 },
  });
  ema8Line = chart.addLineSeries({ color: "rgba(245,158,11,0.6)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
  ema21Line = chart.addLineSeries({ color: "rgba(59,130,246,0.5)", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
  new ResizeObserver(() => chart && chart.applyOptions({ width: container.clientWidth })).observe(container);
}

function parseTime(ts) {
  if (!ts) return 0;
  const d = new Date(ts);
  return Math.floor(d.getTime() / 1000);
}

function computeEMA(closes, period) {
  const alpha = 2 / (period + 1);
  const result = [closes[0]];
  for (let i = 1; i < closes.length; i++) result.push(closes[i] * alpha + result[i - 1] * (1 - alpha));
  return result;
}

function renderChart(state) {
  const candles = state.candles || [];
  if (!chart || candles.length < 2) return;
  const data = candles.map(c => ({ time: parseTime(c.ts), open: c.open, high: c.high, low: c.low, close: c.close }));
  const volData = candles.map(c => ({
    time: parseTime(c.ts), value: c.volume_usdt || 0,
    color: c.close >= c.open ? "rgba(16,185,129,0.15)" : "rgba(244,63,94,0.15)",
  }));
  candleSeries.setData(data);
  volumeSeries.setData(volData);
  // EMA overlays
  const closes = candles.map(c => c.close);
  const e8 = computeEMA(closes, 8), e21 = computeEMA(closes, 21);
  ema8Line.setData(candles.map((c, i) => ({ time: parseTime(c.ts), value: e8[i] })));
  ema21Line.setData(candles.map((c, i) => ({ time: parseTime(c.ts), value: e21[i] })));
  // Buy/sell markers
  const trades = state.trades || [];
  const markers = trades.filter(t => candles.some(c => c.ts === t.ts)).map(t => ({
    time: parseTime(t.ts),
    position: t.side === "buy" ? "belowBar" : "aboveBar",
    color: t.side === "buy" ? "#10b981" : "#f43f5e",
    shape: t.side === "buy" ? "arrowUp" : "arrowDown",
    text: t.side === "buy" ? "B" : "S",
  })).sort((a, b) => a.time - b.time);
  if (markers.length) candleSeries.setMarkers(markers);
  chart.timeScale().fitContent();
}

// ── Render Functions ──

function renderNotice(state) {
  const parts = [];
  if (state.action?.message) parts.push(state.action.message);
  if (state.warning) parts.push(`⚠️ ${state.warning}`);
  $("notice").hidden = !parts.length;
  $("notice").textContent = parts.join(" | ");
}

function renderMetrics(state) {
  $("netAssets").textContent = usd(state.metrics.net_assets);
  $("lastPrice").textContent = usd(state.market.last);
  $("cash").textContent = usd(state.metrics.cash);
  const pnl = $("netPnl");
  pnl.textContent = usd(state.metrics.net_pnl);
  pnl.className = cls(state.metrics.net_pnl);
  $("source").textContent = state.market.source === "okx" ? "OKX Real-time" : "样例数据";
  $("updatedAt").textContent = `${state.market.symbol} · ${state.market.updated_at}`;
}

function renderRegime(state) {
  const r = state.regime;
  if (!r) {
    $("regimeBadge").className = "regime-badge uncertain";
    $("regimeBadge").textContent = "未启用";
    return;
  }
  $("regimeBadge").className = `regime-badge ${r.regime}`;
  $("regimeBadge").textContent = regimeLabels[r.regime] || r.regime;
  $("adxBar").style.width = `${Math.min(100, r.adx)}%`;
  $("adxVal").textContent = num(r.adx, 1);
  $("hurstBar").style.width = `${Math.min(100, r.hurst * 100)}%`;
  $("hurstVal").textContent = num(r.hurst, 3);
  $("bbBar").style.width = `${Math.min(100, r.bb_width * 5)}%`;
  $("bbVal").textContent = num(r.bb_width, 1);
  const dir = r.trend_direction === "up" ? "↑ 上升" : r.trend_direction === "down" ? "↓ 下降" : "→ 横盘";
  const tf = state.timeframes;
  const tfInfo = tf ? ` · 多TF: 1H=${tf.trend_1h} 4H=${tf.trend_4h} 日=${tf.trend_daily}` : "";
  $("trendInfo").textContent = `趋势 ${dir} · 置信度 ${num(r.confidence * 100, 0)}%${tfInfo}`;
}

function renderFactors(state) {
  $("signalVerdict").textContent = state.signal.verdict === "buy" ? "✦ 可买入" : state.signal.verdict === "sell" ? "✧ 偏卖出" : "◇ 观察";
  $("signalVerdict").style.borderColor = state.signal.verdict === "buy" ? "var(--good)" : state.signal.verdict === "sell" ? "var(--bad)" : "var(--line)";
  $("signalScore").textContent = num(state.signal.score, 1);
  $("signalReason").textContent = state.signal.reason;
  const weights = state.settings.factor_weights || {};
  $("factors").innerHTML = Object.entries(state.signal.factors || {}).map(([k, v]) => {
    const max = Number(weights[k] || 1) * 1.5; // regime mult can boost up to 1.5x
    const w = Math.max(0, Math.min(100, (Number(v) / max) * 100));
    return `<div class="factor"><span class="factor-name">${factorLabels[k] || k}</span><div class="factor-bar"><div class="factor-bar-fill" style="width:${w}%"></div></div><span class="factor-val">${num(v, 1)}</span></div>`;
  }).join("");
}

function renderPosition(state) {
  const root = $("position");
  if (!state.position) {
    root.innerHTML = `<p class="muted" style="font-size:13px">当前没有 BTC 持仓。多因子评分超阈值时自动买入。</p>`;
    return;
  }
  const p = state.position;
  root.innerHTML = `<div class="position-grid">
    <div class="position-cell"><span>数量</span><strong>${num(p.quantity, 8)} BTC</strong></div>
    <div class="position-cell"><span>净成本价</span><strong>${usd(p.avg_cost_price)}</strong></div>
    <div class="position-cell"><span>当前估值</span><strong>${usd(p.estimated_sell_value)}</strong></div>
    <div class="position-cell"><span>费用后盈亏</span><strong class="${cls(p.unrealized_pnl)}">${usd(p.unrealized_pnl)}</strong></div>
    <div class="position-cell"><span>盈亏率</span><strong class="${cls(p.unrealized_pct)}">${pct(p.unrealized_pct)}</strong></div>
    <div class="position-cell"><span>持仓时间</span><strong>${num(p.age_hours, 1)}h</strong></div>
  </div>`;
}

function renderIndicators(state) {
  const ind = state.signal.indicators || {};
  $("indicators").innerHTML = Object.entries(ind).map(([k, v]) => {
    const suf = k.includes("pct") || k.startsWith("ret") || k.includes("drawdown") ? "%" : "";
    return `<dt>${indicatorLabels[k] || k}</dt><dd>${num(v, 4)}${suf}</dd>`;
  }).join("");
}

function renderTrades(state) {
  const body = $("tradesBody");
  if (!state.trades.length) { body.innerHTML = `<tr><td colspan="7" class="muted">暂无交易</td></tr>`; return; }
  body.innerHTML = state.trades.slice(0, 30).map(t => `<tr>
    <td>${(t.ts || "").replace("T", " ")}</td>
    <td><span class="${t.side === 'buy' ? 'good' : 'bad'}">${t.side === "buy" ? "买入" : "卖出"}</span></td>
    <td>${usd(t.fill_price)}</td><td>${num(t.quantity, 8)}</td><td>${usd(t.notional)}</td>
    <td>${usd(t.fee)}</td><td style="font-size:12px">${t.reason}</td>
  </tr>`).join("");
}

function renderFeeAndEvents(state) {
  const s = state.settings;
  const items = [
    ["初始资金", `${usd(s.initial_cash)}`], ["交易品种", s.symbol],
    ["手续费", `${num((s.use_taker_fee ? s.taker_fee_rate : s.maker_fee_rate) * 100, 3)}%`],
    ["滑点", `${num(s.slippage_rate * 100, 3)}%`],
    ["仓位模式", s.smart_sizing_enabled ? "智能（ATR+Kelly）" : `固定 ${num(s.buy_cash_fraction * 100, 0)}%`],
    ["止损/止盈", `${pct(s.stop_loss_pct)} / ${pct(s.take_profit_pct)}`],
    ["市场状态", s.regime_filter_enabled ? "已启用" : "关闭"],
  ];
  $("feeModel").innerHTML = items.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
  $("events").innerHTML = state.events.length
    ? state.events.slice(0, 5).map(e => `<div class="event">${(e.ts || "").replace("T", " ")} · ${e.message}</div>`).join("")
    : `<div class="event">等待第一次策略运行。</div>`;
}

function renderBacktest(state) {
  const root = $("backtest");
  if (!state.backtest) {
    root.innerHTML = `<p class="muted" style="font-size:13px">点击"运行回测"后，会用最近 1H K 线做防泄漏回测 + 蒙特卡洛验证。</p>`;
    return;
  }
  const s = state.backtest.summary;
  const bm = state.backtest.benchmark;
  const opt = state.backtest.optimization;
  const mc = state.backtest.montecarlo;
  const baselines = state.backtest.baselines;
  const dq = state.backtest.data_quality;
  const best = opt?.best;

  root.innerHTML = `
    <div class="backtest-grid">
      <div class="backtest-cell"><span>最终资产</span><strong>${usd(s.final_assets)}</strong></div>
      <div class="backtest-cell"><span>总收益</span><strong class="${cls(s.total_return_pct)}">${pct(s.total_return_pct)}</strong></div>
      <div class="backtest-cell"><span>最大回撤</span><strong class="bad">${pct(s.max_drawdown_pct)}</strong></div>
      <div class="backtest-cell"><span>交易/胜率</span><strong>${s.trade_count}笔 · ${num(s.win_rate_pct,1)}%</strong></div>
      <div class="backtest-cell"><span>Sharpe</span><strong>${num(s.sharpe_ratio || 0, 2)}</strong></div>
      <div class="backtest-cell"><span>Sortino</span><strong>${num(s.sortino_ratio || 0, 2)}</strong></div>
      <div class="backtest-cell"><span>Calmar</span><strong>${num(s.calmar_ratio || 0, 2)}</strong></div>
      <div class="backtest-cell"><span>盈亏比</span><strong>${num(s.profit_factor || 0, 2)}</strong></div>
    </div>
    <div class="research-grid">
      ${bm ? `<div class="research-card"><span>买入持有基准</span>
        <strong class="${cls(bm.total_return_pct)}">${pct(bm.total_return_pct)}</strong>
        <small>${bm.position_cap_pct}% 仓位上限，同扣费</small></div>` : ""}
      ${baselines?.best ? `<div class="research-card"><span>最佳基准：${baselines.best.name}</span>
        <strong class="${cls(baselines.best.total_return_pct)}">${pct(baselines.best.total_return_pct)}</strong>
        <small>${Object.keys(baselines.items || {}).length} 个基准 · 数据缺口 ${dq?.gap_count ?? 0}</small></div>` : ""}
      ${mc && mc.n_trades > 0 ? `<div class="research-card"><span>Bootstrap路径 (${mc.n_simulations}次)</span>
        <strong class="${cls(mc.median_final_return_pct)}">${pct(mc.median_final_return_pct)}</strong>
        <small>亏损概率 ${num(mc.loss_probability,1)}% · 5%收益 ${pct(mc.p05_final_return_pct)} · P95回撤 ${pct(mc.p95_max_drawdown_pct)}</small></div>` : ""}
      ${best ? `<div class="research-card"><span>${opt.robust_candidate_found ? "✓ 验证通过参数" : "训练最优参数"}</span>
        <strong class="${cls(best.test_summary.total_return_pct)}">验证 ${pct(best.test_summary.total_return_pct)}</strong>
        <small>训练 ${pct(best.train_summary.total_return_pct)} · Sharpe ${num(best.test_summary.sharpe_ratio||0,2)}</small></div>`
      : `<div class="research-card"><span>参数搜索</span><strong>--</strong><small>${opt?.reason || "等待更多数据"}</small></div>`}
    </div>
    <p class="muted" style="font-size:11px;margin-top:8px">${state.backtest.leakage_control}。热身 ${s.warmup_bars} · 样本 ${s.bars} · 测试 ${s.tested_bars} 根 K 线。${s.avg_trade_duration_hours ? `平均持仓 ${num(s.avg_trade_duration_hours,1)}h` : ""}</p>`;
}

// ── Main Render ──
function render(state) {
  renderNotice(state); renderMetrics(state); renderRegime(state);
  renderFactors(state); renderPosition(state); renderIndicators(state);
  renderTrades(state); renderFeeAndEvents(state); renderBacktest(state);
  renderChart(state);
}

// ── API ──
async function request(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error(`请求失败：${r.status}`);
  return r.json();
}

function setLoading(on) {
  $("loadingOverlay").hidden = !on;
  for (const id of ["refreshBtn", "stepBtn", "backtestBtn", "resetBtn"]) $(id).disabled = on;
}

async function loadState() {
  try { render(await request("/api/state")); } catch (e) { console.error(e); }
}

async function runAction(path) {
  setLoading(true);
  try { render(await request(path, { method: "POST", body: "{}" })); }
  catch (e) { $("notice").hidden = false; $("notice").textContent = e.message; }
  finally { setLoading(false); }
}

// ── Auto Refresh ──
let autoRefreshTimer = null;
function toggleAutoRefresh(on) {
  clearInterval(autoRefreshTimer);
  autoRefreshTimer = null;
  if (on) autoRefreshTimer = setInterval(() => runAction("/api/refresh"), 60000);
}
$("autoRefreshToggle").addEventListener("change", (e) => toggleAutoRefresh(e.target.checked));

// ── Events ──
$("refreshBtn").addEventListener("click", () => runAction("/api/refresh"));
$("stepBtn").addEventListener("click", () => runAction("/api/step"));
$("backtestBtn").addEventListener("click", () => runAction("/api/backtest"));
const dialog = $("resetDialog");
$("resetBtn").addEventListener("click", () => dialog.showModal());
$("confirmResetBtn").addEventListener("click", (e) => { e.preventDefault(); dialog.close(); runAction("/api/reset"); });

// ── Init ──
initChart();
loadState();
