#!/usr/bin/env python3
# 终端和管理机器人使用登录账号的普通 Colab 会话，沿用官方 colab new 的申请方式。
import argparse
import copy
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from concurrent.futures import Future
from datetime import datetime
from urllib.parse import urlparse

API = "https://colaboratory.googleapis.com/v1beta/"
ALLOCATION_SECONDS = 90
XSSI_PREFIX = ")]}'\n"
_ORIGINAL_GAI_FAMILY = None


def validate_proxy_url(raw):
    """Validate an HTTP/HTTPS/SOCKS5 proxy URL without exposing or accepting unsafe strings."""
    value = (raw or "").strip()
    if not value:
        return ""
    if any(ch.isspace() for ch in value) or len(value) > 256:
        raise ValueError("Invalid proxy URL")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError("Unsupported proxy scheme")
    if not parsed.hostname or not parsed.port or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Expected scheme://host:port")
    return value


def apply_network_settings(proxy="", ipv4_only=False):
    """Apply optional outbound proxy and IPv4-only socket resolution for this process."""
    global _ORIGINAL_GAI_FAMILY
    clean_proxy = validate_proxy_url(proxy)
    keys = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy")
    if clean_proxy:
        for key in keys:
            os.environ[key] = clean_proxy
        os.environ["no_proxy"] = "127.0.0.1,localhost,::1"
        os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
    else:
        for key in keys:
            os.environ.pop(key, None)
    try:
        import urllib3.util.connection as urllib3_conn

        if _ORIGINAL_GAI_FAMILY is None:
            _ORIGINAL_GAI_FAMILY = urllib3_conn.allowed_gai_family
        urllib3_conn.allowed_gai_family = (lambda: socket.AF_INET) if ipv4_only else _ORIGINAL_GAI_FAMILY
    except ImportError:
        pass


def suggest_session_name(gpu, existing_names=(), endpoint=""):
    """Generate a local session name for an unassigned [?] runtime matching lib.sh."""
    base = re.sub(r"[^a-z0-9_-]", "", (gpu or "vm").lower()) or "vm"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", base):
        base = "vm"
    taken = set(existing_names or ())
    if base not in taken:
        return base
    suffix = re.sub(r"[^A-Za-z0-9]", "", endpoint or "")[-8:].lower() or uuid.uuid4().hex[:6]
    candidate = f"{base}-{suffix}"
    if candidate not in taken:
        return candidate
    return f"{base}-{uuid.uuid4().hex[:6]}"


def _parse_xssi_json(raw):
    if not isinstance(raw, str) or not raw.strip():
        return {}
    text = raw.strip()
    if text.startswith(XSSI_PREFIX.strip()):
        _, _, text = text.partition("\n")
    try:
        data = json.loads(text.strip())
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def diagnose_assign_error(exc, code=None, elapsed=0.0):
    """Classify a Colab assignment failure safely without leaking tokens or raw bodies."""
    body_raw = getattr(exc, "response_body", "") or ""
    data = _parse_xssi_json(body_raw)
    outcome = data.get("outcome") if isinstance(data.get("outcome"), int) else None
    lowered = body_raw.lower() if isinstance(body_raw, str) else ""

    if outcome == 5:
        return {"kind": "denylisted", "code": code or 200, "outcome": 5, "elapsed": round(elapsed, 1)}
    if "terms of service" in lowered:
        return {"kind": "tos", "code": code or 403, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code == 412:
        return {"kind": "limit", "code": 412, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code == 400:
        return {"kind": "entitlement", "code": 400, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code in (401, 403):
        return {"kind": "auth_or_region", "code": code, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code == 429:
        return {"kind": "rate_limit", "code": 429, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code == 504:
        return {"kind": "timeout", "code": 504, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if code in (502, 503):
        kind = "fast_503" if 0 < elapsed < 8.0 else "capacity"
        return {"kind": kind, "code": code, "outcome": outcome, "elapsed": round(elapsed, 1)}
    if outcome is not None:
        return {"kind": "outcome_rejected", "code": code or 200, "outcome": outcome, "elapsed": round(elapsed, 1)}
    return {"kind": "declined", "code": code, "outcome": outcome, "elapsed": round(elapsed, 1)}


def diagnose_unexpected_exception(exc, elapsed=0.0):
    """Extract safe outcome codes from pydantic ValidationError when HTTP 200 returns {'outcome': N}."""
    errors_fn = getattr(exc, "errors", None)
    if callable(errors_fn):
        try:
            for item in errors_fn():
                inp = item.get("input") if isinstance(item, dict) else None
                if isinstance(inp, dict) and isinstance(inp.get("outcome"), int):
                    outcome = inp["outcome"]
                    kind = "denylisted" if outcome == 5 else "outcome_rejected"
                    return {"kind": kind, "code": 200, "outcome": outcome, "elapsed": round(elapsed, 1)}
        except Exception:  # noqa: BLE001
            pass
    return {"kind": "unknown", "code": None, "outcome": None, "elapsed": round(elapsed, 1)}


class AllocationSession:
    """One deadline for the CLI's initial GET, the assignment POST and verification."""

    def __init__(self, session, deadline):
        self.session = session
        self.deadline = deadline

    def request(self, *args, **kwargs):
        from requests.exceptions import Timeout

        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        kwargs["timeout"] = min(remaining, kwargs.get("timeout") or remaining)
        result = Future()

        # Socket timeouts alone do not bound DNS or a slow response. Only the current
        # request may finish late. The CLI cannot issue a subsequent POST on its own.
        def send():
            try:
                if time.monotonic() >= self.deadline:
                    raise TimeoutError
                result.set_result(self.session.request(*args, **kwargs))
            except Timeout:
                result.set_exception(TimeoutError())
            except Exception as exc:  # noqa: BLE001
                result.set_exception(exc)

        threading.Thread(target=send, daemon=True).start()
        return result.result(timeout=remaining)


def allocation_client(client):
    # 只在本次开机期间限时，管理机器人查询余额和关机继续使用原来的登录会话。
    limited = copy.copy(client)
    limited.session = AllocationSession(client.session, time.monotonic() + ALLOCATION_SECONDS)
    return limited


def say(text):
    print(text, flush=True)


def early_stop_line(gpu, lang, detail, high_mem=False):
    if gpu in ("A100", "T4"):
        gpu += " High-RAM" if high_mem else " Standard"
    if lang == "en":
        return (
            f"[colab] Google could not allocate {gpu} in time ({detail}). "
            "Retry later or choose another GPU or RAM configuration."
        )
    return (
        f"[colab] Google 未能及时分配 {gpu}（{detail}）。"
        "可以稍后重试，或改选其他 GPU 或内存规格。"
    )


class ApiError(Exception):
    def __init__(self, status, message, reason=""):
        super().__init__(message)
        self.status = status
        self.reason = reason


def call(session, project, method, path, timeout=60, **kwargs):
    response = session.request(
        method,
        API + path,
        headers={"x-goog-user-project": project},
        timeout=timeout,
        **kwargs,
    )
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.ok:
        return body
    error = body.get("error") or {}
    reason = ""
    for detail in error.get("details") or []:
        if detail.get("reason"):
            reason = detail["reason"]
            break
    message = error.get("message") or response.text[:300]
    raise ApiError(response.status_code, message, reason)


def delete_runtime(session, project, runtime_id):
    try:
        call(
            session,
            project,
            "DELETE",
            f"runtimes/{runtime_id}",
            params={"allowMissing": "true"},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        say(f"[colab] Could not remove runtime {runtime_id}: {type(exc).__name__}")
        return False
    return True


def shape_for(gpu, high_mem):
    if high_mem and gpu in ("T4", "A100", "NONE"):
        return "SHAPE_HIGHMEM"
    return "SHAPE_STANDARD"


def wait_until_done(session, project, operation):
    deadline = time.time() + 240
    while not operation.get("done"):
        if time.time() > deadline:
            raise ApiError(504, "allocation timed out", "TIMEOUT")
        started = time.time()
        name = operation.get("name") or ""
        operation = call(
            session,
            project,
            "GET",
            name + ":wait",
            params={"timeout": "30s"},
            timeout=45,
        )
        if not operation.get("done") and time.time() - started < 5:
            time.sleep(5)
    return operation


def operation_reasons(operation):
    error = operation.get("error") or {}
    reasons = []
    for detail in error.get("details") or []:
        reason = detail.get("reason")
        if reason:
            reasons.append(reason)
    return reasons, error.get("message") or ""


def register_session(session_name, gpu, high_mem, connection):
    from colab_cli.common import state
    from colab_cli.state import SessionState

    url = (connection.get("url") or "").rstrip("/")
    expires = connection.get("expireTime") or connection.get("expire_time") or ""
    expires_at = None
    if expires:
        expires_at = datetime.fromisoformat(expires)
    # colab ssh / stop 认的是旧接口列出的 endpoint。公开接口创建后，用同一个地址对上那条记录。
    endpoint = tunnel_endpoint(url)
    if not endpoint or not url or not connection.get("token"):
        raise RuntimeError("the machine started, but it did not appear in colab sessions")
    state.store.add(
        SessionState(
            name=session_name,
            token=connection["token"],
            url=connection["url"],
            endpoint=endpoint,
            token_expires_at=expires_at,
            variant="GPU",
            accelerator=gpu,
            machine_shape="HIGH_RAM" if high_mem and gpu in ("T4", "A100") else "STANDARD",
        )
    )


def tunnel_endpoint(url):
    if not url:
        return ""
    from colab_cli.common import state

    target = url.rstrip("/")
    for _ in range(8):
        try:
            assignments = state.client._list_assignments_tunnel()
        except Exception:  # noqa: BLE001
            assignments = []
        for assignment in assignments:
            proxy = assignment.runtime_proxy_info
            if proxy and (proxy.url or "").rstrip("/") == target and assignment.endpoint:
                return assignment.endpoint
        time.sleep(2)
    return ""


def attach(endpoint, name, lang, *, created=False, client=None):
    """Register one listed runtime locally. Never allocate or delete a VM."""

    def fail(zh, en):
        print("[colab] " + (en if lang == "en" else zh), file=sys.stderr)
        return 1

    if not endpoint or not name or name == "?":
        return fail("缺少会话地址或名称。", "Missing endpoint or session name.")
    try:
        from colab_cli.common import state
        from colab_cli.state import SessionState

        # 与 colab new 使用相同的个人会话接口。新机器可能要稍后才会出现在列表里。
        state.use_public_api = False
        for attempt in range(8 if created else 1):
            if attempt:
                time.sleep(2)
            active = (client or state.client).list_assignments()
            assignment = next((a for a in active if a.endpoint == endpoint), None)
            if assignment is not None:
                break
        if assignment is None:
            return fail(
                "所选机器已不在当前账号的会话列表中，请重新选择。",
                "The selected VM is no longer listed for this account. Select it again.",
            )
        proxy = assignment.runtime_proxy_info
        if not proxy or not proxy.token or not proxy.url.startswith("https://") or proxy.token_expires_in_seconds <= 0:
            return fail(
                "Colab 暂未返回有效的连接信息，请等机器就绪后重试。",
                "Colab has not returned usable connection details. Retry when the VM is ready.",
            )
        session = SessionState(
            name=name,
            endpoint=endpoint,
            url=proxy.url,
            token=proxy.token,
            token_expires_at=proxy.expires_at(),
            accelerator=assignment.accelerator.value,
            variant=assignment.variant.name,
            machine_shape=assignment.machine_shape.name,
        )
        # CLI 的 add 会覆盖同名记录。用它的写锁把冲突检查和保存放在一起。
        store = state.store
        with store._lock_exclusive() as handle:
            sessions = store._load_raw(handle)
            # CLI 也会将无法解析的配置当作空列表返回。保留原文件供用户恢复。
            if not sessions:
                handle.seek(0)
                if json.loads(handle.read().strip() or "{}") != {}:
                    return fail("本机会话文件格式异常，已保留原文件。", "Invalid session file. No changes made.")
            if name in sessions and sessions[name].endpoint == endpoint:
                return 0
            # 旧机器回收后，常驻管理机器人可能仍有一条同名本机记录。
            occupied = name in sessions and (
                not created or any(a.endpoint == sessions[name].endpoint for a in active)
            )
            if occupied or any(s.endpoint == endpoint for s in sessions.values()):
                return fail(
                    "本机会话列表已变化，请用 colab sessions 核对后重试。",
                    "The local session list changed. Check colab sessions and retry.",
                )
            sessions[name] = session
            store._save_raw(handle, sessions)
        return 0
    except TimeoutError:
        return 124 if created else fail("读取会话超时，请检查已有机器。", "Session lookup timed out. Check active VMs.")
    except Exception:  # noqa: BLE001
        # SDK 异常可能包含整条响应，不能把代理令牌写入日志。
        return fail(
            "无法登记已有会话，请检查 colab sessions、CLI 版本和本机配置目录权限。",
            "Could not register the VM. Check colab sessions, CLI version and local config permissions.",
        )


def create_personal(gpu, session_name, high_mem, lang, *, client=None, diagnosis=None):
    """Use the signed-in Colab CLI client. Never switch to a Cloud project on errors."""
    from colab_cli.client import ColabRequestError, TooManyAssignmentsError
    from colab_cli.commands.session import resolve_runtime_options
    from colab_cli.common import state
    from colab_cli.utils import get_status_code

    def record(info):
        if isinstance(diagnosis, dict):
            diagnosis.update(info)

    state.use_public_api = False
    variant, accelerator, shape = resolve_runtime_options(gpu=gpu, high_mem=high_mem)
    say(f"[colab] Creating session '{session_name}' · Colab {gpu}")
    if client is None:
        client = allocation_client(state.client)
    nbh = uuid.uuid4()
    started = time.monotonic()

    def reconcile_late_assignment():
        getter = getattr(client, "_get_assignment", None)
        if not callable(getter):
            return None
        try:
            candidate = getter(nbh, variant=variant, accelerator=accelerator, shape=shape)
        except Exception:  # noqa: BLE001
            return None
        if getattr(candidate, "endpoint", "") and getattr(candidate, "runtime_proxy_info", None):
            return candidate
        return None

    result = None
    try:
        result = client.assign(nbh, variant=variant, accelerator=accelerator, shape=shape)
    except TimeoutError:
        elapsed = time.monotonic() - started
        record({"kind": "timeout", "code": None, "outcome": None, "elapsed": round(elapsed, 1)})
        return 124
    except TooManyAssignmentsError:
        elapsed = time.monotonic() - started
        record({"kind": "limit", "code": 412, "outcome": None, "elapsed": round(elapsed, 1)})
        say("[colab] Check Colab sessions, compute units and availability." if lang == "en" else
            "[colab] Colab 暂时拒绝申请，请检查已有会话、计算单元和显卡余量。")
        return 1
    except ColabRequestError as exc:
        elapsed = time.monotonic() - started
        code = get_status_code(exc)
        diag = diagnose_assign_error(exc, code=code, elapsed=elapsed)
        record(diag)
        if code in (502, 503, 504) and diag["kind"] != "denylisted" and elapsed >= 20.0:
            result = reconcile_late_assignment()
        if result is None:
            if diag["kind"] == "denylisted":
                say("[colab] Colab blocked this request (outcome=5: account or VPS IP/IPv6 restricted). "
                    "Stop retrying; try Force IPv4 / proxy or open at https://colab.research.google.com/"
                    if lang == "en" else
                    "[colab] Colab 限制了本次申请（outcome=5：账号或当前 VPS 出口 IP/IPv6 受限）。"
                    "请暂停自动重试，尝试开启强制 IPv4/代理，或在 https://colab.research.google.com/ 网页选卡后连接。")
                return 1
            if code == 504:
                return 124
            if code in (502, 503):
                say(early_stop_line(gpu, lang, f"HTTP {code}", high_mem))
                if diag["kind"] == "fast_503":
                    say("[colab] Instant HTTP 503 on a VPS often means the VPS IP/IPv6 or region is restricted by Colab."
                        if lang == "en" else
                        "[colab] 请求被快速拒绝（HTTP 503）：若连 T4 也无法创建，通常是当前 VPS 机房 IP、IPv6 或所在地区受 Colab 限制。")
                say("[colab] Check active sessions first. You can also connect to a GPU started at https://colab.research.google.com/"
                    if lang == "en" else
                    "[colab] 先查运行中的会话。也可在 https://colab.research.google.com/ 选卡，再从控制台连接已有机器。")
                return 3
            if diag["kind"] == "tos":
                say("[colab] Open https://colab.research.google.com/ in a browser once to accept the Terms of Service."
                    if lang == "en" else
                    "[colab] 请先在浏览器打开 https://colab.research.google.com/ 同意 Colab 服务条款后再试。")
                return 1
            if diag["kind"] == "entitlement":
                say(f"[colab] Colab rejected {gpu} (HTTP 400: tier/quota unavailable). Try T4 or check your Colab plan."
                    if lang == "en" else
                    f"[colab] 当前账号无权申请 {gpu}（HTTP 400），请改试 T4 或核对 Colab 订阅权益。")
                return 1
            if diag["kind"] == "auth_or_region":
                say(f"[colab] Colab denied access (HTTP {code}). Check sign-in, Force IPv4/proxy or VPS region support."
                    if lang == "en" else
                    f"[colab] Colab 拒绝访问（HTTP {code}），请核对登录状态，或检查 VPS 所在地区/IPv6（建议开启强制 IPv4 或配置代理）。")
                return 1
            say(f"[colab] Colab declined the request (HTTP {code}). Check your account and GPU access."
                if lang == "en" else f"[colab] Colab 拒绝了申请（HTTP {code}），请核对账号和 GPU 使用权限。")
            return 1
    except Exception as exc:  # noqa: BLE001
        elapsed = time.monotonic() - started
        diag = diagnose_unexpected_exception(exc, elapsed=elapsed)
        record(diag)
        if diag["kind"] == "denylisted":
            say("[colab] Colab blocked this request (outcome=5: account or VPS IP/IPv6 restricted)."
                if lang == "en" else
                "[colab] Colab 限制了本次申请（outcome=5：账号或当前 VPS 出口 IP/IPv6 受限）。请暂停重试。")
            return 1
        if diag["kind"] == "outcome_rejected":
            say(early_stop_line(gpu, lang, f"outcome={diag['outcome']}", high_mem))
            say("[colab] Check active sessions first. You can also connect to a GPU started at https://colab.research.google.com/"
                if lang == "en" else
                "[colab] 先查运行中的会话。也可在 https://colab.research.google.com/ 选卡，再从控制台连接已有机器。")
            return 3
        # 超时等情况下服务端可能已经分配机器。不要重发请求或打印含令牌的异常。
        say("[colab] Allocation unconfirmed. Check colab sessions before retrying." if lang == "en" else
            "[colab] 未确认开机结果，请用 colab sessions 核对后再试。")
        return 1

    # 只登记服务端返回的准确地址。规格、连接信息以实际分配为准。
    status = attach(result.endpoint, session_name, lang, created=True, client=client)
    if status == 124:
        record({"kind": "timeout", "code": None, "outcome": None, "elapsed": round(time.monotonic() - started, 1)})
        return 124
    if status:
        record({"kind": "attach_failed", "code": None, "outcome": None, "elapsed": round(time.monotonic() - started, 1)})
        say("[colab] Colab may have started a VM. Check colab sessions." if lang == "en" else
            "[colab] Colab 可能已分配机器，请先用 colab sessions 检查。")
        return 1
    record({"kind": "ok", "code": 200, "outcome": 0, "elapsed": round(time.monotonic() - started, 1)})
    say("[colab] Session READY.")
    return 0


def create_public(gpu, session_name, high_mem, project, lang):
    """Legacy low-level alloc.py --project only. No implicit project lookup or API activation."""
    from colab_cli.common import state

    session = state.client.session
    runtime_id = "gc-" + uuid.uuid4().hex[:12]
    requested_shape = shape_for(gpu, high_mem)

    say(f"[colab] Creating session '{session_name}'...")
    operation = None
    try:
        operation = call(
            session,
            project,
            "POST",
            "runtimes",
            params={"runtimeId": runtime_id, "requestId": str(uuid.uuid4())},
            json={"runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": gpu, "shape": requested_shape}},
            timeout=60,
        )

        operation = wait_until_done(session, project, operation)
        if "error" in operation:
            reasons, message = operation_reasons(operation)
            delete_runtime(session, project, runtime_id)
            if "TOO_MANY_ACTIVE_RUNTIMES" in reasons:
                say(f"[colab] TOO_MANY_ACTIVE_RUNTIMES: too many active sessions for {gpu}.")
                return 1
            if "NO_RUNTIMES" in reasons or "TIMEOUT" in reasons or (
                not reasons and "context deadline exceeded" in message.lower()
            ):
                reason = "NO_RUNTIMES" if "NO_RUNTIMES" in reasons else "TIMEOUT"
                say(early_stop_line(gpu, lang, reason, high_mem))
                return 3
            say(f"[colab] Allocation failed for {gpu}: {', '.join(reasons)} {message[:300]}")
            return 1
        runtime = call(session, project, "GET", f"runtimes/{runtime_id}", timeout=30)
        connection = runtime.get("connectionInfo") or runtime.get("connection_info") or {}
        spec = runtime.get("runtimeSpec") or runtime.get("runtime_spec") or {}
        got = spec.get("accelerator") or gpu
        shape = spec.get("shape") or requested_shape
        register_session(session_name, got, shape == "SHAPE_HIGHMEM", connection)
        say(f"[colab] Session READY. {got} · {shape}")
        return 0
    except ApiError as exc:
        # 如果创建请求已被明确拒绝，Google 没有创建可清理的机器。
        if operation is not None or exc.status >= 500:
            delete_runtime(session, project, runtime_id)
        if exc.status in (502, 503, 504) or exc.reason in ("NO_RUNTIMES", "TIMEOUT"):
            detail = f"HTTP {exc.status} {exc.reason}".strip()
            say(early_stop_line(gpu, lang, detail, high_mem))
            return 3
        say(f"[colab] Allocation failed for {gpu}: HTTP {exc.status} {exc.reason}")
        return 1
    except Exception as exc:  # noqa: BLE001
        delete_runtime(session, project, runtime_id)
        say(f"[colab] Allocation failed for {gpu}: {type(exc).__name__}")
        return 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("new", "specs", "attach"))
    parser.add_argument("--endpoint", default="")
    parser.add_argument("--gpu", type=str.upper, choices=("T4", "L4", "A100", "G4", "H100"), default="T4")
    parser.add_argument("--session", default="")
    parser.add_argument("--high-mem", action="store_true")
    parser.add_argument("--project", help="Explicitly use a project for the optional Colab public API only")
    parser.add_argument("--lang", default=os.environ.get("UI_LANG", "zh"))
    args = parser.parse_args()
    if args.command == "attach":
        return attach(args.endpoint, args.session, args.lang)
    if args.command == "specs":
        if not args.project:
            parser.error("specs requires --project for the Colab public API")
        from colab_cli.common import state

        try:
            data = call(state.client.session, args.project, "GET", "runtimespecs", timeout=40)
        except ApiError as exc:
            say(f"[colab] Colab specs unavailable: HTTP {exc.status} {exc.reason}")
            return 2
        for spec in data.get("runtimeSpecs") or []:
            key = spec.get("key") or {}
            mark = "yes" if spec.get("eligible") else "no"
            print(f"{mark} {key.get('accelerator')} {key.get('shape')}")
        return 0
    if not args.session:
        say("[colab] Missing session name.")
        return 1
    if args.project:
        return create_public(args.gpu, args.session, args.high_mem, args.project, args.lang)
    return create_personal(args.gpu, args.session, args.high_mem, args.lang)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
