#!/usr/bin/env python3
"""
自动发布 CocoaPods 官方 Trunk 的命令行脚本。

默认流程：
1. 查找并选择 podspec
2. 读取 podspec 中的版本号
3. 校验 CocoaPods / Git / Trunk 登录状态
4. 检查 Git tag 状态
5. 正式发布时创建并推送缺失的 tag
6. 执行 pod spec lint，然后执行 pod trunk push
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional


class ReleaseError(Exception):
    """发布流程中的可预期错误。"""


VALIDATION_WARNING_PATTERNS = (
    re.compile(r"spec did not pass validation", re.IGNORECASE),
    re.compile(r"\b\d+\s+warnings?\b", re.IGNORECASE),
    re.compile(r"`?--allow-warnings`?", re.IGNORECASE),
)


class CommandRunner:
    """统一执行子命令，并在 verbose 模式下输出详细日志。"""

    def __init__(self, verbose: bool = False) -> None:
        self.verbose = verbose
        self.command_log: List[str] = []

    def run(
        self,
        args: Iterable[str],
        *,
        cwd: Optional[Path] = None,
        check: bool = True,
        stage: str,
    ) -> subprocess.CompletedProcess[str]:
        cmd = list(args)
        command_text = format_command(cmd)
        self.command_log.append(command_text)
        print_info(f"[{stage}] 执行命令: {command_text}")

        completed = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            check=False,
        )

        if self.verbose:
            print_command_output(completed)

        if check and completed.returncode != 0:
            raise ReleaseError(build_command_error(stage, command_text, completed))

        return completed


def format_command(args: Iterable[str]) -> str:
    parts = []
    for part in args:
        if re.search(r"\s", part):
            parts.append(f'"{part}"')
        else:
            parts.append(part)
    return " ".join(parts)


def build_command_error(
    stage: str,
    command_text: str,
    completed: subprocess.CompletedProcess[str],
) -> str:
    lines = [
        f"[{stage}] 命令执行失败",
        f"命令: {command_text}",
        f"退出码: {completed.returncode}",
    ]
    if completed.stdout.strip():
        lines.append("标准输出:")
        lines.append(completed.stdout.rstrip())
    if completed.stderr.strip():
        lines.append("标准错误:")
        lines.append(completed.stderr.rstrip())
    return "\n".join(lines)


def print_info(message: str) -> None:
    print(f"[INFO] {message}")


def print_success(message: str) -> None:
    print(f"[OK] {message}")


def print_warning(message: str) -> None:
    print(f"[WARN] {message}")


def print_error(message: str) -> None:
    print(f"[ERROR] {message}", file=sys.stderr)


def contains_allow_warnings_hint(completed: subprocess.CompletedProcess[str]) -> bool:
    output = "\n".join([completed.stdout, completed.stderr])
    return all(pattern.search(output) for pattern in VALIDATION_WARNING_PATTERNS)


def print_command_output(
    completed: subprocess.CompletedProcess[str],
    *,
    stderr_to_stdout: bool = False,
) -> None:
    if completed.stdout.strip():
        print_info("标准输出:")
        print(completed.stdout.rstrip())
    if completed.stderr.strip():
        print_info("标准错误:")
        if stderr_to_stdout:
            print(completed.stderr.rstrip())
        else:
            print(completed.stderr.rstrip(), file=sys.stderr)


def confirm_allow_warnings(
    stage: str,
    completed: subprocess.CompletedProcess[str],
) -> bool:
    print_warning(
        f"[{stage}] 检测到 pod 校验失败，但失败原因里包含 warning，可选择使用 `--allow-warnings` 继续。"
    )
    print_command_output(completed, stderr_to_stdout=True)
    print("回复 y 使用 `--allow-warnings` 继续执行，回复 n 结束。[y/N]: ", end="", flush=True)

    try:
        answer = input().strip().lower()
    except EOFError as exc:
        raise ReleaseError(
            f"[{stage}] 当前环境无法交互确认，已停止执行。"
            "如果你要忽略 warning，请重新运行并在交互式终端中确认。"
        ) from exc
    except KeyboardInterrupt as exc:
        raise ReleaseError(f"[{stage}] 用户取消了 `--allow-warnings` 确认。") from exc

    return answer in {"y", "yes"}


def run_pod_command_with_optional_allow_warnings(
    runner: CommandRunner,
    base_command: List[str],
    *,
    cwd: Path,
    stage: str,
    allow_warnings: bool = False,
) -> bool:
    command = list(base_command)
    if allow_warnings:
        command.append("--allow-warnings")

    result = runner.run(command, cwd=cwd, check=False, stage=stage)
    if result.returncode == 0:
        return allow_warnings

    if allow_warnings is False and contains_allow_warnings_hint(result):
        if confirm_allow_warnings(stage, result):
            retry_command = list(base_command)
            retry_command.append("--allow-warnings")
            runner.run(retry_command, cwd=cwd, stage=f"{stage}（允许 warning 重试）")
            return True
        raise ReleaseError(
            f"[{stage}] 用户选择不使用 `--allow-warnings`，发布流程已停止。\n"
            f"{build_command_error(stage, format_command(command), result)}"
        )

    raise ReleaseError(build_command_error(stage, format_command(command), result))


def find_podspecs(search_dir: Path) -> List[Path]:
    podspecs = sorted(
        path for path in search_dir.iterdir() if path.is_file() and path.suffix == ".podspec"
    )
    return podspecs


def select_podspec(podspecs: List[Path]) -> Path:
    if not podspecs:
        raise ReleaseError("当前目录下未找到任何 .podspec 文件。")

    if len(podspecs) == 1:
        podspec = podspecs[0]
        print_success(f"自动识别到 podspec: {podspec.name}")
        return podspec

    print_info("检测到多个 podspec，请选择要发布的目标：")
    for index, podspec in enumerate(podspecs, start=1):
        print(f"  {index}. {podspec.name}")

    while True:
        try:
            choice = input("请输入编号并回车: ").strip()
        except KeyboardInterrupt as exc:
            raise ReleaseError("用户取消了 podspec 选择。") from exc

        if not choice.isdigit():
            print_warning("请输入有效的数字编号。")
            continue

        selected_index = int(choice)
        if 1 <= selected_index <= len(podspecs):
            podspec = podspecs[selected_index - 1]
            print_success(f"已选择 podspec: {podspec.name}")
            return podspec

        print_warning("编号超出范围，请重新输入。")


def resolve_podspec(explicit_path: Optional[str], working_dir: Path) -> Path:
    if explicit_path:
        podspec = Path(explicit_path).expanduser()
        if not podspec.is_absolute():
            podspec = (working_dir / podspec).resolve()
        else:
            podspec = podspec.resolve()

        if not podspec.exists():
            raise ReleaseError(f"指定的 podspec 不存在: {podspec}")
        if podspec.suffix != ".podspec":
            raise ReleaseError(f"指定文件不是 .podspec: {podspec}")
        if not podspec.is_file():
            raise ReleaseError(f"指定的 podspec 不是普通文件: {podspec}")

        print_success(f"使用命令行指定的 podspec: {podspec}")
        return podspec

    return select_podspec(find_podspecs(working_dir))


def read_version_from_podspec(podspec_path: Path) -> str:
    content = podspec_path.read_text(encoding="utf-8")
    patterns = [
        r"(?m)^\s*(?:s|spec)\.version\s*=\s*['\"]([^'\"]+)['\"]",
        r"(?m)^\s*\w+\.version\s*=\s*['\"]([^'\"]+)['\"]",
    ]
    for pattern in patterns:
        match = re.search(pattern, content)
        if match:
            version = match.group(1).strip()
            if version:
                print_success(f"读取到版本号: {version}")
                return version
    raise ReleaseError(
        f"无法从 podspec 中解析版本号，请确认文件包含类似 `s.version = '1.2.3'` 的配置: {podspec_path}"
    )


def ensure_command_available(command: str, runner: CommandRunner, working_dir: Path) -> None:
    runner.run([command, "--version"], cwd=working_dir, stage=f"检查 {command} 命令")
    print_success(f"已确认 `{command}` 命令可用。")


def ensure_git_repository(runner: CommandRunner, repo_dir: Path) -> None:
    result = runner.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=repo_dir,
        stage="检查 Git 仓库",
    )
    if result.stdout.strip() != "true":
        raise ReleaseError("当前目录不在 Git 仓库中，无法继续发布。")
    print_success("已确认当前目录位于 Git 仓库中。")


def ensure_git_clean_and_synced(runner: CommandRunner, repo_dir: Path) -> str:
    ensure_git_repository(runner, repo_dir)

    status = runner.run(
        ["git", "status", "--porcelain"],
        cwd=repo_dir,
        stage="检查工作区状态",
    )
    if status.stdout.strip():
        raise ReleaseError(
            "Git 工作区存在未提交变更，请先提交或清理后再发布。\n"
            f"未提交内容:\n{status.stdout.rstrip()}"
        )
    print_success("Git 工作区干净，没有未提交变更。")

    branch = runner.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_dir,
        stage="读取当前分支",
    ).stdout.strip()
    if branch == "HEAD":
        raise ReleaseError("当前处于 detached HEAD 状态，请切换到正常分支后再发布。")

    upstream_result = runner.run(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        cwd=repo_dir,
        check=False,
        stage="检查上游分支",
    )
    if upstream_result.returncode != 0:
        raise ReleaseError(
            f"当前分支 `{branch}` 未配置上游分支，请先设置 upstream 后再发布。"
        )
    upstream = upstream_result.stdout.strip()
    if not upstream:
        raise ReleaseError(f"无法识别分支 `{branch}` 的上游分支。")

    remote = upstream.split("/", 1)[0]
    print_success(f"当前分支: {branch}，上游分支: {upstream}")

    runner.run(
        ["git", "fetch", remote, "--tags", "--prune"],
        cwd=repo_dir,
        stage="同步远端信息",
    )

    divergence = runner.run(
        ["git", "rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
        cwd=repo_dir,
        stage="检查与远端分支差异",
    ).stdout.strip()
    parts = divergence.split()
    if len(parts) != 2:
        raise ReleaseError(f"无法解析 Git 分支差异结果: {divergence}")

    ahead = int(parts[0])
    behind = int(parts[1])
    if ahead > 0 or behind > 0:
        raise ReleaseError(
            f"当前分支与远端未同步，无法发布。ahead={ahead}, behind={behind}，请先同步后重试。"
        )
    print_success("当前分支与远端已同步，没有未推送或未拉取的提交。")
    return remote


def ensure_trunk_logged_in(runner: CommandRunner, working_dir: Path) -> None:
    result = runner.run(
        ["pod", "trunk", "me"],
        cwd=working_dir,
        check=False,
        stage="检查 CocoaPods Trunk 登录",
    )
    if result.returncode != 0:
        hint = (
            "未检测到有效的 CocoaPods Trunk 登录状态。\n"
            "请先执行类似下面的命令完成登录，并在邮箱中确认后重试：\n"
            "pod trunk register <你的邮箱> '<你的姓名>' --description='<设备描述>'"
        )
        if result.stderr.strip():
            hint += f"\n\n原始错误:\n{result.stderr.rstrip()}"
        raise ReleaseError(hint)
    print_success("已确认 CocoaPods Trunk 登录状态正常。")


def lint_podspec(
    runner: CommandRunner,
    podspec_path: Path,
    repo_dir: Path,
    allow_warnings: bool = False,
) -> bool:
    command = ["pod", "spec", "lint", str(podspec_path)]
    if runner.verbose:
        command.append("--verbose")
    allow_warnings = run_pod_command_with_optional_allow_warnings(
        runner,
        command,
        cwd=repo_dir,
        stage="执行 pod spec lint",
        allow_warnings=allow_warnings,
    )
    print_success("`pod spec lint` 校验通过。")
    return allow_warnings


def tag_exists(
    runner: CommandRunner,
    version: str,
    remote: str,
    repo_dir: Path,
) -> bool:
    local_result = runner.run(
        ["git", "tag", "--list", version],
        cwd=repo_dir,
        stage="检查本地 Git tag",
    )
    if local_result.stdout.strip():
        print_warning(f"Git tag `{version}` 已在本地存在，将跳过创建和推送 tag。")
        return True

    remote_ref = f"refs/tags/{version}"
    remote_result = runner.run(
        ["git", "ls-remote", "--exit-code", "--tags", remote, remote_ref],
        cwd=repo_dir,
        check=False,
        stage="检查远端 Git tag",
    )
    if remote_result.returncode == 0:
        print_warning(f"Git tag `{version}` 已在远端 `{remote}` 存在，将跳过创建和推送 tag。")
        return True
    if remote_result.returncode != 2:
        raise ReleaseError(
            build_command_error(
                "检查远端 Git tag",
                format_command(["git", "ls-remote", "--exit-code", "--tags", remote, remote_ref]),
                remote_result,
            )
        )

    print_success(f"确认 Git tag `{version}` 在本地和远端均不存在。")
    return False


def create_and_push_tag(
    runner: CommandRunner,
    version: str,
    remote: str,
    repo_dir: Path,
) -> None:
    runner.run(["git", "tag", version], cwd=repo_dir, stage="创建 Git tag")
    print_success(f"已创建 Git tag: {version}")

    runner.run(
        ["git", "push", remote, version],
        cwd=repo_dir,
        stage="推送 Git tag",
    )
    print_success(f"已推送 Git tag 到远端 `{remote}`: {version}")


def push_to_trunk(
    runner: CommandRunner,
    podspec_path: Path,
    repo_dir: Path,
    allow_warnings: bool = False,
) -> bool:
    command = ["pod", "trunk", "push", str(podspec_path)]
    if runner.verbose:
        command.append("--verbose")
    allow_warnings = run_pod_command_with_optional_allow_warnings(
        runner,
        command,
        cwd=repo_dir,
        stage="发布到 CocoaPods Trunk",
        allow_warnings=allow_warnings,
    )
    print_success("`pod trunk push` 执行成功。")
    return allow_warnings


def print_summary(
    *,
    podspec_path: Path,
    version: str,
    dry_run: bool,
    command_log: List[str],
) -> None:
    print()
    print("========== 发布摘要 ==========")
    print(f"Podspec: {podspec_path}")
    print(f"版本号: {version}")
    print(f"模式: {'dry-run 预演' if dry_run else '正式发布'}")
    print("已执行命令:")
    for command in command_log:
        print(f"  - {command}")
    print("==============================")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="自动执行 CocoaPods 官方 Trunk 发布流程。"
    )
    parser.add_argument(
        "--podspec",
        help="指定要发布的 .podspec 文件路径；不传时会在当前目录自动查找。",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行环境检查和 tag 状态检查，不创建 tag、不 lint、不发布。",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出更详细的命令执行日志。",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    working_dir = Path.cwd()
    runner = CommandRunner(verbose=args.verbose)
    tag_created = False
    allow_warnings = False

    try:
        podspec_path = resolve_podspec(args.podspec, working_dir)
        repo_dir = podspec_path.parent

        print_info(f"工作目录: {working_dir}")
        print_info(f"发布目录: {repo_dir}")

        version = read_version_from_podspec(podspec_path)
        ensure_command_available("git", runner, working_dir)
        ensure_command_available("pod", runner, working_dir)
        remote = ensure_git_clean_and_synced(runner, repo_dir)
        ensure_trunk_logged_in(runner, working_dir)
        existing_tag = tag_exists(runner, version, remote, repo_dir)

        if args.dry_run:
            print_success("dry-run 检查完成，环境、仓库、登录和 tag 状态均已检查通过。")
            print_summary(
                podspec_path=podspec_path,
                version=version,
                dry_run=True,
                command_log=runner.command_log,
            )
            return 0

        if existing_tag:
            print_warning(f"跳过 Git tag `{version}` 的创建和推送。")
        else:
            create_and_push_tag(runner, version, remote, repo_dir)
            tag_created = True

        allow_warnings = lint_podspec(
            runner,
            podspec_path,
            repo_dir,
            allow_warnings=allow_warnings,
        )
        allow_warnings = push_to_trunk(
            runner,
            podspec_path,
            repo_dir,
            allow_warnings=allow_warnings,
        )

        print_success("CocoaPods 发布流程已完成。")
        print_summary(
            podspec_path=podspec_path,
            version=version,
            dry_run=False,
            command_log=runner.command_log,
        )
        return 0
    except ReleaseError as exc:
        print_error(str(exc))
        if tag_created:
            print_warning(
                "Git tag 已经创建并可能已推送；如果你需要回滚，请手动检查本地和远端 tag 状态。"
            )
        return 1
    except KeyboardInterrupt:
        print_error("用户中断了发布流程。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
