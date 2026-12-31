#!/usr/bin/env python3
# 用 Colab 公开接口申请显卡。
# 网页上的「连接」走 colab.clients6.google.com 的 CreateAssignment，能多等一会儿。
# 命令行的 OAuth 客户端调不了那条接口。这里能用的是 colaboratory.googleapis.com，
# 它经常在大约 30 秒后以 NO_RUNTIMES 结束。旧的 /tun/m/assign 对大卡同样大约 30 秒返回 HTTP 503。
import argparse
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

API = "https://colaboratory.googleapis.com/v1beta/"
CONFIG_PROJECT = os.path.expanduser("~/.config/google-colab/cloud-project")


def say(text):
    print(text, flush=True)


def early_stop_line(gpu, lang, detail):
    if lang == "en":
        return (
            f"[colab] The command-line request for {gpu} was cut off ({detail}). "
            "The website waits on another interface this login cannot call, "
            "so a machine can still open there."
        )
    return (
        f"[colab] 申请 {gpu} 时，命令行接口被 Google 提前中断（{detail}）。"
        "网页排队用的是另一条接口，这个登录身份进不去，所以网页能开出来时，这里仍会申请不到。"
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


def explain_setup(project, lang):
    if lang == "en":
        say("[colab] T4 is the only GPU the old allocation interface can open.")
        say("[colab] L4, A100, G4 and H100 use the Colab public API, which needs a Google Cloud project.")
        if project:
            say(f"[colab] Enable it once, then run this again:")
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
    say(f"[colab] Creating session '{session_name}'...")
    try:
        try:
            operation = call(
                session,
                project,
                "POST",
                "runtimes",
                params={"runtimeId": runtime_id, "requestId": str(uuid.uuid4())},
                json={
                    "runtimeSpec": {
                        "variant": "VARIANT_GPU",
                        "accelerator": gpu,
                        "shape": shape_for(gpu, high_mem),
                    }
                },
                timeout=60,
            )
        except ApiError as exc:
            disabled = exc.reason in ("SERVICE_DISABLED", "SERVICE_NOT_ENABLED") or "has not been used" in str(exc) or "Enable it by visiting" in str(exc)
            if exc.status == 403 and disabled:
                if enable_api(project):
                    time.sleep(3)
                    operation = call(
                        session,
                        project,
                        "POST",
                        "runtimes",
                        params={"runtimeId": runtime_id, "requestId": str(uuid.uuid4())},
                        json={
                            "runtimeSpec": {
                                "variant": "VARIANT_GPU",
                                "accelerator": gpu,
                                "shape": shape_for(gpu, high_mem),
                            }
                        },
                        timeout=60,
                    )
                else:
                    explain_setup(project, lang)
                    return 2
            elif exc.status == 403:
                explain_setup(project, lang)
                return 2
            else:
                raise
        save_project(project)
        operation = wait_until_done(session, project, operation)
        if "error" in operation:
            reasons, message = operation_reasons(operation)
            delete_runtime(session, project, runtime_id)
            if "NO_RUNTIMES" in reasons or "resource_exhausted" in message:
                say(early_stop_line(gpu, lang, "NO_RUNTIMES"))
                return 3
            if "TOO_MANY" in " ".join(reasons) or "precondition" in message.lower():
                say(
                    f"[colab] Allocation refused (precondition failed) while allocating {gpu}. "
                    "Too many active sessions, or a temporary limit."
                )
                return 1
            say(f"[colab] Allocation failed for {gpu}: {', '.join(reasons) or message[:300]}")
            return 1
        runtime = call(session, project, "GET", f"runtimes/{runtime_id}", timeout=30)
        connection = runtime.get("connectionInfo") or runtime.get("connection_info") or {}
        register_session(session_name, gpu, high_mem, connection)
        got = ((runtime.get("runtimeSpec") or {}).get("accelerator")) or gpu
        if got != gpu:
            say(f"[colab] Session READY. Requested {gpu}, Google assigned {got}.")
        else:
            say(f"[colab] Session READY. {got}")
        return 0
    except ApiError as exc:
        delete_runtime(session, project, runtime_id)
        if exc.status in (502, 503, 504) or exc.reason in ("NO_RUNTIMES", "TIMEOUT"):
            say(early_stop_line(gpu, lang, f"HTTP {exc.status or 503}"))
            return 3
        say(f"[colab] Allocation failed for {gpu}: {exc}")
        return 1
    except Exception as exc:
        delete_runtime(session, project, runtime_id)
        say(f"[colab] Allocation failed for {gpu}: {exc}")
        return 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("new", "specs"))
    parser.add_argument("--gpu", default="T4")
    parser.add_argument("--session", default="")
    parser.add_argument("--high-mem", action="store_true")
    parser.add_argument("--project", default="")
    parser.add_argument("--lang", default=os.environ.get("UI_LANG", "zh"))
    args = parser.parse_args()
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
