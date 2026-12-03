(() => {
  "use strict";

  const STORAGE = {
    access: "claimflow.access",
    refresh: "claimflow.refresh",
    user: "claimflow.user",
  };

  const STATUS = {
    processing: "处理中",
    pending_approval: "待审批",
    approved: "已通过",
    need_info: "需补充",
    rejected: "已驳回",
  };

  const DECISION = {
    auto_approve: "自动通过",
    manual_review: "转人工",
    ask_user: "要求补充",
    reject_duplicate: "驳回重复",
  };

  const APPROVAL_LABELS = { approve: "通过", reject: "驳回", request_info: "要求补充" };

  const ACTIONS = {
    "claim.create": "提交报销单",
    "claim.decide": "Agent 决策",
    "claim.supplement": "补充材料",
    "claim.supplement_failed": "补充后处理失败",
    "claim.approve": "人工审批通过",
    "claim.reject": "人工审批驳回",
    "claim.request_info": "要求补充材料",
    "oa.create_draft": "创建 OA 草稿",
    "notify.user": "发送站内通知",
  };

  const ROLE = { employee: "员工", manager: "经理", finance: "财务" };

  const TRACE_STAGES = {
    extract: "发票抽取",
    verify: "税务验真",
    dedupe: "重复检查",
    policy: "制度检索",
    budget: "预算校验",
    guardrail: "规则护栏",
    decision: "最终决策",
    action: "执行动作",
    tool: "工具调用",
  };

  const TRACE_TOOLS = {
    extract_invoice: "extract_invoice",
    verify_invoice: "verify_invoice",
    check_duplicate: "check_duplicate",
    search_policy: "search_policy",
    query_budget: "query_budget",
    "rules.evaluate": "rules.evaluate",
    "rules.guardrail": "rules.guardrail",
    create_claim_draft: "create_claim_draft",
    notify_user: "notify_user",
  };

  const TRACE_STATUS = { ok: "成功", error: "失败", blocked: "已拦截", skipped: "跳过" };

  const state = {
    access: localStorage.getItem(STORAGE.access) || "",
    refresh: localStorage.getItem(STORAGE.refresh) || "",
    user: safeJson(localStorage.getItem(STORAGE.user)),
    claims: [],
    filter: "all",
    query: "",
    selectedUser: "u_mgr",
    detail: null,
    busy: false,
  };

  const $ = (id) => document.getElementById(id);
  const $drawer = $("drawer");

  function safeJson(value) {
    try { return value ? JSON.parse(value) : null; } catch { return null; }
  }

  function esc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function money(value) {
    if (value === null || value === undefined || value === "") return "—";
    return "¥" + Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function time(value, full = false) {
    if (!value) return "—";
    const date = new Date(String(value).replace(" ", "T"));
    if (Number.isNaN(date.getTime())) return esc(value);
    return date.toLocaleString("zh-CN", full
      ? { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }
      : { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  function statusBadge(status) {
    return `<span class="badge ${esc(status)}">${esc(STATUS[status] || status)}</span>`;
  }

  function decisionLabel(value) {
    return value ? (DECISION[value] || value) : "—";
  }

  function toast(message, isError = false) {
    const el = $("toast");
    el.textContent = message;
    el.className = "toast show" + (isError ? " error" : "");
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { el.className = "toast"; }, 2800);
  }

  async function errorMessage(response) {
    try {
      const data = await response.json();
      if (Array.isArray(data.detail)) return data.detail.map((item) => item.msg).join("；");
      return data.detail || `请求失败（${response.status}）`;
    } catch {
      return `请求失败（${response.status}）`;
    }
  }

  function saveSession(data) {
    state.access = data.access_token;
    state.refresh = data.refresh_token;
    state.user = data.user;
    localStorage.setItem(STORAGE.access, state.access);
    localStorage.setItem(STORAGE.refresh, state.refresh);
    localStorage.setItem(STORAGE.user, JSON.stringify(state.user));
  }

  function clearSession() {
    state.access = "";
    state.refresh = "";
    state.user = null;
    localStorage.removeItem(STORAGE.access);
    localStorage.removeItem(STORAGE.refresh);
    localStorage.removeItem(STORAGE.user);
  }

  async function refreshTokens() {
    if (!state.refresh) return false;
    try {
      const response = await fetch("/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: state.refresh }),
      });
      if (!response.ok) return false;
      saveSession(await response.json());
      return true;
    } catch {
      return false;
    }
  }

  async function apiFetch(path, options = {}, retry = true) {
    const headers = { ...(options.headers || {}) };
    if (state.access) headers.Authorization = `Bearer ${state.access}`;
    if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetch(path, { ...options, headers });
    } catch {
      throw new Error("网络连接失败，请确认 API 已启动");
    }
    if (response.status === 401 && retry && state.refresh) {
      if (await refreshTokens()) return apiFetch(path, options, false);
      forceLogout();
      throw new Error("登录已过期，请重新登录");
    }
    return response;
  }

  function forceLogout() {
    clearSession();
    showLogin();
  }

  function showLogin() {
    $("app-view").hidden = true;
    $("login-view").hidden = false;
    $("login-error").textContent = "";
    closeDrawer();
  }

  function showApp() {
    $("login-view").hidden = true;
    $("app-view").hidden = false;
    const name = state.user?.name || state.user?.id || "用户";
    $("user-name").textContent = name;
    $("user-role").textContent = `${ROLE[state.user?.role] || state.user?.role || ""} · ${state.user?.department || ""}`;
    $("user-avatar").textContent = name.slice(0, 1);
    $("scope-hint").textContent = state.user?.role === "employee"
      ? "员工视角：只展示你提交的报销单，可查看决策依据与审计记录。"
      : "经理 / 财务视角：可查看全部单据，对待审批单据执行人工审批。";
    loadClaims();
  }

  async function login(event) {
    event.preventDefault();
    const button = $("login-btn");
    const error = $("login-error");
    error.textContent = "";
    button.disabled = true;
    button.textContent = "登录中…";
    try {
      const response = await fetch("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: state.selectedUser, password: $("password").value }),
      });
      if (!response.ok) {
        error.textContent = await errorMessage(response);
        return;
      }
      saveSession(await response.json());
      showApp();
    } catch {
      error.textContent = "无法连接 API，请确认服务已启动";
    } finally {
      button.disabled = false;
      button.textContent = "登录";
    }
  }

  async function loadClaims() {
    const body = $("claims-body");
    body.innerHTML = `<tr><td colspan="8" class="loading">加载中…</td></tr>`;
    try {
      const response = await apiFetch("/claims?limit=200");
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = await response.json();
      state.claims = data.items || [];
      render();
    } catch (exc) {
      body.innerHTML = `<tr><td colspan="8" class="loading">${esc(exc.message)}</td></tr>`;
      $("empty-state").hidden = true;
    }
  }

  function filteredClaims() {
    const query = state.query.trim().toLowerCase();
    return state.claims.filter((claim) => {
      if (state.filter !== "all" && claim.status !== state.filter) return false;
      if (!query) return true;
      return [claim.id, claim.invoice_no, claim.user_id, claim.user_name, claim.project, claim.reason]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(query));
    });
  }

  function render() {
    renderStats();
    renderFilters();
    renderTable();
  }

  function renderStats() {
    const count = (statuses) => state.claims.filter((claim) => statuses.includes(claim.status)).length;
    const stats = [
      { label: "全部单据", value: state.claims.length },
      { label: "待审批", value: count(["pending_approval"]), highlight: count(["pending_approval"]) > 0 },
      { label: "已通过", value: count(["approved"]) },
      { label: "需补充 / 驳回", value: count(["need_info", "rejected"]) },
    ];
    $("stats").innerHTML = stats.map((item) => `
      <div class="stat${item.highlight ? " highlight" : ""}">
        <span>${item.label}</span>
        <strong>${item.value}</strong>
      </div>`).join("");
  }

  function renderFilters() {
    const filters = [
      ["all", "全部"],
      ["pending_approval", "待审批"],
      ["approved", "已通过"],
      ["need_info", "需补充"],
      ["rejected", "已驳回"],
    ];
    $("filters").innerHTML = filters.map(([value, label]) => `
      <button type="button" class="chip${state.filter === value ? " active" : ""}" data-filter="${value}">${label}</button>
    `).join("");
  }

  function renderTable() {
    const rows = filteredClaims();
    const body = $("claims-body");
    const empty = $("empty-state");
    $("empty-state").querySelector("strong").textContent = state.claims.length
      ? "没有匹配的报销单" : "还没有报销单";
    $("empty-state").querySelector("p").innerHTML = state.claims.length
      ? "换个关键词或状态筛选试试。"
      : '先在项目目录运行 <code>python main.py demo</code> 生成演示数据，或通过 <code>POST /claims</code> 提交一张。';
    empty.hidden = rows.length > 0;
    if (!rows.length) {
      body.innerHTML = "";
      return;
    }
    body.innerHTML = rows.map((claim) => `
      <tr>
        <td>
          <span class="claim-id">${esc(claim.id)}<small>${esc(claim.reason || "—")}</small></span>
        </td>
        <td class="mono">${esc(claim.invoice_no || "—")}</td>
        <td class="num amount">${money(claim.invoice_amount)}</td>
        <td>${esc(claim.user_name || claim.user_id)}</td>
        <td>${esc(claim.project || "—")}</td>
        <td>${statusBadge(claim.status)}</td>
        <td class="hide-sm">${time(claim.updated_at || claim.created_at)}</td>
        <td><button class="row-link" type="button" data-open="${esc(claim.id)}">查看</button></td>
      </tr>
    `).join("");
  }

  function openDrawer() {
    $("drawer-mask").hidden = false;
    $drawer.classList.add("open");
    $drawer.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
  }

  function closeDrawer() {
    $("drawer-mask").hidden = true;
    $drawer.classList.remove("open");
    $drawer.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    state.detail = null;
  }

  async function openClaim(claimId) {
    state.detail = null;
    $("detail-id").textContent = claimId;
    $("drawer-body").innerHTML = `<div class="loading">加载详情中…</div>`;
    openDrawer();
    try {
      const response = await apiFetch(`/claims/${encodeURIComponent(claimId)}`);
      if (!response.ok) throw new Error(await errorMessage(response));
      state.detail = await response.json();
      renderDetail();
    } catch (exc) {
      $("drawer-body").innerHTML = `<div class="loading">${esc(exc.message)}</div>`;
    }
  }

  function riskChips(risks) {
    if (!risks || !risks.length) return `<span class="muted">无风险标记</span>`;
    return `<div class="risk-list">${risks.map((risk) => `<span class="risk">${esc(risk)}</span>`).join("")}</div>`;
  }

  function auditDetail(detail) {
    if (detail === null || detail === undefined) return "";
    if (typeof detail === "string") return detail;
    try {
      return Object.entries(detail)
        .filter(([, value]) => value !== null && value !== undefined && value !== "")
        .map(([key, value]) => `${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`)
        .join(" · ");
    } catch {
      return String(detail);
    }
  }

  function renderTrace(steps) {
    if (!steps || !steps.length) {
      return `<p class="muted" style="font-size:13px">暂无执行轨迹（该报销单由旧版本处理）。</p>`;
    }
    const rounds = new Map();
    steps.forEach((step) => {
      const round = Number(step.round_no || 1);
      if (!rounds.has(round)) rounds.set(round, []);
      rounds.get(round).push(step);
    });
    return [...rounds.entries()]
      .sort((left, right) => left[0] - right[0])
      .map(([round, items]) => `
        <div class="trace-round">第 ${round} 轮处理</div>
        <ol class="trace">${items.map((step) => {
          const status = step.status || "ok";
          const input = step.input_summary || "";
          const output = step.output_summary || "";
          return `<li class="trace-item ${esc(status)}">
            <div class="trace-top">
              <strong class="trace-stage">${esc(TRACE_STAGES[step.stage] || step.stage || "步骤")}</strong>
              <span class="trace-tool mono">${esc(TRACE_TOOLS[step.tool] || step.tool || "")}</span>
              <span class="trace-badge ${esc(status)}">${esc(TRACE_STATUS[status] || status)}</span>
              <span class="trace-ms">${Number(step.latency_ms || 0)} ms</span>
            </div>
            ${input ? `<p class="trace-line"><span>输入</span>${esc(input)}</p>` : ""}
            ${output ? `<p class="trace-line"><span>输出</span>${esc(output)}</p>` : ""}
          </li>`;
        }).join("")}</ol>
      `).join("");
  }

  function canApprove(claim) {
    return ["manager", "finance"].includes(state.user?.role)
      && claim.status === "pending_approval"
      && claim.user_id !== state.user?.id;
  }

  function canSupplement(claim) {
    return claim.status === "need_info" && claim.user_id === state.user?.id;
  }

  function renderDetail() {
    const { claim, approvals = [], audit_logs: logs = [], agent_steps: steps = [], oa_draft: draft } = state.detail;
    $("detail-id").textContent = claim.id;
    const approvalsHtml = approvals.length
      ? `<ul class="timeline">${approvals.map((item) => `
          <li>
            <strong>${APPROVAL_LABELS[item.decision] || esc(item.decision)} · ${esc(item.approver_id)}</strong>
            <span>${time(item.created_at, true)}</span>
            <p>${esc(item.comment || "无审批意见")}</p>
          </li>`).join("")}</ul>`
      : `<p class="muted" style="font-size:13px">暂无人工审批记录。</p>`;

    const logsHtml = logs.length
      ? `<ul class="timeline">${logs.map((item) => `
          <li>
            <strong>${esc(ACTIONS[item.action] || item.action)}</strong>
            <span>${time(item.created_at, true)} · ${esc(item.actor_id || "system")}</span>
            ${auditDetail(item.detail) ? `<p>${esc(auditDetail(item.detail))}</p>` : ""}
          </li>`).join("")}</ul>`
      : `<p class="muted" style="font-size:13px">暂无审计记录。</p>`;

    const ownerNote = claim.status === "pending_approval" && claim.user_id === state.user?.id
      ? `<p class="approval-note">不能审批自己的报销单。</p>` : "";

    const approvalHtml = canApprove(claim)
      ? `<div class="approval-box">
           <label for="approval-comment">审批意见</label>
           <textarea id="approval-comment" placeholder="通过 / 驳回可选；要求补充时必填，例如：请补充酒店住宿发票的税号"></textarea>
           <div class="approval-actions">
             <button class="btn request-info" type="button" data-request-info>要求补充</button>
             <button class="btn danger" type="button" data-approve="reject">驳回</button>
             <button class="btn primary" type="button" data-approve="approve">通过</button>
           </div>
         </div>`
      : (claim.status === "pending_approval" ? ownerNote : "");

    const supplementHtml = canSupplement(claim)
      ? `<div class="approval-box">
           <label>补充材料并重新处理</label>
           <p class="approval-note">补充后复用原单重新跑 Agent，上一轮轨迹会保留。</p>
           <div class="supplement-grid">
             <label>金额<input id="supplement-amount" type="number" step="0.01" placeholder="${esc(claim.invoice_amount ?? "")}"></label>
             <label>发票号码<input id="supplement-invoice-no" placeholder="${esc(claim.invoice_no || "")}"></label>
             <label>销售方<input id="supplement-seller" placeholder="${esc(claim.seller || "")}"></label>
             <label>税号<input id="supplement-tax-no" placeholder="${esc(claim.tax_no || "")}"></label>
             <label>开票日期<input id="supplement-invoice-date" placeholder="${esc(claim.invoice_date || "")}"></label>
           </div>
           <label for="supplement-reason" style="display:block;margin-top:10px">报销事由</label>
           <textarea id="supplement-reason">${esc(claim.reason || "")}</textarea>
           <div class="approval-actions">
             <button class="btn primary" type="button" data-supplement>提交补充</button>
           </div>
         </div>`
      : "";

    $("drawer-body").innerHTML = `
      <div class="detail-top">
        <div class="detail-amount">${money(claim.invoice_amount)}<small>${esc(claim.invoice_no || "")}</small></div>
        ${statusBadge(claim.status)}
      </div>

      <dl class="kv">
        <dt>申请人</dt><dd>${esc(claim.user_name || claim.user_id)} · ${esc(claim.user_department || "—")}</dd>
        <dt>项目</dt><dd>${esc(claim.project || "—")}</dd>
        <dt>报销事由</dt><dd>${esc(claim.reason || "—")}</dd>
        <dt>发票日期</dt><dd>${esc(claim.invoice_date || "—")}</dd>
        <dt>销售方</dt><dd>${esc(claim.seller || "—")}</dd>
        <dt>税号</dt><dd class="mono">${esc(claim.tax_no || "—")}</dd>
        <dt>场景</dt><dd>${esc(claim.scenario || "—")}</dd>
        <dt>最近更新</dt><dd>${time(claim.updated_at, true)}</dd>
      </dl>

      <div class="section">
        <h3>Agent 决策</h3>
        <div class="summary-box">
          <strong>${esc(decisionLabel(claim.decision))}</strong>
          ${claim.status === "pending_approval" ? " · 已转人工审批" : ""}
          ${claim.status === "approved" ? " · 已进入 OA 流程" : ""}
        </div>
      </div>

      <div class="section">
        <h3>执行轨迹</h3>
        ${renderTrace(steps)}
      </div>

      <div class="section">
        <h3>风险标记</h3>
        ${riskChips(claim.risk_flags)}
      </div>

      <div class="section">
        <h3>人工审批</h3>
        ${approvalsHtml}
      </div>

      <div class="section">
        <h3>审计轨迹</h3>
        ${logsHtml}
      </div>

      ${draft ? `<div class="section"><h3>OA 草稿</h3><div class="summary-box mono">${esc(draft.draft_no)} · ${esc(draft.status)}</div></div>` : ""}
      ${supplementHtml}
      ${approvalHtml}
    `;
  }

  async function approve(decision) {
    if (!state.detail || state.busy) return;
    const claimId = state.detail.claim.id;
    const comment = $("approval-comment")?.value.trim() || "";
    state.busy = true;
    document.querySelectorAll("[data-approve]").forEach((button) => { button.disabled = true; });
    try {
      const response = await apiFetch(`/claims/${encodeURIComponent(claimId)}/approve`, {
        method: "POST",
        body: JSON.stringify({ decision, comment }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      toast(decision === "approve" ? "已通过该报销单" : "已驳回该报销单");
      await loadClaims();
      await openClaim(claimId);
    } catch (exc) {
      toast(exc.message, true);
      document.querySelectorAll("[data-approve]").forEach((button) => { button.disabled = false; });
    } finally {
      state.busy = false;
    }
  }

  async function requestInfo() {
    if (!state.detail || state.busy) return;
    const claimId = state.detail.claim.id;
    const comment = $("approval-comment")?.value.trim() || "";
    if (!comment) {
      toast("请填写退回补充的审批意见", true);
      return;
    }
    state.busy = true;
    const button = document.querySelector("[data-request-info]");
    if (button) button.disabled = true;
    try {
      const response = await apiFetch(`/claims/${encodeURIComponent(claimId)}/request-info`, {
        method: "POST",
        body: JSON.stringify({ comment }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      toast("已退回申请人补充材料");
      await loadClaims();
      await openClaim(claimId);
    } catch (exc) {
      toast(exc.message, true);
      if (button) button.disabled = false;
    } finally {
      state.busy = false;
    }
  }

  async function supplement() {
    if (!state.detail || state.busy) return;
    const claim = state.detail.claim;
    const claimId = claim.id;
    const read = (id) => ($(id)?.value || "").trim();
    const payload = {};

    const amountText = read("supplement-amount");
    if (amountText) {
      const amount = Number(amountText);
      if (!Number.isFinite(amount)) {
        toast("金额格式不正确", true);
        return;
      }
      payload.amount = amount;
    }

    [
      ["supplement-invoice-no", "invoice_no", claim.invoice_no],
      ["supplement-seller", "seller", claim.seller],
      ["supplement-tax-no", "tax_no", claim.tax_no],
      ["supplement-invoice-date", "invoice_date", claim.invoice_date],
    ].forEach(([id, key, current]) => {
      const value = read(id);
      if (value && value !== String(current ?? "")) payload[key] = value;
    });

    const reason = read("supplement-reason");
    if (reason && reason !== (claim.reason || "")) payload.reason = reason;
    if (!Object.keys(payload).length) {
      toast("请至少填写一个需要补充的字段", true);
      return;
    }

    state.busy = true;
    const button = document.querySelector("[data-supplement]");
    if (button) button.disabled = true;
    try {
      const response = await apiFetch(`/claims/${encodeURIComponent(claimId)}/supplement`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = await response.json();
      toast(`已提交补充，进入第 ${data.round || 2} 轮处理`);
      await loadClaims();
      await openClaim(claimId);
    } catch (exc) {
      toast(exc.message, true);
      if (button) button.disabled = false;
    } finally {
      state.busy = false;
    }
  }

  async function logout() {
    try {
      await apiFetch("/auth/logout", {
        method: "POST",
        body: JSON.stringify({ refresh_token: state.refresh, all_sessions: true }),
      });
    } catch {
      /* 本地清理优先 */
    }
    clearSession();
    showLogin();
  }

  function bind() {
    document.querySelectorAll(".account").forEach((button) => {
      button.addEventListener("click", () => {
        document.querySelectorAll(".account").forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        state.selectedUser = button.dataset.user;
      });
    });
    document.querySelector('.account[data-user="u_mgr"]').classList.add("active");
    $("login-form").addEventListener("submit", login);
    $("logout-btn").addEventListener("click", logout);
    $("refresh-btn").addEventListener("click", loadClaims);
    $("search").addEventListener("input", (event) => {
      state.query = event.target.value;
      renderTable();
    });
    $("filters").addEventListener("click", (event) => {
      const button = event.target.closest("[data-filter]");
      if (!button) return;
      state.filter = button.dataset.filter;
      renderFilters();
      renderTable();
    });
    $("claims-body").addEventListener("click", (event) => {
      const button = event.target.closest("[data-open]");
      if (button) openClaim(button.dataset.open);
    });
    $("drawer-close").addEventListener("click", closeDrawer);
    $("drawer-mask").addEventListener("click", closeDrawer);
    $("drawer-body").addEventListener("click", (event) => {
      const approveButton = event.target.closest("[data-approve]");
      if (approveButton) {
        approve(approveButton.dataset.approve);
        return;
      }
      if (event.target.closest("[data-request-info]")) {
        requestInfo();
        return;
      }
      if (event.target.closest("[data-supplement]")) supplement();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && $drawer.classList.contains("open")) closeDrawer();
    });
  }

  async function init() {
    bind();
    if (!state.access) return;
    try {
      const response = await apiFetch("/auth/me");
      if (!response.ok) throw new Error("session expired");
      const data = await response.json();
      state.user = data.user;
      localStorage.setItem(STORAGE.user, JSON.stringify(state.user));
      showApp();
    } catch {
      forceLogout();
    }
  }

  init();
})();
