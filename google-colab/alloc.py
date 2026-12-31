#!/usr/bin/env python3
# 用 Colab CLI 登记已有会话，或用公开接口申请显卡。
# operations.wait 只等待当前操作。已经以 NO_RUNTIMES 结束的申请需要重新提交。
import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime

API = "https://colaboratory.googleapis.com/v1beta/"
CONFIG_PROJECT = os.path.expanduser("~/.config/google-colab/cloud-project")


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


def project_from_gcloud():
    try:
        out = subprocess.run(
            ["gcloud", "config", "get-value", "project"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    value = (out.stdout or "").strip()
    if not value or value == "(unset)":
        return ""
    return value


def resolve_project(explicit):
    for value in (explicit, os.environ.get("COLAB_CLOUD_PROJECT", ""), read_saved_project(), project_from_gcloud()):
        value = (value or "").strip()
        if value:
            return value
    return ""


def read_saved_project():
    try:
        with open(CONFIG_PROJECT, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def save_project(project):
    os.makedirs(os.path.dirname(CONFIG_PROJECT), exist_ok=True)
    with open(CONFIG_PROJECT, "w", encoding="utf-8") as handle:
        handle.write(project + "\n")
    os.chmod(CONFIG_PROJECT, 0o600)


def enable_api(project):
    try:
        result = subprocess.run(
            ["gcloud", "services", "enable", "colaboratory.googleapis.com", "--project", project],
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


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
    except Exception as exc:
        say(f"[colab] Could not remove runtime {runtime_id}: {exc}")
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
        expires_at = datetime.fromisoformat(expires.replace("Z", "+00:00"))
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
        except Exception:
            assignments = []
        for assignment in assignments:
            proxy = assignment.runtime_proxy_info
            if proxy and (proxy.url or "").rstrip("/") == target and assignment.endpoint:
                return assignment.endpoint
        time.sleep(2)
    return ""


def attach(endpoint, name, lang):
    """Register one listed runtime locally. Never allocate or delete a VM."""

    def fail(zh, en):
        print("[colab] " + (en if lang == "en" else zh), file=sys.stderr)
        return 1

    if not endpoint or not name or name == "?":
        return fail("缺少会话地址或名称。", "Missing endpoint or session name.")
    try:
        from colab_cli.common import state
        from colab_cli.state import SessionState

        # 使用与 colab sessions 相同的 API。按完整地址匹配，不能按显示顺序或卡型猜测。
        mode = os.environ.get("COLAB_CLI_PUBLIC_API", "").strip().lower()
        if mode:
            state.use_public_api = mode in ("1", "true", "yes", "on")
        assignment = next((a for a in state.client.list_assignments() if a.endpoint == endpoint), None)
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
            if name in sessions or any(s.endpoint == endpoint for s in sessions.values()):
                return fail(
                    "本机会话列表已变化，请用 colab sessions 核对后重试。",
                    "The local session list changed. Check colab sessions and retry.",
                )
            sessions[name] = session
            store._save_raw(handle, sessions)
        return 0
    except Exception:  # noqa: BLE001
        # SDK 异常可能包含整条响应，不能把代理令牌写入日志。
        return fail(
            "无法登记已有会话，请检查 colab sessions、CLI 版本和本机配置目录权限。",
            "Could not register the VM. Check colab sessions, CLI version and local config permissions.",
        )


def explain_setup(project, lang):
    if lang == "en":
        say("[colab] T4 is the only GPU the old allocation interface can open.")
        say("[colab] L4, A100, G4 and H100 use the Colab public API, which needs a Google Cloud project.")
        if project:
            say("[colab] Enable it once, then run this again:")
            say(f"  gcloud services enable colaboratory.googleapis.com --project {project}")
            say(f"  https://console.developers.google.com/apis/api/colaboratory.googleapis.com/overview?project={project}")
        else:
            say("[colab] Set the project, enable the API, then run this again:")
            say("  gcloud config set project YOUR_PROJECT")
            say("  gcloud services enable colaboratory.googleapis.com")
            say("  Or export COLAB_CLOUD_PROJECT=YOUR_PROJECT")
    else:
        say("[colab] 旧的申请接口只能开出 T4。L4、A100、G4、H100 要走 Colab 公开接口。")
        say("[colab] 公开接口用本机已有的 colab 登录，另外需要一个 Google Cloud 项目。")
        if project:
            say("[colab] 先执行下面这一条，再重新运行本脚本：")
            say(f"  gcloud services enable colaboratory.googleapis.com --project {project}")
            say(f"  https://console.developers.google.com/apis/api/colaboratory.googleapis.com/overview?project={project}")
        else:
            say("[colab] 先指定项目并打开接口，再重新运行本脚本：")
            say("  gcloud config set project 你的项目")
            say("  gcloud services enable colaboratory.googleapis.com")
            say("  也可以 export COLAB_CLOUD_PROJECT=你的项目")


def create(gpu, session_name, high_mem, project, lang):
    from colab_cli.common import state

    session = state.client.session
    runtime_id = "gc-" + uuid.uuid4().hex[:12]
    requested_shape = shape_for(gpu, high_mem)

    def submit():
        return call(
            session,
            project,
            "POST",
            "runtimes",
            params={"runtimeId": runtime_id, "requestId": str(uuid.uuid4())},
            json={"runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": gpu, "shape": requested_shape}},
            timeout=60,
        )

    say(f"[colab] Creating session '{session_name}'...")
    operation = None
    try:
        try:
            operation = submit()
        except ApiError as exc:
            disabled = (
                exc.reason in ("SERVICE_DISABLED", "SERVICE_NOT_ENABLED")
                or "has not been used" in str(exc)
                or "Enable it by visiting" in str(exc)
            )
            if exc.status == 403 and disabled:
                if not enable_api(project):
                    explain_setup(project, lang)
                    return 2
                time.sleep(3)
                operation = submit()
            else:
                raise
        save_project(project)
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
        say(f"[colab] Allocation failed for {gpu}: HTTP {exc.status} {exc.reason} {exc}")
        return 1
    except Exception as exc:
        delete_runtime(session, project, runtime_id)
        say(f"[colab] Allocation failed for {gpu}: {exc}")
        return 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("new", "specs", "attach"))
    parser.add_argument("--endpoint", default="")
    parser.add_argument("--gpu", default="T4")
    parser.add_argument("--session", default="")
    parser.add_argument("--high-mem", action="store_true")
    parser.add_argument("--project", default="")
    parser.add_argument("--lang", default=os.environ.get("UI_LANG", "zh"))
    args = parser.parse_args()
    if args.command == "attach":
        return attach(args.endpoint, args.session, args.lang)
    project = resolve_project(args.project)
    if not project:
        explain_setup("", args.lang)
        return 2
    if args.command == "specs":
        from colab_cli.common import state

        try:
            data = call(state.client.session, project, "GET", "runtimespecs", timeout=40)
        except ApiError as exc:
            if exc.status == 403 and enable_api(project):
                time.sleep(3)
                data = call(state.client.session, project, "GET", "runtimespecs", timeout=40)
            else:
                explain_setup(project, args.lang)
                return 2
        save_project(project)
        for spec in data.get("runtimeSpecs") or []:
            key = spec.get("key") or {}
            mark = "yes" if spec.get("eligible") else "no"
            print(f"{mark} {key.get('accelerator')} {key.get('shape')}")
        return 0
    if not args.session:
        say("[colab] Missing session name.")
        return 1
    return create(args.gpu.upper(), args.session, args.high_mem, project, args.lang)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
