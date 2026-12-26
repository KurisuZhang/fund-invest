/* Fund True Cost Tracker SPA — Zero-dependency clean ES frontend */

const state = {
  view: "overview",        // "overview" | "fund"
  selectedFundId: null,
  scope: localStorage.getItem("fund_scope") || "current",  // "current" | "all"
  activeTab: "t_rounds",   // "t_rounds" | "transactions" | "open_lots"
  overview: null,
  fundDetail: null,
  expandedRounds: new Set(),
  showCancelled: true,
  txTypeFilter: "ALL",
  cyclesExpanded: false,
  importPreviewRecords: [],
  activeSyncTimer: null,
  pasteHandler: null,
};

// ---------------- Formatters ----------------
function fmtMoney(v, signed = false) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  if (signed && Math.abs(n) < 0.005) return "-";
  const abs = Math.abs(n).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (signed) return (n > 0 ? "+" : "-") + abs;
  return (n < 0 ? "-" : "") + abs;
}

function fmtNav(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(4);
}

function fmtPct(v, signed = true) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  if (signed && Math.abs(n) < 0.005) return "-";
  const prefix = signed ? (n > 0 ? "+" : "") : "";
  return `${prefix}${n.toFixed(2)}%`;
}

function signClass(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "zero";
  const n = Number(v);
  if (n > 0.0001) return "pos";
  if (n < -0.0001) return "neg";
  return "zero";
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function txTypeBadge(t) {
  if (t === "买入" || t === "定投" || t === "转入") return `<span class="tag tag-buy">${esc(t)}</span>`;
  if (t === "卖出" || t === "转出") return `<span class="tag tag-sell">${esc(t)}</span>`;
  if (t === "现金分红" || t === "红利再投资") return `<span class="tag tag-div">${esc(t)}</span>`;
  return `<span class="tag tag-muted">${esc(t)}</span>`;
}

function toast(msg, type = "info") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

async function api(url, opts = {}) {
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || `请求失败 (${resp.status})`);
  return data;
}

// ---------------- Data Loading ----------------
async function loadOverview() {
  state.overview = await api(`/api/overview?scope=${encodeURIComponent(state.scope)}`);
  renderSidebar();
  if (state.view === "overview") renderOverview();
}

async function loadFundDetail(fundId) {
  state.selectedFundId = fundId;
  state.view = "fund";
  state.fundDetail = await api(`/api/funds/${fundId}?scope=${encodeURIComponent(state.scope)}`);
  renderSidebar();
  renderFundDetail();
}

async function refreshCurrentView() {
  await loadOverview();
  if (state.view === "fund" && state.selectedFundId) {
    await loadFundDetail(state.selectedFundId);
  }
}

// ---------------- Sidebar ----------------
function renderSidebar() {
  const ov = state.overview;
  const navOv = document.getElementById("navOverviewBtn");
  navOv.classList.toggle("active", state.view === "overview");
  const metaEl = document.getElementById("navOverviewMeta");
  if (ov) {
    const s = ov.summary;
    metaEl.innerHTML = `<span>${s.fund_count} 只基金</span><span class="num ${signClass(s.total_true_pnl)}">${fmtMoney(s.total_true_pnl, true)}</span>`;
  }

  const listEl = document.getElementById("sidebarFundList");
  if (!ov || !ov.funds.length) {
    listEl.innerHTML = `<div style="padding:12px 10px;color:var(--ink-muted);font-size:12.5px;">暂无基金，点击右上角「+ 新增基金」开始</div>`;
    return;
  }

  listEl.innerHTML = ov.funds.map(({ fund, analysis }) => {
    const m = analysis.metrics;
    const isAct = state.view === "fund" && state.selectedFundId === fund.id;
    const dotCls = m.true_pnl > 0 ? "up" : (m.true_pnl < 0 ? "down" : "");
    return `
      <button class="nav-item ${isAct ? "active" : ""}" data-fund-id="${fund.id}">
        <span class="nav-dot ${dotCls}"></span>
        <div class="nav-info">
          <div class="nav-name" title="${esc(fund.name)}">${esc(fund.name)}</div>
          <div class="nav-meta">
            <span class="num">${esc(fund.code || "未绑代码")} · 成本 ${m.current_shares > 0 ? fmtNav(m.true_holding_cost) : "—"}</span>
            <span class="num ${signClass(m.true_pnl)}">${m.true_pnl !== null ? fmtMoney(m.true_pnl, true) : "—"}</span>
          </div>
        </div>
      </button>
    `;
  }).join("");

  listEl.querySelectorAll(".nav-item").forEach(btn => {
    btn.addEventListener("click", () => loadFundDetail(Number(btn.dataset.fundId)));
  });
}

// ---------------- View A: Multi-Fund Overview ----------------
function renderOverview() {
  const main = document.getElementById("mainContent");
  const ov = state.overview;
  if (!ov) return;
  const s = ov.summary;
  const scopeLabel = state.scope === "current" ? "当前持仓周期" : "历史全周期合并";

  const rowsHtml = ov.funds.length
    ? ov.funds.map(({ fund, analysis }) => {
        const m = analysis.metrics;
        const effNav = m.effective_nav;
        const isManual = fund.manual_nav !== null && fund.manual_nav !== undefined;
        let gapHtml = "—";
        if (m.breakeven_gap_pct !== null) {
          if (m.breakeven_gap_pct > 0.01) {
            gapHtml = `<span class="num neg">距回本 +${m.breakeven_gap_pct.toFixed(1)}%</span>`;
          } else {
            gapHtml = `<span class="num pos">超成本 +${Math.abs(m.breakeven_gap_pct).toFixed(1)}%</span>`;
          }
        } else if (m.is_negative_cost) {
          gapHtml = `<span class="tag tag-buy">已回本(负成本)</span>`;
        }
        return `
          <tr class="clickable" data-open-fund="${fund.id}">
            <td>
              <div style="font-weight:700;color:var(--ink);">${esc(fund.name)}</div>
              <div style="font-size:11.5px;color:var(--ink-muted);" class="num">
                ${esc(fund.code || "未绑定代码")}
                ${analysis.has_closed_cycles ? ` · 共 ${analysis.cycle_count} 轮周期` : ""}
              </div>
            </td>
            <td class="r num">${fmtMoney(m.current_shares)}</td>
            <td class="r">
              <div class="num" style="font-weight:700;">${fmtNav(effNav)}</div>
              <div style="font-size:11px;color:var(--ink-muted);">
                ${isManual ? "手动测算" : esc(fund.latest_nav_date || "未更新")}
                ${!isManual && fund.latest_nav_change_pct !== null ? `<span class="num ${signClass(fund.latest_nav_change_pct)}"> ${fmtPct(fund.latest_nav_change_pct)}</span>` : ""}
              </div>
            </td>
            <td class="r num" style="color:var(--ink-secondary);">${m.current_shares > 0 ? fmtNav(m.open_base_avg_cost) : "—"}</td>
            <td class="r">
              <div class="num" style="font-weight:800;font-size:14px;">${m.current_shares > 0 ? fmtNav(m.true_holding_cost) : "—"}</div>
              <div style="font-size:11px;">${gapHtml}</div>
            </td>
            <td class="r num">${fmtMoney(m.net_invested)}</td>
            <td class="r num">${fmtMoney(m.market_value)}</td>
            <td class="r num ${signClass(m.lifo_realized_pnl)}" style="font-weight:700;">${fmtMoney(m.lifo_realized_pnl, true)}</td>
            <td class="r">
              <div class="num ${signClass(m.true_pnl)}" style="font-weight:800;">${fmtMoney(m.true_pnl, true)}</div>
              <div class="num ${signClass(m.true_roi_pct)}" style="font-size:11.5px;">${fmtPct(m.true_roi_pct)}</div>
            </td>
          </tr>
        `;
      }).join("")
    : `<tr><td colspan="9"><div class="empty-state">还没有添加基金，点击右上角「+ 新增基金」开始</div></td></tr>`;

  main.innerHTML = `
    <div class="page-head">
      <div>
        <div class="page-title-row">
          <h1 class="page-title">多基金总览看板</h1>
          <span class="cycle-badge">${scopeLabel}</span>
        </div>
        <div style="font-size:12.5px;color:var(--ink-muted);margin-top:4px;">
          真实持仓成本 =（累计买入实际支付 − 累计卖出实际到账）÷ 当前持有份额，自动计入全部做 T 盈亏与手续费
        </div>
      </div>
    </div>

    <div class="kpi-grid-4">
      <div class="kpi-card">
        <div class="kpi-label"><span>总真实盈亏</span><span class="num ${signClass(s.total_true_roi_pct)}">${fmtPct(s.total_true_roi_pct)}</span></div>
        <div class="kpi-value num ${signClass(s.total_true_pnl)}">${fmtMoney(s.total_true_pnl, true)}</div>
        <div class="kpi-sub">总市值 − 累计净投入（红涨绿跌）</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label"><span>当前总市值 (元)</span><span>${s.fund_count} 只持仓</span></div>
        <div class="kpi-value num">${fmtMoney(s.total_market_value)}</div>
        <div class="kpi-sub">按各基金最新/测算净值汇总</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label"><span>累计净投入 (元)</span></div>
        <div class="kpi-value num">${fmtMoney(s.total_net_invested)}</div>
        <div class="kpi-sub num">买 ${fmtMoney(s.total_buy)} · 卖 ${fmtMoney(s.total_sell)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label"><span>LIFO 累计落袋收益 (元)</span></div>
        <div class="kpi-value num ${signClass(s.total_lifo_realized_pnl)}">${fmtMoney(s.total_lifo_realized_pnl, true)}</div>
        <div class="kpi-sub">按就近原则已实现的做 T 与卖出净盈亏</div>
      </div>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>基金名称 / 代码</th>
            <th class="r">持有份额(份)</th>
            <th class="r">最新/测算净值</th>
            <th class="r">底仓原始均价</th>
            <th class="r">真实持仓成本(回本线)</th>
            <th class="r">当前净投入(元)</th>
            <th class="r">当前市值(元)</th>
            <th class="r">LIFO 落袋收益</th>
            <th class="r">真实盈亏 / 收益率</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;

  main.querySelectorAll("tr[data-open-fund]").forEach(tr => {
    tr.addEventListener("click", () => loadFundDetail(Number(tr.dataset.openFund)));
  });
}

// ---------------- View B: Single Fund Detail ----------------
function renderFundDetail() {
  const main = document.getElementById("mainContent");
  const detail = state.fundDetail;
  if (!detail) return;

  const { fund, analysis, transactions } = detail;
  const m = analysis.metrics;
  const isManual = fund.manual_nav !== null && fund.manual_nav !== undefined;

  let gapPill = "";
  if (m.is_negative_cost) {
    gapPill = `<span class="pill-light up">已收回全部本金 · 负成本持仓</span>`;
  } else if (m.breakeven_gap_pct !== null) {
    if (m.breakeven_gap_pct > 0.01) {
      gapPill = `<span class="pill-light down">距回本还需涨 +${m.breakeven_gap_pct.toFixed(2)}%</span>`;
    } else {
      gapPill = `<span class="pill-light up">已超回本线 +${Math.abs(m.breakeven_gap_pct).toFixed(2)}%</span>`;
    }
  }

  const closedBannerHtml = analysis.has_closed_cycles ? `
    <div class="cycles-banner">
      <div class="cycles-banner-head">
        <div>
          <strong>周期提示：</strong>
          这只基金历史上已完成 <strong>${analysis.closed_cycles.length}</strong> 轮清仓，归档累计落袋
          <strong class="num ${signClass(analysis.historical_closed_pnl)}">${fmtMoney(analysis.historical_closed_pnl, true)} 元</strong>。
          当前视图为 <strong>${state.scope === "current" ? `第 ${analysis.current_cycle.cycle_index} 轮当前周期` : "历史全周期合并"}</strong>
          （对比：当前周期成本 <span class="num">${fmtNav(analysis.current_metrics.true_holding_cost)}</span> vs 全周期合并成本 <span class="num">${fmtNav(analysis.all_metrics.true_holding_cost)}</span>）
        </div>
        <button class="btn btn-sm btn-secondary" id="toggleCyclesDetailBtn">
          ${state.cyclesExpanded ? "收起历史周期" : "查看历史清仓周期"}
        </button>
      </div>
      ${state.cyclesExpanded ? `
        <div class="cycles-detail-grid">
          ${analysis.closed_cycles.map(c => `
            <div class="cycle-mini-card">
              <div style="display:flex;justify-content:space-between;font-weight:700;">
                <span>第 ${c.cycle_index} 轮（已清仓）</span>
                <span class="num ${signClass(c.realized_pnl)}">${fmtMoney(c.realized_pnl, true)} 元 (${fmtPct(c.roi_pct)})</span>
              </div>
              <div style="color:var(--ink-muted);margin-top:4px;" class="num">
                ${esc(c.start_date)} ~ ${esc(c.end_date)} · 共 ${c.tx_count} 笔
              </div>
              <div style="color:var(--ink-secondary);margin-top:3px;" class="num">
                买 ${fmtMoney(c.total_buy)} → 卖 ${fmtMoney(c.total_sell)}
              </div>
            </div>
          `).join("")}
        </div>
      ` : ""}
    </div>
  ` : "";

  const tReduceSign = m.cost_reduction_by_t >= 0 ? "拉低" : "抬高";
  const tReduceAbs = Math.abs(m.cost_reduction_by_t).toFixed(4);

  main.innerHTML = `
    <div class="page-head">
      <div>
        <div class="page-title-row">
          <h1 class="page-title">${esc(fund.name)}</h1>
          <span class="code-badge">${esc(fund.code || "未绑代码")}</span>
          <span class="cycle-badge">${state.scope === "current" ? `第 ${analysis.current_cycle.cycle_index || 1} 轮当前周期` : "历史全周期合并"}</span>
          <button class="btn btn-sm btn-ghost" id="editFundBtn">编辑/绑定代码</button>
        </div>
      </div>

      <div class="action-strip">
        <button class="btn btn-accent" id="oppoSyncBtn">📱 一键同步 OPPO 投屏</button>
        <button class="btn btn-secondary" id="hybridImportBtn">⬆ 混合导入 (Excel/截图/文本/PDF)</button>
        <button class="btn btn-primary" id="addTxBtn">+ 记一笔</button>
        <button class="btn btn-secondary" id="exportExcelBtn">导出 Excel</button>
      </div>
    </div>

    <!-- Live NAV & Manual Simulation Bar -->
    <div class="nav-control-bar">
      <div class="nav-live-info">
        <div>
          <span style="font-size:12px;color:var(--ink-muted);font-weight:600;">当前采用净值</span>
          <div style="display:flex;align-items:baseline;gap:8px;margin-top:2px;">
            <span class="nav-live-price num">${fmtNav(m.effective_nav)}</span>
            ${isManual
              ? `<span class="tag tag-warn">手动预估测算中</span><span style="font-size:12px;color:var(--ink-muted);" class="num">官方最新: ${fmtNav(fund.latest_nav)} (${esc(fund.latest_nav_date || "-")})</span>`
              : `<span style="font-size:12px;color:var(--ink-muted);" class="num">官方净值 · ${esc(fund.latest_nav_date || "未拉取")}</span>
                 ${fund.latest_nav_change_pct !== null ? `<span class="num ${signClass(fund.latest_nav_change_pct)}" style="font-weight:700;font-size:12.5px;">${fmtPct(fund.latest_nav_change_pct)}</span>` : ""}`
            }
          </div>
        </div>
        <button class="btn btn-sm btn-secondary" id="refreshFundNavBtn" ${fund.code ? "" : "disabled"}>↻ 拉取最新净值</button>
      </div>

      <div class="manual-nav-group">
        <span style="font-size:12.5px;color:var(--ink-secondary);font-weight:600;">盘中预估净值测算：</span>
        <input type="number" step="0.0001" class="input-inline" id="manualNavInput"
               placeholder="${fund.latest_nav ? fmtNav(fund.latest_nav) : "输入净值"}"
               value="${isManual ? fund.manual_nav : ""}" />
        <button class="btn btn-sm btn-primary" id="applyManualNavBtn">应用测算</button>
        ${isManual ? `<button class="btn btn-sm btn-secondary" id="clearManualNavBtn">恢复官方净值</button>` : ""}
      </div>
    </div>

    ${closedBannerHtml}

    <!-- Hero True Cost Breakdown -->
    <div class="cost-hero">
      <div>
        <div class="cost-hero-main-label">
          <span>真实持仓成本（整体回本净值）</span>
          ${gapPill}
        </div>
        <div class="cost-hero-number num">${m.current_shares > 0 ? fmtNav(m.true_holding_cost) : "已清仓"}</div>
        <div class="cost-hero-formula num">
          <span>底仓原始均价 ${fmtNav(m.open_base_avg_cost)}</span>
          <span>${m.cost_reduction_by_t >= 0 ? "−" : "+"}</span>
          <span>做 T ${tReduceSign} ${tReduceAbs}</span>
          <span>= ${fmtNav(m.true_holding_cost)}</span>
        </div>
      </div>

      <div class="hero-stat-box">
        <div class="hero-stat-label">真实盈亏 & 收益率</div>
        <div class="hero-stat-val num" style="color:${m.true_pnl > 0 ? "#fecaca" : (m.true_pnl < 0 ? "#a7f3d0" : "#fff")};">
          ${fmtMoney(m.true_pnl, true)} 元
        </div>
        <div class="hero-stat-sub num">
          收益率 ${fmtPct(m.true_roi_pct)} · 当前市值 ${fmtMoney(m.market_value)} 元
        </div>
      </div>

      <div class="hero-stat-box">
        <div class="hero-stat-label">LIFO 就近原则已落袋收益</div>
        <div class="hero-stat-val num" style="color:${m.lifo_realized_pnl > 0 ? "#fecaca" : (m.lifo_realized_pnl < 0 ? "#a7f3d0" : "#fff")};">
          ${fmtMoney(m.lifo_realized_pnl, true)} 元
        </div>
        <div class="hero-stat-sub num">
          做 T 共 ${m.t_stats.round_count} 轮 · 胜率 ${m.t_stats.win_rate_pct !== null ? m.t_stats.win_rate_pct.toFixed(1) + "%" : "—"}
        </div>
      </div>
    </div>

    <!-- Compact KPI Strip -->
    <div class="kpi-grid-5">
      <div class="kpi-card">
        <div class="kpi-label">当前持有份额 (份)</div>
        <div class="kpi-value num" style="font-size:19px;">${fmtMoney(m.current_shares)}</div>
        <div class="kpi-sub">${m.open_lots.length} 笔未卖出底仓批次</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">当前净投入 (元)</div>
        <div class="kpi-value num" style="font-size:19px;">${fmtMoney(m.net_invested)}</div>
        <div class="kpi-sub">累计买 − 累计卖 − 分红</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">累计买入支付 (元)</div>
        <div class="kpi-value num" style="font-size:19px;">${fmtMoney(m.total_buy)}</div>
        <div class="kpi-sub num">含手续费 ${fmtMoney(m.total_fees)} 元</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">累计卖出到账 (元)</div>
        <div class="kpi-value num" style="font-size:19px;">${fmtMoney(m.total_sell)}</div>
        <div class="kpi-sub">${m.total_cash_dividend > 0 ? `现金分红 ${fmtMoney(m.total_cash_dividend)}` : "到账额已扣赎回费"}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">底仓原始投入 (元)</div>
        <div class="kpi-value num" style="font-size:19px;">${fmtMoney(m.open_base_cost)}</div>
        <div class="kpi-sub num">未卖底仓均价 ${fmtNav(m.open_base_avg_cost)}</div>
      </div>
    </div>

    <!-- Tabs -->
    <div class="tabs-bar">
      <div class="tabs-list">
        <button class="tab-btn ${state.activeTab === "t_rounds" ? "active" : ""}" data-tab="t_rounds">
          LIFO 做 T 自动配对复盘 <span class="tab-count">${m.t_rounds.length}</span>
        </button>
        <button class="tab-btn ${state.activeTab === "transactions" ? "active" : ""}" data-tab="transactions">
          交易流水明细 <span class="tab-count">${transactions.length}</span>
        </button>
        <button class="tab-btn ${state.activeTab === "open_lots" ? "active" : ""}" data-tab="open_lots">
          剩余未卖底仓批次 <span class="tab-count">${m.open_lots.length}</span>
        </button>
      </div>
      <div id="tabToolbar"></div>
    </div>

    <div id="tabContent"></div>
  `;

  // Bind top fund actions
  document.getElementById("editFundBtn").onclick = () => openFundModal(fund);
  document.getElementById("oppoSyncBtn").onclick = () => openOppoSyncModal(fund);
  document.getElementById("hybridImportBtn").onclick = () => openHybridImportModal(fund);
  document.getElementById("addTxBtn").onclick = () => openTxModal(fund, null);
  document.getElementById("exportExcelBtn").onclick = () => {
    window.location.href = `/api/funds/${fund.id}/export/excel?scope=${encodeURIComponent(state.scope)}`;
  };
  document.getElementById("refreshFundNavBtn").onclick = async () => {
    try {
      await api(`/api/funds/${fund.id}/refresh-nav`, { method: "POST" });
      toast("已拉取最新官方净值", "success");
      await refreshCurrentView();
    } catch (e) {
      toast(e.message, "error");
    }
  };
  document.getElementById("applyManualNavBtn").onclick = async () => {
    const val = parseFloat(document.getElementById("manualNavInput").value);
    if (!val || val <= 0) {
      toast("请输入大于 0 的预估净值", "error");
      return;
    }
    await api(`/api/funds/${fund.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manual_nav: val }),
    });
    toast(`已切换至测算净值 ${val.toFixed(4)}`, "success");
    await refreshCurrentView();
  };
  const clearBtn = document.getElementById("clearManualNavBtn");
  if (clearBtn) {
    clearBtn.onclick = async () => {
      await api(`/api/funds/${fund.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ manual_nav: null }),
      });
      toast("已恢复使用官方最新净值", "success");
      await refreshCurrentView();
    };
  }
  const cycBtn = document.getElementById("toggleCyclesDetailBtn");
  if (cycBtn) {
    cycBtn.onclick = () => {
      state.cyclesExpanded = !state.cyclesExpanded;
      renderFundDetail();
    };
  }

  main.querySelectorAll(".tab-btn").forEach(btn => {
    btn.onclick = () => {
      state.activeTab = btn.dataset.tab;
      renderFundDetail();
    };
  });

  renderActiveTab();
}

function renderActiveTab() {
  const { fund, analysis, transactions } = state.fundDetail;
  const m = analysis.metrics;
  const toolbar = document.getElementById("tabToolbar");
  const container = document.getElementById("tabContent");

  if (state.activeTab === "t_rounds") {
    toolbar.innerHTML = `<span style="font-size:12px;color:var(--ink-muted);">按每次卖出汇总为 1 轮，点击任意行可展开查看吃掉的买入明细</span>`;
    const rounds = m.t_rounds;
    if (!rounds.length) {
      container.innerHTML = `<div class="card empty-state">当前周期尚无卖出记录，有卖出后会自动按就近原则生成做 T 复盘明细。</div>`;
      return;
    }

    const summaryHtml = `
      <div class="t-summary-strip">
        <div class="t-summary-item"><span class="lbl">总做 T 轮次</span><span class="val num">${m.t_stats.round_count} 轮</span></div>
        <div class="t-summary-item"><span class="lbl">胜 / 负</span><span class="val num"><span class="pos">${m.t_stats.win_count}胜</span> / <span class="neg">${m.t_stats.loss_count}负</span></span></div>
        <div class="t-summary-item"><span class="lbl">整体胜率</span><span class="val num pos">${m.t_stats.win_rate_pct !== null ? m.t_stats.win_rate_pct.toFixed(1) + "%" : "—"}</span></div>
        <div class="t-summary-item"><span class="lbl">累计做 T 盈亏</span><span class="val num ${signClass(m.t_stats.total_t_pnl)}">${fmtMoney(m.t_stats.total_t_pnl, true)} 元</span></div>
      </div>
    `;

    const rowsHtml = rounds.map(r => {
      const key = `${fund.id}_${r.sell_tx_id || r.round_no}`;
      const isOpen = state.expandedRounds.has(key);
      const legSummary = r.legs.length === 1
        ? `吃掉 ${esc(r.legs[0].buy_date)}${r.legs[0].is_partial ? " (部分)" : ""}`
        : `合并吃掉 ${r.legs.length} 笔最近买入 (${esc(r.legs[r.legs.length - 1].buy_date)} ~ ${esc(r.legs[0].buy_date)})`;
      const daysLabel = r.min_days === r.max_days ? `${r.min_days} 天` : `${r.min_days}~${r.max_days} 天 (均 ${r.weighted_days})`;

      let expandRowHtml = "";
      if (isOpen) {
        expandRowHtml = `
          <tr class="expand-row">
            <td colspan="9">
              <div class="legs-panel">
                <div class="legs-title">就近原则（LIFO）逐笔配对拆解 · 共吃掉 ${r.legs.length} 笔买入批次：</div>
                <table class="legs-table">
                  <thead>
                    <tr>
                      <th>被吃掉的买入日期</th>
                      <th class="r">买入净值</th>
                      <th class="r">配对份额(份)</th>
                      <th class="r">配对买入成本(元)</th>
                      <th class="r">对应卖出额(元)</th>
                      <th class="r">持有天数</th>
                      <th class="r">单笔盈亏(元)</th>
                      <th class="r">单笔收益率</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${r.legs.map(l => `
                      <tr>
                        <td class="num">${esc(l.buy_date)} ${l.is_partial ? `<span class="tag tag-warn" style="margin-left:4px;">部分拆仓 / 原 ${fmtMoney(l.lot_orig_shares)}份</span>` : ""}</td>
                        <td class="r num">${fmtNav(l.buy_nav)}</td>
                        <td class="r num">${fmtMoney(l.matched_shares)}</td>
                        <td class="r num">${fmtMoney(l.matched_cost)}</td>
                        <td class="r num">${fmtMoney(l.leg_sell_amount)}</td>
                        <td class="r num">${l.holding_days} 天</td>
                        <td class="r num ${signClass(l.leg_pnl)}" style="font-weight:700;">${fmtMoney(l.leg_pnl, true)}</td>
                        <td class="r num ${signClass(l.leg_roi_pct)}">${fmtPct(l.leg_roi_pct)}</td>
                      </tr>
                    `).join("")}
                  </tbody>
                </table>
              </div>
            </td>
          </tr>
        `;
      }

      return `
        <tr class="clickable" data-round-key="${esc(key)}">
          <td class="c"><span class="chevron ${isOpen ? "open" : ""}">▶</span></td>
          <td class="num" style="font-weight:700;">${esc(r.sell_date)}</td>
          <td class="r num">${fmtMoney(r.sell_shares)}</td>
          <td class="r num">${fmtNav(r.sell_nav)}</td>
          <td>${legSummary}</td>
          <td class="r num">${fmtMoney(r.matched_buy_cost)}</td>
          <td class="r num">${fmtMoney(r.sell_amount)}</td>
          <td class="r num">${daysLabel}</td>
          <td class="r">
            <span class="num ${signClass(r.pnl)}" style="font-weight:800;">${fmtMoney(r.pnl, true)}</span>
            <span class="num ${signClass(r.roi_pct)}" style="font-size:12px;margin-left:5px;">(${fmtPct(r.roi_pct)})</span>
          </td>
        </tr>
        ${expandRowHtml}
      `;
    }).join("");

    container.innerHTML = `
      ${summaryHtml}
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th class="c" style="width:36px;"></th>
              <th>卖出日期</th>
              <th class="r">卖出份额(份)</th>
              <th class="r">卖出净值</th>
              <th>就近原则配对来源</th>
              <th class="r">合并买入成本(元)</th>
              <th class="r">卖出到账(元)</th>
              <th class="r">持有天数</th>
              <th class="r">本轮 T 收益 / 收益率</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;

    container.querySelectorAll("tr[data-round-key]").forEach(tr => {
      tr.onclick = () => {
        const k = tr.dataset.roundKey;
        if (state.expandedRounds.has(k)) state.expandedRounds.delete(k);
        else state.expandedRounds.add(k);
        renderActiveTab();
      };
    });
    return;
  }

  if (state.activeTab === "transactions") {
    toolbar.innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <select class="input" id="txFilterSelect" style="width:auto;padding:4px 8px;font-size:12.5px;">
          <option value="ALL" ${state.txTypeFilter === "ALL" ? "selected" : ""}>全部类型</option>
          <option value="买入" ${state.txTypeFilter === "买入" ? "selected" : ""}>仅买入/定投/转入</option>
          <option value="卖出" ${state.txTypeFilter === "卖出" ? "selected" : ""}>仅卖出/转出</option>
        </select>
        <label style="font-size:12.5px;color:var(--ink-secondary);display:inline-flex;align-items:center;gap:4px;cursor:pointer;">
          <input type="checkbox" id="showCancelledChk" ${state.showCancelled ? "checked" : ""} /> 显示已撤销记录
        </label>
      </div>
    `;
    document.getElementById("txFilterSelect").onchange = e => {
      state.txTypeFilter = e.target.value;
      renderActiveTab();
    };
    document.getElementById("showCancelledChk").onchange = e => {
      state.showCancelled = e.target.checked;
      renderActiveTab();
    };

    const filtered = transactions.filter(tx => {
      if (!state.showCancelled && !tx.is_active) return false;
      if (state.txTypeFilter === "买入") return ["买入", "定投", "转入"].includes(tx.tx_type);
      if (state.txTypeFilter === "卖出") return ["卖出", "转出"].includes(tx.tx_type);
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="card empty-state">暂无符合条件的交易流水，可点击上方「一键同步 OPPO 投屏」「混合导入」或「+ 记一笔」。</div>`;
      return;
    }

    container.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>交易日期 / 时间</th>
              <th>类型</th>
              <th class="r">成交金额(元)</th>
              <th class="r">确认份额(份)</th>
              <th class="r">确认净值</th>
              <th class="r">手续费</th>
              <th class="r">累计份额</th>
              <th class="r">累计净投入</th>
              <th>状态 / 备注</th>
              <th class="r">操作</th>
            </tr>
          </thead>
          <tbody>
            ${filtered.map(tx => `
              <tr class="${tx.is_active ? "" : "row-cancelled"}">
                <td>
                  <div class="num" style="font-weight:600;">${esc(tx.tx_date)}</div>
                  ${tx.tx_time && tx.tx_time.length > 10 ? `<div class="num" style="font-size:11px;color:var(--ink-muted);">${esc(tx.tx_time.slice(11))}</div>` : ""}
                </td>
                <td class="no-strike">${txTypeBadge(tx.tx_type)}</td>
                <td class="r num" style="font-weight:700;">${fmtMoney(tx.amount)}</td>
                <td class="r num">${fmtMoney(tx.shares)}</td>
                <td class="r num">${fmtNav(tx.nav)}</td>
                <td class="r num" style="color:var(--ink-muted);">${tx.fee ? fmtMoney(tx.fee) : "-"}</td>
                <td class="r num">${tx.cum_shares !== null && tx.cum_shares !== undefined ? fmtMoney(tx.cum_shares) : "—"}</td>
                <td class="r num">${tx.cum_net_invested !== null && tx.cum_net_invested !== undefined ? fmtMoney(tx.cum_net_invested) : "—"}</td>
                <td class="no-strike" style="max-width:210px;">
                  ${!tx.is_active ? `<span class="tag tag-muted">${esc(tx.status)}（不计入）</span>` : `<span style="font-size:12px;color:var(--ink-secondary);">${esc(tx.note || tx.channel || tx.status)}</span>`}
                </td>
                <td class="r no-strike" style="white-space:nowrap;">
                  <button class="btn btn-sm btn-ghost" data-edit-tx="${tx.id}">编辑</button>
                  <button class="btn btn-sm btn-ghost" style="color:var(--up);" data-del-tx="${tx.id}">删除</button>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    `;

    container.querySelectorAll("[data-edit-tx]").forEach(btn => {
      btn.onclick = () => {
        const tx = transactions.find(t => t.id === Number(btn.dataset.editTx));
        if (tx) openTxModal(fund, tx);
      };
    });
    container.querySelectorAll("[data-del-tx]").forEach(btn => {
      btn.onclick = async () => {
        if (!confirm("确定删除这笔交易记录？删除后真实成本和做 T 配对会立即重算。")) return;
        await api(`/api/transactions/${btn.dataset.delTx}`, { method: "DELETE" });
        toast("已删除交易记录", "success");
        await refreshCurrentView();
      };
    });
    return;
  }

  if (state.activeTab === "open_lots") {
    toolbar.innerHTML = `<span style="font-size:12px;color:var(--ink-muted);">按就近原则扣除历次卖出后，当前仍留在手里的原始买入底仓批次</span>`;
    const lots = m.open_lots;
    if (!lots.length) {
      container.innerHTML = `<div class="card empty-state">当前无剩余持仓批次（已清仓或尚未买入）。</div>`;
      return;
    }
    const effNav = m.effective_nav;
    container.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>买入日期</th>
              <th>类型</th>
              <th class="r">买入净值</th>
              <th class="r">含费单价</th>
              <th class="r">剩余未卖份额(份)</th>
              <th class="r">剩余原始成本(元)</th>
              <th class="r">当前市值(元)</th>
              <th class="r">底仓浮盈亏(未含T)</th>
            </tr>
          </thead>
          <tbody>
            ${lots.map(l => {
              const mv = effNav ? l.rem_shares * effNav : null;
              const pnl = mv !== null ? mv - l.rem_cost : null;
              const roi = pnl !== null && l.rem_cost > 0 ? (pnl / l.rem_cost * 100) : null;
              return `
                <tr>
                  <td class="num" style="font-weight:600;">
                    ${esc(l.tx_date)}
                    ${l.is_partial ? `<span class="tag tag-warn" style="margin-left:5px;">部分已售 / 原 ${fmtMoney(l.orig_shares)}份</span>` : ""}
                  </td>
                  <td>${txTypeBadge(l.tx_type)}</td>
                  <td class="r num">${fmtNav(l.nav)}</td>
                  <td class="r num">${fmtNav(l.unit_cost)}</td>
                  <td class="r num" style="font-weight:700;">${fmtMoney(l.rem_shares)}</td>
                  <td class="r num">${fmtMoney(l.rem_cost)}</td>
                  <td class="r num">${fmtMoney(mv)}</td>
                  <td class="r num ${signClass(pnl)}" style="font-weight:700;">
                    ${fmtMoney(pnl, true)} ${roi !== null ? `<span style="font-size:11.5px;">(${fmtPct(roi)})</span>` : ""}
                  </td>
                </tr>
              `;
            }).join("")}
          </tbody>
        </table>
      </div>
    `;
  }
}

// ---------------- Modal Helpers ----------------
function openModal({ title, bodyHtml, footerHtml = "", wide = false, onClose = null }) {
  const overlay = document.getElementById("modalOverlay");
  const dialog = document.getElementById("modalDialog");
  dialog.className = `modal-dialog ${wide ? "wide" : ""}`;
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = bodyHtml;
  document.getElementById("modalFooter").innerHTML = footerHtml;
  overlay.classList.remove("hidden");
  overlay._onClose = onClose;
}

function closeModal() {
  const overlay = document.getElementById("modalOverlay");
  if (state.activeSyncTimer) {
    clearInterval(state.activeSyncTimer);
    state.activeSyncTimer = null;
  }
  if (state.pasteHandler) {
    window.removeEventListener("paste", state.pasteHandler);
    state.pasteHandler = null;
  }
  if (overlay._onClose) overlay._onClose();
  overlay.classList.add("hidden");
}

// ---------------- Modal: Add / Edit Fund (with Fuzzy Fund Search!) ----------------
function openFundModal(existingFund = null) {
  const isEdit = Boolean(existingFund);
  openModal({
    title: isEdit ? `编辑基金 · ${existingFund.name}` : "新增基金（支持按名称搜 6 位代码）",
    bodyHtml: `
      <div class="form-field full" style="margin-bottom:14px;">
        <label>搜索绑定基金（输入基金名称关键词或 6 位代码，例如「易方达黄金」「储能」）</label>
        <div style="display:flex;gap:8px;">
          <input class="input" id="fundSearchInput" placeholder="输入关键词按回车或点击搜索..." value="${isEdit ? esc(existingFund.name) : ""}" />
          <button class="btn btn-secondary" id="fundSearchBtn">搜索</button>
        </div>
        <div id="fundSearchResults"></div>
      </div>

      <div class="form-grid">
        <div class="form-field">
          <label>基金名称 *</label>
          <input class="input" id="fundNameInput" value="${isEdit ? esc(existingFund.name) : ""}" placeholder="例如：易方达黄金ETF联接C" />
        </div>
        <div class="form-field">
          <label>6 位基金代码（绑定后自动更新净值）</label>
          <input class="input num" id="fundCodeInput" value="${isEdit ? esc(existingFund.code || "") : ""}" placeholder="例如：002963" />
        </div>
        <div class="form-field full">
          <label>备注（可选）</label>
          <input class="input" id="fundNotesInput" value="${isEdit ? esc(existingFund.notes || "") : ""}" placeholder="例如：蚂蚁财富核心做T标的" />
        </div>
      </div>
    `,
    footerHtml: `
      ${isEdit ? `<button class="btn btn-danger" id="deleteFundBtn" style="margin-right:auto;">删除基金</button>` : ""}
      <button class="btn btn-secondary" id="cancelFundBtn">取消</button>
      <button class="btn btn-primary" id="saveFundBtn">${isEdit ? "保存修改" : "创建基金"}</button>
    `,
  });

  document.getElementById("cancelFundBtn").onclick = closeModal;

  const doSearch = async () => {
    const q = document.getElementById("fundSearchInput").value.trim();
    const resBox = document.getElementById("fundSearchResults");
    if (!q) return;
    resBox.innerHTML = `<div style="padding:10px;color:var(--ink-muted);font-size:12.5px;">搜索中...</div>`;
    try {
      const { items } = await api(`/api/search-fund?q=${encodeURIComponent(q)}`);
      if (!items.length) {
        resBox.innerHTML = `<div style="padding:10px;color:var(--ink-muted);font-size:12.5px;">未找到匹配基金，请换个关键词或直接输入 6 位代码</div>`;
        return;
      }
      resBox.innerHTML = `<div class="search-results">${items.map(it => `
        <div class="search-result-item" data-code="${esc(it.code)}" data-name="${esc(it.name)}">
          <div>
            <div style="font-weight:700;font-size:13px;">${esc(it.name)}</div>
            <div style="font-size:11.5px;color:var(--ink-muted);">${esc(it.fund_type || "")}</div>
          </div>
          <div style="text-align:right;" class="num">
            <div style="font-weight:700;color:var(--brand);">${esc(it.code)}</div>
            ${it.latest_nav ? `<div style="font-size:11px;color:var(--ink-muted);">净值 ${fmtNav(it.latest_nav)}</div>` : ""}
          </div>
        </div>
      `).join("")}</div>`;
      resBox.querySelectorAll(".search-result-item").forEach(el => {
        el.onclick = () => {
          document.getElementById("fundNameInput").value = el.dataset.name;
          document.getElementById("fundCodeInput").value = el.dataset.code;
          resBox.innerHTML = `<div style="padding:6px 2px;color:var(--down);font-size:12px;font-weight:600;">✓ 已选中 ${esc(el.dataset.name)} (${esc(el.dataset.code)})</div>`;
        };
      });
    } catch (e) {
      resBox.innerHTML = `<div style="padding:10px;color:var(--up);font-size:12.5px;">搜索失败：${esc(e.message)}</div>`;
    }
  };

  document.getElementById("fundSearchBtn").onclick = doSearch;
  document.getElementById("fundSearchInput").onkeydown = e => { if (e.key === "Enter") doSearch(); };

  document.getElementById("saveFundBtn").onclick = async () => {
    const name = document.getElementById("fundNameInput").value.trim();
    const code = document.getElementById("fundCodeInput").value.trim();
    const notes = document.getElementById("fundNotesInput").value.trim();
    if (!name) return toast("请输入基金名称", "error");
    try {
      if (isEdit) {
        await api(`/api/funds/${existingFund.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, code, notes }),
        });
        if (code && code !== existingFund.code) {
          try { await api(`/api/funds/${existingFund.id}/refresh-nav`, { method: "POST" }); } catch {}
        }
        toast("已更新基金信息", "success");
        closeModal();
        await refreshCurrentView();
      } else {
        const { fund } = await api("/api/funds", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, code, notes }),
        });
        toast(`已创建基金「${fund.name}」`, "success");
        closeModal();
        await loadOverview();
        await loadFundDetail(fund.id);
      }
    } catch (e) {
      toast(e.message, "error");
    }
  };

  if (isEdit) {
    document.getElementById("deleteFundBtn").onclick = async () => {
      if (!confirm(`确定删除「${existingFund.name}」及其全部交易流水？建议先导出备份！`)) return;
      await api(`/api/funds/${existingFund.id}`, { method: "DELETE" });
      toast("已删除基金", "success");
      closeModal();
      state.view = "overview";
      state.selectedFundId = null;
      await loadOverview();
    };
  }
}

// ---------------- Modal: Add / Edit Single Transaction ----------------
function openTxModal(fund, existingTx = null) {
  const isEdit = Boolean(existingTx);
  const today = new Date().toISOString().slice(0, 10);
  openModal({
    title: isEdit ? "编辑交易记录" : `记一笔交易 · ${fund.name}`,
    bodyHtml: `
      <div class="form-grid">
        <div class="form-field">
          <label>交易日期 *</label>
          <div style="display:flex;gap:6px;">
            <input type="date" class="input num" id="txDate" value="${isEdit ? esc(existingTx.tx_date) : today}" />
            ${fund.code ? `<button class="btn btn-sm btn-secondary" id="lookupNavBtn" title="按所选日期查询官方确认净值">查净值</button>` : ""}
          </div>
        </div>
        <div class="form-field">
          <label>交易类型 *</label>
          <select class="input" id="txType">
            ${["买入", "卖出", "定投", "现金分红", "红利再投资", "转入", "转出"].map(t =>
              `<option value="${t}" ${(isEdit ? existingTx.tx_type : "买入") === t ? "selected" : ""}>${t}</option>`
            ).join("")}
          </select>
        </div>
        <div class="form-field">
          <label>成交金额 (元) <span style="font-weight:400;color:var(--ink-muted);">买入填实际支付，卖出填实际到账</span></label>
          <input type="number" step="0.01" class="input num" id="txAmount" value="${isEdit ? existingTx.amount : ""}" placeholder="例如：10000.00" />
        </div>
        <div class="form-field">
          <label>确认份额 (份) <span style="font-weight:400;color:var(--ink-muted);">留空可按净值自动反推</span></label>
          <input type="number" step="0.01" class="input num" id="txShares" value="${isEdit ? existingTx.shares : ""}" placeholder="例如：10275.47" />
        </div>
        <div class="form-field">
          <label>确认净值</label>
          <input type="number" step="0.0001" class="input num" id="txNav" value="${isEdit ? existingTx.nav : ""}" placeholder="例如：0.9729" />
        </div>
        <div class="form-field">
          <label>手续费 (元)</label>
          <input type="number" step="0.01" class="input num" id="txFee" value="${isEdit ? existingTx.fee : "0"}" />
        </div>
        <div class="form-field">
          <label>状态</label>
          <select class="input" id="txStatus">
            ${["确认成功", "买入成功", "卖出成功", "交易已撤销"].map(s =>
              `<option value="${s}" ${(isEdit ? existingTx.status : "确认成功") === s ? "selected" : ""}>${s}</option>`
            ).join("")}
          </select>
        </div>
        <div class="form-field">
          <label>下单时间 / 订单号（可选，用于去重）</label>
          <input class="input num" id="txOrderId" value="${isEdit ? esc(existingTx.order_id || "") : ""}" placeholder="可选" />
        </div>
        <div class="form-field full">
          <label>备注</label>
          <input class="input" id="txNote" value="${isEdit ? esc(existingTx.note || "") : ""}" placeholder="例如：隔日做T" />
        </div>
      </div>
    `,
    footerHtml: `
      <button class="btn btn-secondary" id="cancelTxBtn">取消</button>
      <button class="btn btn-primary" id="saveTxBtn">${isEdit ? "保存修改" : "确认写入"}</button>
    `,
  });

  document.getElementById("cancelTxBtn").onclick = closeModal;
  const lookupBtn = document.getElementById("lookupNavBtn");
  if (lookupBtn) {
    lookupBtn.onclick = async () => {
      const dt = document.getElementById("txDate").value;
      if (!dt) return;
      lookupBtn.disabled = true;
      try {
        const { data } = await api(`/api/nav-by-date?code=${encodeURIComponent(fund.code)}&date=${encodeURIComponent(dt)}`);
        if (data && data.nav) {
          document.getElementById("txNav").value = data.nav.toFixed(4);
          toast(`已查到 ${dt} 净值：${data.nav.toFixed(4)}`, "success");
        } else {
          toast(`${dt} 非交易日或暂未公布净值`, "error");
        }
      } catch (e) {
        toast(e.message, "error");
      } finally {
        lookupBtn.disabled = false;
      }
    };
  }

  document.getElementById("saveTxBtn").onclick = async () => {
    const payload = {
      tx_date: document.getElementById("txDate").value,
      tx_type: document.getElementById("txType").value,
      amount: parseFloat(document.getElementById("txAmount").value) || 0,
      shares: parseFloat(document.getElementById("txShares").value) || 0,
      nav: parseFloat(document.getElementById("txNav").value) || 0,
      fee: parseFloat(document.getElementById("txFee").value) || 0,
      status: document.getElementById("txStatus").value,
      order_id: document.getElementById("txOrderId").value.trim(),
      note: document.getElementById("txNote").value.trim(),
    };
    if (!payload.tx_date) return toast("请选择交易日期", "error");
    try {
      if (isEdit) {
        await api(`/api/transactions/${existingTx.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        toast("已保存交易修改", "success");
      } else {
        await api(`/api/funds/${fund.id}/transactions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        toast("已记入流水并重算真实成本", "success");
      }
      closeModal();
      await refreshCurrentView();
    } catch (e) {
      toast(e.message, "error");
    }
  };
}

// ---------------- Modal: Hybrid Importer (Excel / CSV / Screenshot OCR / Text / PDF) ----------------
function openHybridImportModal(fund) {
  state.importPreviewRecords = [];
  openModal({
    title: `混合导入交易流水 · ${fund.name}`,
    wide: true,
    bodyHtml: `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:16px;">
        <div>
          <div class="dropzone" id="importDropzone">
            <div class="dropzone-title">拖入多张截图/文件 · 点击多选 · 或连续 ⌘+V 粘贴截图</div>
            <div class="dropzone-sub">支持一次拖入多张手机交易详情截图 (PNG/JPG/HEIC)、红绿版.xlsx、CSV、官方 PDF；自动按订单号增量去重</div>
            <input type="file" id="importFileInput" multiple accept=".xlsx,.xlsm,.csv,.pdf,.png,.jpg,.jpeg,.webp,.heic,.json" style="display:none;" />
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px;">
          <textarea class="input" id="importTextInput" rows="4" placeholder="也可以直接粘贴蚂蚁财富交易详情文字、Word 记录文本或表格行..."></textarea>
          <button class="btn btn-secondary" id="parseTextBtn">解析粘贴的文本</button>
        </div>
      </div>

      <div id="importPreviewArea">
        <div style="padding:18px;text-align:center;color:var(--ink-muted);border:1px solid var(--border);border-radius:10px;font-size:13px;">
          上传文件、粘贴截图或文本后，这里会先展示<strong>可编辑核对与自动去重预览表</strong>，确认无误再入库。
        </div>
      </div>
    `,
    footerHtml: `
      <label style="margin-right:auto;font-size:12.5px;display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="skipDupChk" checked /> 自动跳过已存在的重复记录
      </label>
      <button class="btn btn-secondary" id="cancelImportBtn">取消</button>
      <button class="btn btn-primary" id="commitImportBtn" disabled>确认导入 (0 条)</button>
    `,
  });

  document.getElementById("cancelImportBtn").onclick = closeModal;
  const dz = document.getElementById("importDropzone");
  const fi = document.getElementById("importFileInput");

  dz.onclick = () => fi.click();
  dz.ondragover = e => { e.preventDefault(); dz.classList.add("dragover"); };
  dz.ondragleave = () => dz.classList.remove("dragover");
  dz.ondrop = e => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files.length) uploadPreviewFiles(fund, e.dataTransfer.files);
  };
  fi.onchange = () => {
    if (fi.files && fi.files.length) {
      uploadPreviewFiles(fund, fi.files);
      fi.value = "";
    }
  };

  document.getElementById("parseTextBtn").onclick = async () => {
    const txt = document.getElementById("importTextInput").value.trim();
    if (!txt) return toast("请先粘贴交易文本", "error");
    try {
      const res = await api(`/api/funds/${fund.id}/import/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: txt }),
      });
      renderImportPreviewTable(fund, res.records || [], "", true);
    } catch (e) {
      toast(e.message, "error");
    }
  };

  // Global Cmd+V screenshot paste inside modal (accumulates multiple pastes incrementally!)
  state.pasteHandler = async (e) => {
    const items = e.clipboardData?.items || [];
    const imgFiles = [];
    for (const it of items) {
      if (it.type && it.type.startsWith("image/")) {
        const file = it.getAsFile();
        if (file) imgFiles.push(file);
      }
    }
    if (imgFiles.length) {
      e.preventDefault();
      toast(`检测到 ${imgFiles.length} 张剪贴板截图，正在调用 macOS 本地识别...`, "info");
      await uploadPreviewFiles(fund, imgFiles);
    }
  };
  window.addEventListener("paste", state.pasteHandler);

  document.getElementById("commitImportBtn").onclick = () => commitPreviewRecords(fund);
}

async function uploadPreviewFiles(fund, fileList) {
  const files = Array.from(fileList);
  const area = document.getElementById("importPreviewArea");
  let lastRaw = "";
  let added = [];
  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    area.innerHTML = `<div style="padding:20px;text-align:center;color:var(--brand);font-weight:600;">正在识别第 ${i + 1} / ${files.length} 个文件「${esc(file.name || "截图")}」（macOS 离线识别）...</div>`;
    try {
      const fd = new FormData();
      fd.append("file", file, file.name || `screenshot_${i + 1}.png`);
      const res = await api(`/api/funds/${fund.id}/import/preview`, { method: "POST", body: fd });
      if (res.raw_text) lastRaw = res.raw_text;
      if (res.records && res.records.length) added.push(...res.records);
    } catch (e) {
      toast(`${file.name || "文件"} 解析失败：${e.message}`, "error");
    }
  }
  renderImportPreviewTable(fund, added, lastRaw, true);
}

function renderImportPreviewTable(fund, records, rawText = "", append = false) {
  if (append && state.importPreviewRecords.length) {
    const existingKeys = new Set(state.importPreviewRecords.map(r => r.order_id || `${r.tx_date}|${r.tx_type}|${r.amount}|${r.shares}`));
    const fresh = records
      .filter(r => {
        const k = r.order_id || `${r.tx_date}|${r.tx_type}|${r.amount}|${r.shares}`;
        if (existingKeys.has(k)) return false;
        existingKeys.add(k);
        return true;
      })
      .map(r => ({ ...r, _selected: !r.is_duplicate }));
    state.importPreviewRecords = [...state.importPreviewRecords, ...fresh];
  } else {
    state.importPreviewRecords = records.map(r => ({
      ...r,
      _selected: !r.is_duplicate,
    }));
  }

  const area = document.getElementById("importPreviewArea");
  const commitBtn = document.getElementById("commitImportBtn");

  if (!state.importPreviewRecords.length) {
    area.innerHTML = `
      <div style="padding:16px;border:1px solid var(--warn-border);background:var(--warn-bg);border-radius:10px;font-size:13px;">
        <strong>未自动识别到标准交易字段。</strong>
        ${rawText ? `<details style="margin-top:8px;"><summary style="cursor:pointer;">查看原始识别文字</summary><pre style="font-size:11.5px;white-space:pre-wrap;margin-top:6px;">${esc(rawText)}</pre></details>` : ""}
      </div>
    `;
    commitBtn.disabled = true;
    commitBtn.textContent = "确认导入 (0 条)";
    return;
  }

  const updateCount = () => {
    const sel = state.importPreviewRecords.filter(r => r._selected).length;
    commitBtn.disabled = sel === 0;
    commitBtn.textContent = `确认导入 (${sel} 条)`;
  };

  const dupCount = state.importPreviewRecords.filter(r => r.is_duplicate).length;
  const newCount = state.importPreviewRecords.length - dupCount;

  area.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;font-size:12.5px;gap:10px;flex-wrap:wrap;">
      <div>共解析 <strong>${state.importPreviewRecords.length}</strong> 条：新增 <strong class="pos">${newCount}</strong> 条，已存在/重复 <strong style="color:var(--ink-muted);">${dupCount}</strong> 条（已自动取消勾选重复项，可继续拖入/粘贴更多截图累加）</div>
      <button class="btn btn-sm btn-ghost" id="clearPreviewListBtn">清空列表</button>
    </div>
    <div class="table-wrap" style="max-height:360px;overflow:auto;">
      <table>
        <thead>
          <tr>
            <th class="c">选</th>
            <th>日期</th>
            <th>类型</th>
            <th>成交金额</th>
            <th>确认份额</th>
            <th>确认净值</th>
            <th>手续费</th>
            <th>状态 / 核验提示</th>
          </tr>
        </thead>
        <tbody>
          ${state.importPreviewRecords.map((r, i) => `
            <tr style="${r.is_duplicate ? "opacity:0.55;" : ""}">
              <td class="c"><input type="checkbox" class="prev-chk" data-i="${i}" ${r._selected ? "checked" : ""} /></td>
              <td><input class="preview-input" data-i="${i}" data-k="tx_date" value="${esc(r.tx_date)}" style="width:96px;" /></td>
              <td>
                <select class="preview-input" data-i="${i}" data-k="tx_type" style="width:76px;">
                  ${["买入", "卖出", "定投", "现金分红", "红利再投资", "转入", "转出"].map(t => `<option ${r.tx_type === t ? "selected" : ""}>${t}</option>`).join("")}
                </select>
              </td>
              <td><input class="preview-input" data-i="${i}" data-k="amount" value="${r.amount}" /></td>
              <td><input class="preview-input" data-i="${i}" data-k="shares" value="${r.shares}" /></td>
              <td><input class="preview-input" data-i="${i}" data-k="nav" value="${r.nav}" /></td>
              <td><input class="preview-input" data-i="${i}" data-k="fee" value="${r.fee}" style="width:62px;" /></td>
              <td style="font-size:11.5px;">
                ${r.is_duplicate ? `<span class="tag tag-muted">已存在</span>` : ""}
                ${!r.is_active ? `<span class="tag tag-muted">${esc(r.status)}</span>` : ""}
                ${(r.warnings || []).map(w => `<span class="tag tag-warn" style="margin-right:4px;">${esc(w)}</span>`).join("")}
                ${!r.nav && fund.code ? `<button class="btn btn-sm btn-ghost" data-fill-nav="${i}">查当日净值</button>` : ""}
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;

  area.querySelectorAll(".prev-chk").forEach(chk => {
    chk.onchange = () => {
      state.importPreviewRecords[Number(chk.dataset.i)]._selected = chk.checked;
      const clearPrevBtn = document.getElementById("clearPreviewListBtn");
  if (clearPrevBtn) {
    clearPrevBtn.onclick = () => {
      state.importPreviewRecords = [];
      renderImportPreviewTable(fund, [], "", false);
    };
  }

  updateCount();
    };
  });
  area.querySelectorAll(".preview-input").forEach(inp => {
    inp.onchange = () => {
      const i = Number(inp.dataset.i);
      const k = inp.dataset.k;
      state.importPreviewRecords[i][k] = ["amount", "shares", "nav", "fee"].includes(k) ? (parseFloat(inp.value) || 0) : inp.value;
    };
  });
  area.querySelectorAll("[data-fill-nav]").forEach(btn => {
    btn.onclick = async () => {
      const i = Number(btn.dataset.fillNav);
      const rec = state.importPreviewRecords[i];
      const { data } = await api(`/api/nav-by-date?code=${encodeURIComponent(fund.code)}&date=${encodeURIComponent(rec.tx_date)}`);
      if (data && data.nav) {
        rec.nav = data.nav;
        if (rec.amount && !rec.shares) {
          rec.shares = Number(((rec.amount - (rec.fee || 0)) / data.nav).toFixed(2));
        }
        renderImportPreviewTable(fund, state.importPreviewRecords);
        toast(`已补全 ${rec.tx_date} 净值 ${data.nav.toFixed(4)}`, "success");
      } else {
        toast("未查到当日净值", "error");
      }
    };
  });

  const clearPrevBtn = document.getElementById("clearPreviewListBtn");
  if (clearPrevBtn) {
    clearPrevBtn.onclick = () => {
      state.importPreviewRecords = [];
      renderImportPreviewTable(fund, [], "", false);
    };
  }

  updateCount();
}

async function commitPreviewRecords(fund) {
  const selected = state.importPreviewRecords.filter(r => r._selected);
  if (!selected.length) return;
  const skipDup = document.getElementById("skipDupChk")?.checked ?? true;
  try {
    const res = await api(`/api/funds/${fund.id}/import/commit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ records: selected, skip_duplicates: skipDup }),
    });
    toast(`导入完成：新增 ${res.inserted} 条，跳过重复 ${res.skipped} 条`, "success");
    closeModal();
    await refreshCurrentView();
  } catch (e) {
    toast(e.message, "error");
  }
}

// ---------------- Modal: One-Click OPPO Screen Mirroring Sync ----------------
function openOppoSyncModal(fund) {
  state.importPreviewRecords = [];
  openModal({
    title: `一键同步 OPPO 投屏 · ${fund.name}`,
    wide: true,
    bodyHtml: `
      <div style="background:var(--brand-soft);border:1px solid #bfdbfe;border-radius:10px;padding:12px 14px;margin-bottom:14px;font-size:13px;">
        <strong>使用步骤：</strong>
        1. 确保 Mac 上「手机投屏」窗口已打开，且手机停在<strong>「${esc(fund.name)}」的「交易记录」列表页</strong>；<br/>
        2. 点击下方开始同步，同步期间<strong>请不要移动鼠标</strong>（系统会自动逐条点开详情页识别并返回翻页）；<br/>
        3. <strong>增量同步</strong>遇到已入库的订单号会自动停止，日常新做完 T 只需要几秒钟！
      </div>

      <div style="display:flex;gap:10px;margin-bottom:14px;flex-wrap:wrap;">
        <button class="btn btn-primary" id="startIncrementalSyncBtn">⚡ 增量同步（仅抓最新交易 · 推荐）</button>
        <button class="btn btn-secondary" id="startFullSyncBtn">全量重新抓取</button>
      </div>

      <div id="syncStatusBox"></div>
      <div id="importPreviewArea" style="margin-top:12px;"></div>
    `,
    footerHtml: `
      <label style="margin-right:auto;font-size:12.5px;display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="skipDupChk" checked /> 自动跳过已存在订单
      </label>
      <button class="btn btn-secondary" id="cancelImportBtn">关闭</button>
      <button class="btn btn-primary" id="commitImportBtn" disabled>确认导入 (0 条)</button>
    `,
  });

  document.getElementById("cancelImportBtn").onclick = closeModal;
  document.getElementById("commitImportBtn").onclick = () => commitPreviewRecords(fund);

  const launch = async (mode) => {
    const incBtn = document.getElementById("startIncrementalSyncBtn");
    const fullBtn = document.getElementById("startFullSyncBtn");
    const statusBox = document.getElementById("syncStatusBox");
    incBtn.disabled = true;
    fullBtn.disabled = true;
    statusBox.innerHTML = `<div style="font-weight:700;color:var(--brand);margin-bottom:6px;">正在同步 OPPO 投屏，请暂时不要动鼠标...</div><div class="sync-log" id="syncLogEl">启动中...</div>`;

    try {
      const job = await api(`/api/funds/${fund.id}/oppo-sync`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });

      state.activeSyncTimer = setInterval(async () => {
        try {
          const cur = await api(`/api/oppo-sync/${job.job_id}`);
          const logEl = document.getElementById("syncLogEl");
          if (logEl) {
            logEl.textContent = (cur.logs || []).join("\n") || "正在读取投屏窗口...";
            logEl.scrollTop = logEl.scrollHeight;
          }
          if (cur.status === "done") {
            clearInterval(state.activeSyncTimer);
            state.activeSyncTimer = null;
            incBtn.disabled = false;
            fullBtn.disabled = false;
            toast(`投屏抓取完成，共获取 ${cur.records.length} 条记录，请核对后点击确认导入`, "success");
            renderImportPreviewTable(fund, cur.records || []);
          } else if (cur.status === "failed") {
            clearInterval(state.activeSyncTimer);
            state.activeSyncTimer = null;
            incBtn.disabled = false;
            fullBtn.disabled = false;
            toast(`同步失败：${cur.error || "请检查投屏窗口和辅助功能权限"}`, "error");
          }
        } catch {}
      }, 900);
    } catch (e) {
      incBtn.disabled = false;
      fullBtn.disabled = false;
      toast(e.message, "error");
    }
  };

  document.getElementById("startIncrementalSyncBtn").onclick = () => launch("incremental");
  document.getElementById("startFullSyncBtn").onclick = () => launch("full");
}

// ---------------- Modal: Backup & Restore ----------------
function openBackupModal() {
  openModal({
    title: "本地数据备份与恢复",
    bodyHtml: `
      <div style="font-size:13px;color:var(--ink-secondary);margin-bottom:14px;">
        所有账本数据 100% 存储在你本机 <code>fund-tracker/data/ledger.db</code> 中，从不上传云端。
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:18px;">
        <button class="btn btn-primary" id="downloadJsonBackupBtn">⬇ 导出全量 JSON 备份</button>
      </div>
      <div class="dropzone" id="restoreDropzone">
        <div class="dropzone-title">从 JSON 备份文件恢复（自动按订单号去重合并）</div>
        <div class="dropzone-sub">点击选择之前导出的 fund_ledger_backup.json</div>
        <input type="file" id="restoreJsonInput" accept=".json" style="display:none;" />
      </div>
    `,
    footerHtml: `<button class="btn btn-secondary" id="closeBackupBtn">关闭</button>`,
  });

  document.getElementById("closeBackupBtn").onclick = closeModal;
  document.getElementById("downloadJsonBackupBtn").onclick = () => {
    window.location.href = "/api/export/json";
  };
  const rdz = document.getElementById("restoreDropzone");
  const rfi = document.getElementById("restoreJsonInput");
  rdz.onclick = () => rfi.click();
  rfi.onchange = async () => {
    const file = rfi.files?.[0];
    if (!file) return;
    try {
      const json = JSON.parse(await file.text());
      const res = await api("/api/import/backup-json", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(json),
      });
      toast(`恢复成功：新增基金 ${res.restored_funds} 只，补入流水 ${res.restored_txs} 条`, "success");
      closeModal();
      await refreshCurrentView();
    } catch (e) {
      toast(`恢复失败：${e.message}`, "error");
    }
  };
}

// ---------------- Init & Global Listeners ----------------
function init() {
  // Restore global scope button UI
  document.querySelectorAll("#globalScopeToggle .seg-btn").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.scope === state.scope);
    btn.onclick = async () => {
      state.scope = btn.dataset.scope;
      localStorage.setItem("fund_scope", state.scope);
      document.querySelectorAll("#globalScopeToggle .seg-btn").forEach(b => b.classList.toggle("active", b.dataset.scope === state.scope));
      await refreshCurrentView();
    };
  });

  document.getElementById("brandHomeBtn").onclick = () => {
    state.view = "overview";
    renderSidebar();
    renderOverview();
  };
  document.getElementById("navOverviewBtn").onclick = () => {
    state.view = "overview";
    renderSidebar();
    renderOverview();
  };
  document.getElementById("addFundBtn").onclick = () => openFundModal(null);
  document.getElementById("backupBtn").onclick = openBackupModal;
  document.getElementById("modalCloseBtn").onclick = closeModal;
  document.getElementById("modalOverlay").onclick = e => {
    if (e.target.id === "modalOverlay") closeModal();
  };

  document.getElementById("refreshAllNavBtn").onclick = async () => {
    const btn = document.getElementById("refreshAllNavBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/refresh-all-nav", { method: "POST" });
      toast(`已更新 ${res.updated.length} 只基金最新净值`, "success");
      await refreshCurrentView();
    } catch (e) {
      toast(e.message, "error");
    } finally {
      btn.disabled = false;
    }
  };

  loadOverview().catch(e => {
    document.getElementById("mainContent").innerHTML = `<div class="card empty-state" style="color:var(--up);">连接本地后端失败：${esc(e.message)}</div>`;
  });
}

document.addEventListener("DOMContentLoaded", init);
