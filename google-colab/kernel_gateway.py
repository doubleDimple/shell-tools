"""在本地借用 Colab CLI 的连接运行网关，确认后只关闭客户端。"""

import argparse
import logging
import os
import sys
import time
from textwrap import dedent


class GatewayError(Exception):
    pass


class Ready(Exception):
    """结束本地的流式等待，远端单元仍在执行。"""


def kernel_states(session):
    import requests

    # colab status 的 IDLE/BUSY 来自本机记录，不能用于判断断开后的执行状态。
    response = requests.get(
        session.url.rstrip("/") + "/api/kernels",
        headers={"X-Colab-Client-Agent": "colab-cli", "X-Colab-Runtime-Proxy-Token": session.token},
        allow_redirects=False,
        timeout=int(os.environ.get("REQUEST_TIMEOUT", "60")),
    )
    response.raise_for_status()
    return {kernel["id"]: kernel["execution_state"] for kernel in response.json()}


def kernel_code(args):
    command = ["--lang", args.lang, "--telegram", "--foreground", "--gateway-stage", "background"]
    if args.profile:
        command.extend(("--profile", args.profile))
    if args.drive:
        command.append("--drive")

    # 只把启动回执转给 Jupyter。子进程的 stdout 在不同版本的内核中不一定自动转发。
    # 如果内核检查后有其他任务抢先执行，过期请求不能在稍后替换正在使用的网关。
    return dedent(f"""\
        import os, subprocess, time
        if time.time() > {time.time() + 60!r}:
            raise TimeoutError("Gateway start request expired")
        log_path = os.path.expanduser('~/.hermes/logs/colab-kernel.log')
        os.makedirs(os.path.dirname(log_path), mode=0o700, exist_ok=True)
        with open(log_path, 'a', opener=lambda p, flags: os.open(p, flags, 0o600)) as errors, subprocess.Popen(
            ['bash', os.path.expanduser('~/.config/google-colab/agent/hermes.sh'), *{command!r}],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, text=True
        ) as gateway:
            for line in gateway.stdout:
                if line.strip() == 'COLAB_GATEWAY_READY':
                    print('COLAB_GATEWAY_READY', flush=True)
            if gateway.wait():
                raise RuntimeError("Check ~/.hermes/logs/colab-gateway.log")
        """)


def on_output(output):
    if output.get("output_type") == "stream" and output.get("text", "").strip() == "COLAB_GATEWAY_READY":
        raise Ready


def execute(args, state, runtime_cls):
    def tr(zh, en):
        return en if args.lang == "en" else zh

    session = state.get_session(args.session)
    kernels = kernel_states(session)
    kernel_id = session.kernel_id if session.kernel_id in kernels else None
    # 只给显式换模型的 SSH 准备阶段返回内核 ID。远端还要核对进程树和机器人身份。
    if args.check and args.switch_model and kernel_id and kernels[kernel_id] == "busy":
        print(kernel_id)
        return
    if (kernel_id and kernels[kernel_id] != "idle") or (not kernel_id and "busy" in kernels.values()):
        raise GatewayError(
            tr(
                "内核仍在执行任务，未重复提交。若要更新机器人，先在 SSH 中运行 hermes -p default gateway stop。",
                "Kernel busy. Nothing submitted. To update the bot, first run hermes -p default gateway stop over SSH.",
            )
        )
    if args.check:
        return

    def remember_kernel(kid):
        # 首次启动与 colab exec 共用本机会话，后续命令才能识别被占用的内核。
        current = state.store.get(args.session)
        if not current or current.endpoint != session.endpoint:
            raise GatewayError(tr("会话已变化，请检查 colab sessions。", "Session changed. Check colab sessions."))
        current.kernel_id = kid
        current.session_id = None
        state.store.add(current)

    runtime = runtime_cls(session.url, session.token, kernel_id=kernel_id, on_kernel_started=remember_kernel)
    print(tr("等待内核启动 Telegram 网关…", "Waiting for the kernel to start Telegram…"), flush=True)
    try:
        # ColabRuntime 懒连接。先握手，再生成带 60 秒有效期的启动请求。
        _ = runtime.kernel_client
        # ColabRuntime 会按执行请求 ID 过滤输出，收到这个任务的回执才可断开。
        runtime.execute_code(kernel_code(args), output_hook=on_output, timeout=120)
    except Ready:
        pass
    else:
        raise GatewayError(
            tr(
                "内核任务提前结束，未确认 Telegram 连接。请检查 ~/.hermes/logs/colab-kernel.log。",
                "Kernel job ended before Telegram was ready. Check ~/.hermes/logs/colab-kernel.log.",
            )
        )
    finally:
        runtime.stop(shutdown_kernel=False)

    time.sleep(2)
    if kernel_states(session).get(runtime.kernel_id) != "busy":
        raise GatewayError(
            tr(
                "断开后未检测到内核继续执行。请检查网关日志及 colab sessions。",
                "Kernel not running after disconnect. Check the gateway log and colab sessions.",
            )
        )
    print(
        tr(
            "Telegram 已连接，断开本地连接后内核仍在执行。可以关闭 Mac。私聊 /uptime 查看运行状态。",
            "Telegram connected. The kernel is still running after disconnect. You can close your Mac. DM /uptime for status.",
        )
    )
    print(
        tr(
            "停止网关请在 SSH 中运行 hermes -p default gateway stop。停止网关后 GPU 仍会消耗 Colab 额度。",
            "Run hermes -p default gateway stop over SSH to stop the gateway. The GPU still uses Colab compute units.",
        )
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--lang", choices=("zh", "en"), default="zh")
    parser.add_argument("--drive", action="store_true")
    parser.add_argument("--profile")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--switch-model", action="store_true")
    args = parser.parse_args()
    try:
        from colab_cli.common import state
        from colab_cli.runtime import ColabRuntime

        mode = os.getenv("COLAB_CLI_PUBLIC_API", "").strip().lower()
        if mode:
            state.use_public_api = mode in ("1", "true", "yes", "on")
        execute(args, state, ColabRuntime)
    except GatewayError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    # 第三方异常可能包含请求 URL 和令牌，命令行边界只输出异常类型。
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001
        if args.lang == "en":
            message = (
                "Could not confirm kernel status. Check the Colab CLI, colab sessions and /uptime before retrying."
            )
        else:
            message = "无法确认内核状态。请检查 Colab CLI、colab sessions 和私聊 /uptime，再决定是否重试。"
        print(f"[ERROR] {message} ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    sys.exit(main())
