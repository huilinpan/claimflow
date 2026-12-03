"""ClaimFlow v3 API：JWT 鉴权 + RBAC + 可观测性。

- 鉴权：POST /auth/login 换取 Bearer Token，业务接口默认必须带 token；
- RBAC：employee 只能看自己的单，manager / finance 可审批和跑评测；
- 可观测：支持 W3C traceparent 透传，输出 JSON 访问日志，/metrics 暴露 Prometheus 指标，
  /health 汇总数据库、队列和任务心跳检查并按阈值返回 degraded。
"""

import json
import math
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from claimflow import __version__, agent, auth, config, jobs, llm as llm_module, observability, ratelimit, storage, taskqueue


class SubmitRequest(BaseModel):
    scenario: str = Field(default="normal", description="发票场景；未传 invoice_no 时使用")
    invoice_no: Optional[str] = Field(default=None, description="指定发票号码")
    project: str = Field(default="P001", description="项目编码")
    reason: str = Field(default="客户现场支持，市内交通费", description="报销事由")
    mode: Literal["rules", "llm"] = Field(default="rules", description="决策模式")
    provider: Optional[str] = Field(default=None, description="LLM provider：mock / openai")
    model: Optional[str] = Field(default=None, description="模型名")


class ApproveRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = ""


class RequestInfoRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=500, description="退回补充的必填意见")


class SupplementRequest(BaseModel):
    reason: Optional[str] = Field(default=None, description="补充或修改报销事由")
    invoice_no: Optional[str] = Field(default=None, description="补充发票号码")
    invoice_date: Optional[str] = Field(default=None, description="补充开票日期")
    seller: Optional[str] = Field(default=None, description="补充销售方")
    amount: Optional[float] = Field(default=None, description="补充金额")
    tax_no: Optional[str] = Field(default=None, description="补充纳税人识别号")
    scenario: Optional[str] = Field(default=None, description="补充发票场景")
    mode: Literal["rules", "llm"] = Field(default="rules", description="补充后重新处理的模式")
    provider: Optional[str] = Field(default=None, description="LLM provider：mock / openai")
    model: Optional[str] = Field(default=None, description="模型名")


class EvalRequest(BaseModel):
    mode: Literal["rules", "llm"] = "rules"
    provider: Optional[str] = None
    model: Optional[str] = None
    repeat: int = Field(default=1, ge=1, le=3)
    limit: int = Field(default=20, ge=1, le=200, description="只跑前 N 条用例")
    judge: bool = Field(default=False, description="启用 LLM-as-Judge（每条用例一次）")
    task_set: Literal["v1", "v2"] = Field(default="v1", description="v1=60 条基线，v2=200 条扩展集")


class LoginRequest(BaseModel):
    user_id: str = Field(..., description="用户 ID：u_emp / u_mgr / u_fin")
    password: str = Field(..., description="演示密码默认 demo123，可用 CLAIMFLOW_DEMO_PASSWORD 覆盖")


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., description="登录或上一次刷新返回的 refresh token")


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = Field(default=None, description="同时撤销该 refresh token")
    all_sessions: bool = Field(default=False, description="撤销该用户所有 refresh token")


def get_db():
    conn = storage.get_conn()
    try:
        yield conn
    finally:
        conn.close()


def public_user(user):
    return {key: user.get(key) for key in ("id", "name", "department", "role")}


def _bearer_token(authorization):
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(
    request: Request,
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
    conn=Depends(get_db),
):
    token = _bearer_token(authorization)
    user = None
    if token:
        try:
            payload = auth.decode_access_token(token)
        except auth.AuthError as exc:
            observability.METRICS.inc("claimflow_auth_failures_total", reason="token")
            raise HTTPException(
                status_code=401,
                detail=f"鉴权失败：{exc}",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if storage.is_access_token_revoked(conn, payload.get("jti")):
            observability.METRICS.inc("claimflow_auth_failures_total", reason="revoked")
            raise HTTPException(
                status_code=401,
                detail="token 已注销",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user = storage.get_user(conn, payload["sub"])
        if not user:
            observability.METRICS.inc("claimflow_auth_failures_total", reason="unknown_user")
            raise HTTPException(
                status_code=401,
                detail="token 对应的用户不存在",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.jti = payload.get("jti")
        request.state.token_exp = payload.get("exp")
    elif x_user_id and os.getenv("CLAIMFLOW_ALLOW_HEADER_AUTH", "0") == "1":
        # 仅本地调试用；默认关闭，避免绕过 JWT。
        user = storage.get_user(conn, x_user_id)
        if not user:
            raise HTTPException(status_code=401, detail=f"未知用户：{x_user_id}")
    if not user:
        observability.METRICS.inc("claimflow_auth_failures_total", reason="missing")
        raise HTTPException(
            status_code=401,
            detail="缺少 Bearer Token。请先调用 POST /auth/login 获取 token。",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.user_id = user["id"]
    request.state.role = user["role"]
    return user


def require_roles(*roles):
    def dependency(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail=f"需要角色：{' / '.join(roles)}")
        return user

    return dependency


def _json_or(value, default):
    if isinstance(value, (list, dict)):
        return value
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _claim_dict(row):
    if row is None:
        return None
    data = dict(row)
    data["risk_flags"] = _json_or(data.get("risk_flags"), [])
    return data


def _audit_dict(row):
    data = dict(row)
    data["detail"] = _json_or(data.get("detail"), {})
    return data


def _agent_summary(result):
    if not result:
        return None
    proposed = result.get("proposed") or {}
    return {
        "mode": result.get("mode", "rules"),
        "steps": result.get("steps"),
        "tools_used": result.get("tools_used", []),
        "usage": result.get("usage", {}),
        "guardrail": result.get("guardrail", {}),
        "proposed": {
            "status": proposed.get("status"),
            "decision": proposed.get("decision"),
            "summary": proposed.get("summary"),
        } if proposed else None,
    }


@asynccontextmanager
async def lifespan(app):
    auth.validate_secret()
    storage.init_db()
    JOBS.recover()
    stop_healer = JOBS.start_healer()
    try:
        conn = storage.get_conn()
        try:
            invoice_count = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        finally:
            conn.close()
        if invoice_count == 0:
            storage.generate_invoices(100)
        yield
    finally:
        stop_healer.set()


app = FastAPI(
    title="ClaimFlow API",
    version=__version__,
    description="企业费用报销审批 Agent。JWT 鉴权 + RBAC；支持 W3C traceparent 透传，/metrics 暴露 Prometheus 指标，/health 汇总队列与心跳告警；评测任务支持 inline / RQ 队列。",
    lifespan=lifespan,
)

JOBS = jobs.EvalJobRegistry()
LOGIN_LIMITER = ratelimit.LoginRateLimiter(config.login_max_attempts(), config.login_window_seconds())

WEB_DIR = Path(__file__).resolve().parent / "web"
app.mount("/ui", StaticFiles(directory=str(WEB_DIR), html=True), name="ui")


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    trace_id = observability.parse_traceparent(request.headers.get("traceparent"))
    if not trace_id:
        trace_id = (
            observability.normalize_trace_id(request.headers.get("X-Trace-ID"))
            or observability.new_trace_id()
        )
    token = observability.set_request_id(request_id)
    trace_token = observability.set_trace_id(trace_id)
    request.state.trace_id = trace_id
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Trace-ID"] = trace_id
        response.headers["traceparent"] = observability.format_traceparent(trace_id)
        return response
    except Exception:
        observability.log_event("http.error", method=request.method, path=request.url.path)
        raise
    finally:
        elapsed = time.perf_counter() - started
        route = request.scope.get("route")
        metric_path = getattr(route, "path", None) or request.url.path
        observability.METRICS.inc(
            "claimflow_http_requests_total",
            method=request.method,
            path=metric_path,
            status=str(status_code),
        )
        observability.METRICS.observe(
            "claimflow_http_request_duration_seconds",
            elapsed,
            method=request.method,
            path=metric_path,
        )
        observability.log_event(
            "http.access",
            method=request.method,
            path=request.url.path,
            status=status_code,
            latency_ms=round(elapsed * 1000, 1),
            user_id=getattr(request.state, "user_id", None),
            client=request.client.host if request.client else None,
        )
        observability.reset_request_id(token)
        observability.reset_trace_id(trace_token)


def _client_meta(request):
    ip = request.client.host if request.client else None
    return ip, request.headers.get("User-Agent")


def _issue_tokens(conn, user, request, rotate_from=None):
    """签发 access + refresh；refresh 只把哈希写库，轮换时撤销旧 token。"""
    plain, token_hash = auth.new_refresh_token()
    if rotate_from:
        storage.revoke_refresh_token(conn, rotate_from, replaced_by=token_hash)
    ip, user_agent = _client_meta(request)
    storage.create_refresh_token(
        conn, user["id"], token_hash, auth.refresh_expires_at(), ip=ip, user_agent=user_agent
    )
    storage.purge_expired_auth(conn)
    return {
        "access_token": auth.create_access_token(user),
        "refresh_token": plain,
        "token_type": "bearer",
        "expires_in": auth.token_ttl_seconds(),
        "refresh_expires_in": auth.refresh_ttl_seconds(),
        "user": public_user(user),
    }


@app.post("/auth/login", tags=["auth"])
def login(payload: LoginRequest, request: Request, conn=Depends(get_db)):
    ip, _ = _client_meta(request)
    allowed, retry_after = LOGIN_LIMITER.check(ip, payload.user_id)
    if not allowed:
        observability.METRICS.inc("claimflow_auth_rate_limited_total", scope="login")
        observability.log_event("auth.rate_limited", user_id=payload.user_id, ip=ip)
        raise HTTPException(
            status_code=429,
            detail="登录尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(retry_after)},
        )
    user = storage.get_user(conn, payload.user_id)
    if not user or not auth.verify_password(payload.password, user.get("password_hash")):
        LOGIN_LIMITER.record_failure(ip, payload.user_id)
        observability.METRICS.inc("claimflow_auth_failures_total", reason="login")
        observability.log_event("auth.login_failed", user_id=payload.user_id, ip=ip)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    LOGIN_LIMITER.reset(ip, payload.user_id)
    observability.METRICS.inc("claimflow_auth_success_total")
    observability.log_event("auth.login", user_id=user["id"], role=user["role"])
    return _issue_tokens(conn, user, request)


@app.post("/auth/refresh", tags=["auth"])
def refresh_tokens(payload: RefreshRequest, request: Request, conn=Depends(get_db)):
    token_hash = auth.hash_refresh_token(payload.refresh_token)
    row = storage.get_refresh_token(conn, token_hash)
    if not row or row.get("revoked_at") or auth.is_expired(row.get("expires_at")):
        if row and row.get("revoked_at"):
            observability.log_event("auth.refresh_reuse", user_id=row["user_id"])
        observability.METRICS.inc("claimflow_auth_failures_total", reason="refresh")
        raise HTTPException(status_code=401, detail="refresh token 无效、已撤销或已过期")
    user = storage.get_user(conn, row["user_id"])
    if not user:
        observability.METRICS.inc("claimflow_auth_failures_total", reason="refresh_user")
        raise HTTPException(status_code=401, detail="refresh token 对应的用户不存在")
    observability.METRICS.inc("claimflow_auth_refresh_total")
    observability.log_event("auth.refresh", user_id=user["id"])
    return _issue_tokens(conn, user, request, rotate_from=token_hash)


@app.post("/auth/logout", tags=["auth"])
def logout(
    request: Request,
    payload: Optional[LogoutRequest] = None,
    user=Depends(current_user),
    conn=Depends(get_db),
):
    data = payload or LogoutRequest()
    jti = getattr(request.state, "jti", None)
    expires_at = getattr(request.state, "token_exp", None)
    if jti:
        expiry = (
            datetime.fromtimestamp(int(expires_at), timezone.utc).isoformat(timespec="seconds")
            if expires_at
            else auth.refresh_expires_at()
        )
        storage.revoke_access_token(conn, jti, user["id"], expiry, reason="logout")
    revoked_refresh = 0
    if data.refresh_token:
        row = storage.get_refresh_token(conn, auth.hash_refresh_token(data.refresh_token))
        if row and row["user_id"] == user["id"]:
            revoked_refresh += storage.revoke_refresh_token(conn, row["token_hash"])
    if data.all_sessions:
        revoked_refresh += storage.revoke_user_refresh_tokens(conn, user["id"])
    observability.METRICS.inc("claimflow_auth_logout_total")
    observability.log_event(
        "auth.logout", user_id=user["id"], all_sessions=data.all_sessions, refresh_revoked=revoked_refresh
    )
    return {
        "revoked": True,
        "access_token": bool(jti),
        "refresh_tokens": revoked_refresh,
        "all_sessions": data.all_sessions,
    }


@app.get("/auth/me", tags=["auth"])
def me(user=Depends(current_user)):
    return {"user": public_user(user)}


def _seconds_since(value):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - moment).total_seconds())


def _system_metrics():
    """抓取时从数据库和队列汇总 gauge，避免进程内状态过期。"""
    lines = []
    db_started = time.perf_counter()
    conn = storage.get_conn()
    try:
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM eval_jobs GROUP BY status"):
            lines.append(f'claimflow_eval_jobs{{status="{row["status"]}"}} {row["n"]}')
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM claims GROUP BY status"):
            lines.append(f'claimflow_claims{{status="{row["status"]}"}} {row["n"]}')
        heartbeat = conn.execute(
            "SELECT MAX(heartbeat_at) AS heartbeat FROM eval_jobs WHERE status = 'running'"
        ).fetchone()
    finally:
        conn.close()
    lines.append(f"claimflow_db_up 1")
    lines.append(f"claimflow_db_latency_ms {(time.perf_counter() - db_started) * 1000:.1f}")
    age = _seconds_since(heartbeat["heartbeat"] if heartbeat else None)
    if age is not None:
        lines.append(f"claimflow_eval_heartbeat_age_seconds {age:.1f}")
    depth = taskqueue.queue_depth()
    if depth >= 0:
        lines.append(f'claimflow_queue_depth{{backend="{config.queue_backend()}"}} {depth}')
    return "\n".join(lines) + ("\n" if lines else "")


@app.get("/metrics", include_in_schema=False)
def metrics():
    body = observability.METRICS.render()
    try:
        body += _system_metrics()
    except Exception as exc:  # 指标抓取失败不应影响基础指标
        observability.log_event("metrics.system_failed", error=str(exc))
    return Response(
        body,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/")
def root():
    return {"name": "ClaimFlow API", "version": __version__, "docs": "/docs", "ui": "/ui/"}


@app.get("/health")
def health():
    started = time.perf_counter()
    try:
        conn = storage.get_conn()
        try:
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            job_counts = {
                row["status"]: row["n"]
                for row in conn.execute("SELECT status, COUNT(*) AS n FROM eval_jobs GROUP BY status")
            }
            heartbeat = conn.execute(
                "SELECT MAX(heartbeat_at) AS heartbeat FROM eval_jobs WHERE status = 'running'"
            ).fetchone()
        finally:
            conn.close()

        db_latency_ms = round((time.perf_counter() - started) * 1000, 1)
        queue_state = taskqueue.ping()
        queue_depth = taskqueue.queue_depth()
        heartbeat_age = _seconds_since(heartbeat["heartbeat"] if heartbeat else None)
        running = job_counts.get("running", 0)

        alerts = []
        if queue_state not in ("inline", "ok"):
            alerts.append({"code": "queue_unavailable", "message": f"任务队列不可用：{queue_state}"})
        if queue_depth > config.alert_queue_depth():
            alerts.append(
                {
                    "code": "queue_backlog",
                    "message": f"排队任务 {queue_depth} 超过阈值 {config.alert_queue_depth()}",
                }
            )
        if running and (
            heartbeat_age is None or heartbeat_age > config.alert_heartbeat_age_seconds()
        ):
            alerts.append(
                {
                    "code": "worker_heartbeat_stale",
                    "message": f"{running} 个 running 任务心跳超过 {config.alert_heartbeat_age_seconds()} 秒",
                }
            )

        return {
            "status": "degraded" if alerts else "ok",
            "version": __version__,
            "db": "postgres" if config.backend() == "postgres" else str(storage.DB_PATH),
            "users": users,
            "claims": claims,
            "auth": "jwt",
            "queue_backend": config.queue_backend(),
            "queue": queue_state,
            "queue_depth": queue_depth,
            "eval_jobs": job_counts,
            "heartbeat_age_seconds": round(heartbeat_age, 1) if heartbeat_age is not None else None,
            "db_latency_ms": db_latency_ms,
            "alerts": alerts,
            "auto_resume": config.auto_resume(),
            "llm_provider": os.getenv("LLM_PROVIDER", "mock"),
        }
    except Exception as exc:
        return {"status": "degraded", "version": __version__, "error": str(exc)}


@app.get("/claims")
def list_claims(
    status: Optional[str] = Query(default=None, description="按状态过滤"),
    limit: int = Query(default=50, ge=1, le=200),
    user=Depends(current_user),
    conn=Depends(get_db),
):
    rows = storage.list_claims(conn)
    if user["role"] == "employee":
        rows = [row for row in rows if row["user_id"] == user["id"]]
    if status:
        rows = [row for row in rows if row["status"] == status]
    items = [_claim_dict(row) for row in rows[:limit]]
    return {"count": len(items), "items": items}


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str, user=Depends(current_user), conn=Depends(get_db)):
    row = storage.fetch_claim(conn, claim_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"报销单不存在：{claim_id}")
    if user["role"] == "employee" and row["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="只能查看自己的报销单")
    draft = storage.get_draft(conn, claim_id)
    return {
        "claim": _claim_dict(row),
        "approvals": [dict(item) for item in storage.get_approvals(conn, claim_id)],
        "audit_logs": [_audit_dict(item) for item in storage.get_audit_logs(conn, claim_id)],
        "agent_steps": storage.get_agent_steps(conn, claim_id),
        "oa_draft": dict(draft) if draft else None,
    }


@app.post("/claims")
def submit_claim(
    payload: SubmitRequest,
    response: Response,
    user=Depends(current_user),
    conn=Depends(get_db),
):
    client = None
    if payload.mode == "llm":
        try:
            client = llm_module.make_llm(provider=payload.provider, model=payload.model)
        except llm_module.LLMError as exc:
            raise HTTPException(status_code=503, detail=f"LLM 不可用：{exc}")

    if payload.invoice_no:
        invoice = storage.find_invoice(conn, invoice_no=payload.invoice_no)
    else:
        invoice = storage.find_invoice(conn, scenario=payload.scenario)
    if not invoice:
        raise HTTPException(
            status_code=409,
            detail="没有可用发票。请先执行 python main.py init --reset && python main.py generate，或换一个场景。",
        )

    claim, created = storage.create_claim(conn, user["id"], invoice, payload.reason, payload.project)
    current = storage.fetch_claim(conn, claim["id"])
    result = None
    if created or (current and current["status"] == "processing"):
        result = agent.process_claim(conn, claim["id"], mode=payload.mode, llm=client)

    response.status_code = 201 if created else 200
    current = storage.fetch_claim(conn, claim["id"])
    return {
        "created": created,
        "claim": _claim_dict(current),
        "agent": _agent_summary(result),
    }


@app.post("/claims/{claim_id}/supplement")
def supplement_claim(
    claim_id: str,
    payload: SupplementRequest,
    user=Depends(current_user),
    conn=Depends(get_db),
):
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail=f"报销单不存在：{claim_id}")
    if claim["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="只能补充自己的报销单")
    if claim["status"] != "need_info":
        raise HTTPException(status_code=409, detail=f"当前状态 {claim['status']} 不可补充材料")

    fields = {}
    for key in storage.SUPPLEMENT_INVOICE_FIELDS:
        value = getattr(payload, key)
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        fields[key] = value
    reason = payload.reason.strip() if isinstance(payload.reason, str) else payload.reason
    if reason == "":
        reason = None
    if not fields and reason is None:
        raise HTTPException(status_code=422, detail="至少提供一个需要补充的字段")
    if "amount" in fields and not math.isfinite(float(fields["amount"])):
        raise HTTPException(status_code=422, detail="补充金额必须是有限数字")

    client = None
    if payload.mode == "llm":
        try:
            client = llm_module.make_llm(provider=payload.provider, model=payload.model)
        except llm_module.LLMError as exc:
            raise HTTPException(status_code=503, detail=f"LLM 不可用：{exc}")

    try:
        result = agent.supplement_claim(
            conn,
            claim_id,
            user["id"],
            fields,
            reason=reason,
            mode=payload.mode,
            llm=client,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    current = storage.fetch_claim(conn, claim_id)
    return {
        "claim": _claim_dict(current),
        "agent": _agent_summary(result),
        "round": storage.latest_agent_round(conn, claim_id),
    }


@app.post("/claims/{claim_id}/approve")
def approve_claim(
    claim_id: str,
    payload: ApproveRequest,
    user=Depends(require_roles("manager", "finance")),
    conn=Depends(get_db),
):
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail=f"报销单不存在：{claim_id}")
    if claim["user_id"] == user["id"]:
        raise HTTPException(status_code=403, detail="不能审批自己的报销单")
    if claim["status"] != "pending_approval":
        raise HTTPException(status_code=409, detail=f"当前状态 {claim['status']} 不可审批")

    updated = agent.approve_claim(conn, claim_id, user["id"], payload.decision, payload.comment)
    if not updated:
        raise HTTPException(status_code=500, detail="审批失败，请查看服务日志")
    draft = storage.get_draft(conn, claim_id)
    return {
        "claim": _claim_dict(updated),
        "approvals": [dict(item) for item in storage.get_approvals(conn, claim_id)],
        "oa_draft": dict(draft) if draft else None,
    }


@app.post("/claims/{claim_id}/request-info")
def request_info(
    claim_id: str,
    payload: RequestInfoRequest,
    user=Depends(require_roles("manager", "finance")),
    conn=Depends(get_db),
):
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail=f"报销单不存在：{claim_id}")
    if claim["user_id"] == user["id"]:
        raise HTTPException(status_code=403, detail="不能退回自己的报销单")
    if claim["status"] != "pending_approval":
        raise HTTPException(status_code=409, detail=f"当前状态 {claim['status']} 不可退回补充")
    try:
        updated = agent.request_info(conn, claim_id, user["id"], payload.comment)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "claim": _claim_dict(updated),
        "approvals": [dict(item) for item in storage.get_approvals(conn, claim_id)],
    }


@app.post("/eval/run", status_code=202)
def run_eval(payload: EvalRequest, user=Depends(require_roles("manager", "finance"))):
    data = payload.model_dump()
    data["tasks_path"] = "eval/tasks_v2.json" if payload.task_set == "v2" else "eval/tasks_v1.json"
    # inline 线程与 RQ worker 都复用该 trace，评测日志可以追回提交它的那次请求。
    data["trace_id"] = observability.current_trace_id()
    data["request_id"] = observability.current_request_id()
    try:
        job = JOBS.submit(data)
    except Exception as exc:  # Redis 不可用等入队失败
        raise HTTPException(status_code=503, detail=f"评测任务入队失败：{exc}")
    return {"job": job}


@app.get("/eval/jobs")
def list_eval_jobs(
    limit: int = Query(default=20, ge=1, le=50),
    user=Depends(require_roles("manager", "finance")),
):
    items = JOBS.list(limit)
    return {"count": len(items), "items": items}


@app.get("/eval/jobs/{job_id}")
def get_eval_job(job_id: str, user=Depends(require_roles("manager", "finance"))):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"评测任务不存在：{job_id}")
    return {"job": job}


@app.post("/eval/jobs/{job_id}/cancel")
def cancel_eval_job(job_id: str, user=Depends(require_roles("manager", "finance"))):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"评测任务不存在：{job_id}")
    if job["status"] in ("succeeded", "failed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"任务已结束（{job['status']}），无法取消")
    return {"job": JOBS.cancel(job_id)}


@app.post("/eval/jobs/{job_id}/retry", status_code=202)
def retry_eval_job(job_id: str, user=Depends(require_roles("manager", "finance"))):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"评测任务不存在：{job_id}")
    if job["status"] not in ("failed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"只有 failed / cancelled 任务可以重试，当前 {job['status']}")
    try:
        new_job = JOBS.retry(job_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"评测任务入队失败：{exc}")
    return {"job": new_job}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api:app", host="127.0.0.1", port=8000, reload=False)
