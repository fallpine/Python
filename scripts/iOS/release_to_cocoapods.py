#!/usr/bin/env python3
"""安全地校验并发布 podspec 到 CocoaPods Trunk。"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, TextIO


class ReleaseError(Exception):
    """发布流程中的可预期错误。"""


VALIDATION_WARNING_PATTERNS = (
    re.compile(r"spec did not pass validation", re.IGNORECASE),
    re.compile(r"\b\d+\s+warnings?\b", re.IGNORECASE),
    re.compile(r"`?--allow-warnings`?", re.IGNORECASE),
)

TRUNK_VERSION_PATTERN = re.compile(r"^\s*-\s+(\S+)\s+\(", re.MULTILINE)
TRUNK_NOT_FOUND_PATTERNS = (
    re.compile(r"unable to find a pod", re.IGNORECASE),
    re.compile(r"no pod (?:was )?found", re.IGNORECASE),
    re.compile(r"pod not found", re.IGNORECASE),
)


@dataclass(frozen=True)
class PodspecMetadata:
    """CocoaPods 解析后的发布信息。"""

    name: str
    version: str
    tag: str


@dataclass(frozen=True)
class RepositoryInfo:
    """当前 Git 仓库的发布上下文。"""

    branch: str
    upstream: str
    remote: str
    head_commit: str


@dataclass(frozen=True)
class TagState:
    """目标 tag 在本地和远端解析到的提交。"""

    local_commit: Optional[str]
    remote_commit: Optional[str]


class CommandRunner:
    """执行子命令，并在 verbose 模式下实时转发输出。"""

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
        command = list(args)
        command_text = format_command(command)
        self.command_log.append(command_text)
        print_info(f"[{stage}] 执行命令: {command_text}")
        try:
            if self.verbose:
                completed = self._run_streaming(command=command, cwd=cwd)
            else:
                completed = subprocess.run(
                    command,
                    cwd=str(cwd) if cwd else None,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
        except OSError as exc:
            raise ReleaseError(f"[{stage}] 无法启动命令 `{command[0]}`: {exc}") from exc

        if check and completed.returncode != 0:
            raise ReleaseError(build_command_error(stage, command_text, completed))
        return completed

    def _run_streaming(
        self,
        *,
        command: List[str],
        cwd: Optional[Path],
    ) -> subprocess.CompletedProcess[str]:
        process = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        stdout_lines: List[str] = []
        stderr_lines: List[str] = []
        threads = [
            threading.Thread(
                target=stream_output,
                kwargs={"source": process.stdout, "destination": sys.stdout, "collected": stdout_lines},
                daemon=True,
            ),
            threading.Thread(
                target=stream_output,
                kwargs={"source": process.stderr, "destination": sys.stderr, "collected": stderr_lines},
                daemon=True,
            ),
        ]
        for thread in threads:
            thread.start()
        try:
            return_code = process.wait()
        except KeyboardInterrupt:
            process.terminate()
            process.wait()
            raise
        finally:
            for thread in threads:
                thread.join()
        return subprocess.CompletedProcess(
            command,
            return_code,
            stdout="".join(stdout_lines),
            stderr="".join(stderr_lines),
        )


def stream_output(
    *,
    source: Optional[TextIO],
    destination: TextIO,
    collected: List[str],
) -> None:
    if source is None:
        return
    try:
        for line in iter(source.readline, ""):
            collected.append(line)
            print(line, end="", file=destination, flush=True)
    finally:
        source.close()


def format_command(args: Iterable[str]) -> str:
    return shlex.join(args)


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
        lines.extend(["标准输出:", completed.stdout.rstrip()])
    if completed.stderr.strip():
        lines.extend(["标准错误:", completed.stderr.rstrip()])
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


def print_command_output(completed: subprocess.CompletedProcess[str]) -> None:
    if completed.stdout.strip():
        print_info("标准输出:")
        print(completed.stdout.rstrip())
    if completed.stderr.strip():
        print_info("标准错误:")
        print(completed.stderr.rstrip())


def confirm_input(
    *,
    prompt: str,
    cancelled_message: str,
    non_interactive_message: str,
) -> bool:
    try:
        answer = input(prompt).strip().lower()
    except EOFError as exc:
        raise ReleaseError(non_interactive_message) from exc
    except KeyboardInterrupt as exc:
        raise ReleaseError(cancelled_message) from exc
    return answer in {"y", "yes"}


def confirm_allow_warnings(
    *,
    stage: str,
    completed: subprocess.CompletedProcess[str],
    output_already_shown: bool,
) -> bool:
    print_warning(
        f"[{stage}] 检测到 pod 校验因 warning 失败，可选择使用 `--allow-warnings` 重试。"
    )
    if not output_already_shown:
        print_command_output(completed)
    return confirm_input(
        prompt="回复 y 使用 `--allow-warnings` 继续，回复 n 结束。[y/N]: ",
        cancelled_message=f"[{stage}] 用户取消了 `--allow-warnings` 确认。",
        non_interactive_message=(
            f"[{stage}] 当前环境无法交互确认，已停止执行。"
            "请在交互式终端中确认后重试。"
        ),
    )


def run_pod_command_with_optional_allow_warnings(
    runner: CommandRunner,
    base_command: List[str],
    *,
    cwd: Path,
    stage: str,
    allow_warnings: bool = False,
) -> bool:
    command = [*base_command]
    if allow_warnings:
        command.append("--allow-warnings")
    result = runner.run(command, cwd=cwd, check=False, stage=stage)
    if result.returncode == 0:
        return allow_warnings
    if not allow_warnings and contains_allow_warnings_hint(result):
        if confirm_allow_warnings(
            stage=stage,
            completed=result,
            output_already_shown=runner.verbose,
        ):
            runner.run(
                [*base_command, "--allow-warnings"],
                cwd=cwd,
                stage=f"{stage}（允许 warning 重试）",
            )
            return True
        raise ReleaseError(
            f"[{stage}] 用户选择不使用 `--allow-warnings`，发布流程已停止。\n"
            f"{build_command_error(stage, format_command(command), result)}"
        )
    raise ReleaseError(build_command_error(stage, format_command(command), result))


def find_podspecs(search_dir: Path) -> List[Path]:
    return sorted(
        path for path in search_dir.iterdir() if path.is_file() and path.suffix == ".podspec"
    )


def select_podspec(podspecs: List[Path]) -> Path:
    if not podspecs:
        raise ReleaseError("当前目录下未找到任何 .podspec 文件。")
    if len(podspecs) == 1:
        print_success(f"自动识别到 podspec: {podspecs[0].name}")
        return podspecs[0]
    print_info("检测到多个 podspec，请选择要发布的目标：")
    for index, podspec in enumerate(podspecs, start=1):
        print(f"  {index}. {podspec.name}")
    while True:
        try:
            choice = input("请输入编号并回车: ").strip()
        except EOFError as exc:
            raise ReleaseError("当前环境无法交互选择 podspec，请使用 `--podspec` 指定文件。") from exc
        except KeyboardInterrupt as exc:
            raise ReleaseError("用户取消了 podspec 选择。") from exc
        if choice.isdigit() and 1 <= int(choice) <= len(podspecs):
            selected = podspecs[int(choice) - 1]
            print_success(f"已选择 podspec: {selected.name}")
            return selected
        print_warning("请输入有效的数字编号。")


def resolve_podspec(explicit_path: Optional[str], working_dir: Path) -> Path:
    if not explicit_path:
        return select_podspec(find_podspecs(working_dir))
    podspec = Path(explicit_path).expanduser()
    podspec = (working_dir / podspec).resolve() if not podspec.is_absolute() else podspec.resolve()
    if not podspec.exists():
        raise ReleaseError(f"指定的 podspec 不存在: {podspec}")
    if podspec.suffix != ".podspec" or not podspec.is_file():
        raise ReleaseError(f"指定路径不是有效的 .podspec 文件: {podspec}")
    print_success(f"使用命令行指定的 podspec: {podspec}")
    return podspec


def ensure_command_available(command: str, runner: CommandRunner, working_dir: Path) -> None:
    runner.run([command, "--version"], cwd=working_dir, stage=f"检查 {command} 命令")
    print_success(f"已确认 `{command}` 命令可用。")


def read_podspec_metadata(
    *,
    runner: CommandRunner,
    podspec_path: Path,
) -> PodspecMetadata:
    result = runner.run(
        ["pod", "ipc", "spec", str(podspec_path)],
        cwd=podspec_path.parent,
        stage="解析 podspec",
    )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ReleaseError(f"CocoaPods 返回的 podspec 数据不是有效 JSON: {exc}") from exc
    name = payload.get("name")
    version = payload.get("version")
    source = payload.get("source")
    tag = source.get("tag") if isinstance(source, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ReleaseError("无法从 podspec 中读取有效的 `name`。")
    if not isinstance(version, str) or not version.strip():
        raise ReleaseError("无法从 podspec 中读取有效的 `version`。")
    if not isinstance(tag, str) or not tag.strip():
        raise ReleaseError("podspec 的 `source.tag` 缺失或不是字符串，无法安全地管理 Git tag。")
    metadata = PodspecMetadata(name=name.strip(), version=version.strip(), tag=tag.strip())
    print_success(
        f"已解析 podspec: name={metadata.name}, version={metadata.version}, tag={metadata.tag}"
    )
    return metadata


def resolve_git_repository(runner: CommandRunner, search_dir: Path) -> Path:
    result = runner.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=search_dir,
        check=False,
        stage="检查 Git 仓库",
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ReleaseError("podspec 所在目录不在 Git 工作区中，无法继续发布。")
    repo_dir = Path(result.stdout.strip()).resolve()
    print_success(f"已识别 Git 仓库根目录: {repo_dir}")
    return repo_dir


def ensure_release_files(repo_dir: Path) -> None:
    missing_files = [name for name in ("README.md", "LICENSE") if not (repo_dir / name).is_file()]
    if missing_files:
        raise ReleaseError(
            "Git 仓库根目录缺少发布所需文件: " + ", ".join(missing_files)
        )
    print_success("已确认仓库根目录包含 README.md 和 LICENSE。")


def ensure_version_matches_tag(metadata: PodspecMetadata) -> None:
    if metadata.version != metadata.tag:
        raise ReleaseError(
            "podspec 的 `version` 与 `source.tag` 必须完全一致，"
            f"当前 version={metadata.version}, tag={metadata.tag}。"
        )
    print_success(f"Podspec 版本与 Git tag 完全一致: {metadata.version}")


def ensure_git_clean_and_synced(
    *,
    runner: CommandRunner,
    repo_dir: Path,
) -> RepositoryInfo:
    status = runner.run(
        ["git", "status", "--porcelain"], cwd=repo_dir, stage="检查工作区状态"
    )
    if status.stdout.strip():
        raise ReleaseError(
            "Git 工作区存在未提交变更，请先提交或清理后再发布。\n"
            f"未提交内容:\n{status.stdout.rstrip()}"
        )
    branch = runner.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_dir, stage="读取当前分支"
    ).stdout.strip()
    if not branch or branch == "HEAD":
        raise ReleaseError("当前处于 detached HEAD 状态，请切换到正常分支后再发布。")
    upstream_result = runner.run(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        cwd=repo_dir,
        check=False,
        stage="检查上游分支",
    )
    if upstream_result.returncode != 0 or not upstream_result.stdout.strip():
        raise ReleaseError(f"当前分支 `{branch}` 未配置有效的上游分支。")
    upstream = upstream_result.stdout.strip()
    remote_result = runner.run(
        ["git", "config", "--get", f"branch.{branch}.remote"],
        cwd=repo_dir,
        check=False,
        stage="读取上游远端",
    )
    remote = remote_result.stdout.strip()
    if remote_result.returncode != 0 or not remote or remote == ".":
        raise ReleaseError(f"无法识别分支 `{branch}` 对应的可推送远端。")
    runner.run(["git", "fetch", remote, "--prune"], cwd=repo_dir, stage="同步远端分支信息")
    divergence_text = runner.run(
        ["git", "rev-list", "--left-right", "--count", f"HEAD...{upstream}"],
        cwd=repo_dir,
        stage="检查与远端分支差异",
    ).stdout.strip()
    divergence = divergence_text.split()
    if len(divergence) != 2 or not all(value.isdigit() for value in divergence):
        raise ReleaseError(f"无法解析 Git 分支差异结果: {divergence_text}")
    ahead, behind = map(int, divergence)
    if ahead or behind:
        raise ReleaseError(f"当前分支与远端未同步，无法发布。ahead={ahead}, behind={behind}。")
    head_commit = runner.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_dir, stage="读取当前提交"
    ).stdout.strip()
    print_success(f"当前分支 `{branch}` 已与 `{upstream}` 同步，HEAD={head_commit}。")
    return RepositoryInfo(branch=branch, upstream=upstream, remote=remote, head_commit=head_commit)


def ensure_trunk_logged_in(runner: CommandRunner, working_dir: Path) -> None:
    result = runner.run(
        ["pod", "trunk", "me"], cwd=working_dir, check=False, stage="检查 CocoaPods Trunk 登录"
    )
    if result.returncode != 0:
        message = (
            "未检测到有效的 CocoaPods Trunk 登录状态。\n"
            "请先执行 `pod trunk register` 完成登录并通过邮件确认。"
        )
        if result.stderr.strip():
            message += f"\n\n原始错误:\n{result.stderr.rstrip()}"
        raise ReleaseError(message)
    print_success("已确认 CocoaPods Trunk 登录状态正常。")


def ensure_version_not_published(
    *, runner: CommandRunner, metadata: PodspecMetadata, working_dir: Path
) -> None:
    command = ["pod", "trunk", "info", metadata.name, "--no-ansi"]
    result = runner.run(
        command,
        cwd=working_dir,
        check=False,
        stage="检查 CocoaPods Trunk 已发布版本",
    )
    output = "\n".join((result.stdout, result.stderr))
    if result.returncode != 0:
        if any(pattern.search(output) for pattern in TRUNK_NOT_FOUND_PATTERNS):
            print_success(f"CocoaPods Trunk 中尚无 `{metadata.name}`，版本可以发布。")
            return
        raise ReleaseError(
            build_command_error(
                "检查 CocoaPods Trunk 已发布版本",
                format_command(command),
                result,
            )
        )
    published_versions = set(TRUNK_VERSION_PATTERN.findall(output))
    if not published_versions:
        raise ReleaseError(
            "[检查 CocoaPods Trunk 已发布版本] 命令执行成功，"
            "但无法解析任何已发布版本，已停止发布。\n"
            f"命令: {format_command(command)}\n"
            f"原始输出:\n{output.rstrip() or '(无输出)'}"
        )
    if metadata.version in published_versions:
        raise ReleaseError(
            f"CocoaPods Trunk 已存在 `{metadata.name}` {metadata.version}，"
            "同一版本不能重复发布，请更新版本号。"
        )
    print_success(
        f"CocoaPods Trunk 尚未发布 `{metadata.name}` {metadata.version}。"
    )


def ensure_valid_tag(
    *, runner: CommandRunner, tag: str, repo_dir: Path
) -> None:
    result = runner.run(
        ["git", "check-ref-format", f"refs/tags/{tag}"],
        cwd=repo_dir,
        check=False,
        stage="校验 Git tag 格式",
    )
    if result.returncode != 0:
        raise ReleaseError(f"podspec 的 `source.tag` 不是有效的 Git tag: {tag}")
    print_success(f"Git tag `{tag}` 格式有效。")


def resolve_local_tag_commit(
    *, runner: CommandRunner, tag: str, repo_dir: Path
) -> Optional[str]:
    command = ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"]
    result = runner.run(command, cwd=repo_dir, check=False, stage="检查本地 Git tag")
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise ReleaseError(build_command_error("检查本地 Git tag", format_command(command), result))
    return result.stdout.strip()


def resolve_remote_tag_commit(
    *, runner: CommandRunner, tag: str, remote: str, repo_dir: Path
) -> Optional[str]:
    direct_ref = f"refs/tags/{tag}"
    peeled_ref = f"{direct_ref}^{{}}"
    command = ["git", "ls-remote", "--tags", remote, direct_ref, peeled_ref]
    result = runner.run(command, cwd=repo_dir, check=False, stage="检查远端 Git tag")
    if result.returncode != 0:
        raise ReleaseError(build_command_error("检查远端 Git tag", format_command(command), result))
    refs = {}
    for line in result.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            refs[parts[1]] = parts[0]
    return refs.get(peeled_ref) or refs.get(direct_ref)


def inspect_tag_state(
    *,
    runner: CommandRunner,
    tag: str,
    repository: RepositoryInfo,
    repo_dir: Path,
) -> TagState:
    local_commit = resolve_local_tag_commit(runner=runner, tag=tag, repo_dir=repo_dir)
    remote_commit = resolve_remote_tag_commit(
        runner=runner, tag=tag, remote=repository.remote, repo_dir=repo_dir
    )
    for location, commit in (("本地", local_commit), ("远端", remote_commit)):
        if commit and commit != repository.head_commit:
            raise ReleaseError(
                f"{location} Git tag `{tag}` 指向 `{commit}`，"
                f"与当前 HEAD `{repository.head_commit}` 不一致，已停止发布。"
            )
    if local_commit:
        print_success(f"本地 tag `{tag}` 已正确指向当前 HEAD。")
    if remote_commit:
        print_success(f"远端 tag `{tag}` 已正确指向当前 HEAD。")
    if not local_commit and not remote_commit:
        print_success(f"tag `{tag}` 在本地和远端均不存在。")
    return TagState(local_commit=local_commit, remote_commit=remote_commit)


def lint_podspec(
    *,
    runner: CommandRunner,
    podspec_path: Path,
    local: bool,
    quick: bool,
    allow_warnings: bool = False,
) -> bool:
    lint_type = "lib" if local else "spec"
    command = ["pod", lint_type, "lint", str(podspec_path)]
    if quick:
        command.append("--quick")
    if runner.verbose:
        command.append("--verbose")
    result = run_pod_command_with_optional_allow_warnings(
        runner,
        command,
        cwd=podspec_path.parent,
        stage=(
            f"执行 pod {lint_type} lint --quick"
            if quick
            else f"执行 pod {lint_type} lint"
        ),
        allow_warnings=allow_warnings,
    )
    source_description = "本地工作区" if local else "远端 Git tag"
    validation_description = "快速校验" if quick else "完整校验"
    print_success(f"podspec {source_description}{validation_description}通过。")
    return result


def confirm_release(
    *, metadata: PodspecMetadata, repository: RepositoryInfo, tag_state: TagState
) -> None:
    print()
    print("========== 待发布信息 ==========")
    print(f"Pod: {metadata.name}")
    print(f"版本: {metadata.version}")
    print(f"Git tag: {metadata.tag}")
    print(f"分支: {repository.branch}")
    print(f"提交: {repository.head_commit}")
    print(f"远端: {repository.remote}")
    print(f"本地 tag: {'已存在' if tag_state.local_commit else '待创建'}")
    print(f"远端 tag: {'已存在' if tag_state.remote_commit else '待推送'}")
    print("================================")
    confirmed = confirm_input(
        prompt="本地完整校验已通过，确认创建/推送 tag 并发布到 CocoaPods Trunk？[y/N]: ",
        cancelled_message="用户取消了正式发布确认。",
        non_interactive_message="当前环境无法交互确认；如需无人值守发布，请显式传入 `--yes`。",
    )
    if not confirmed:
        raise ReleaseError("用户取消了正式发布。")


def push_to_trunk(
    *, runner: CommandRunner, podspec_path: Path, allow_warnings: bool
) -> bool:
    command = ["pod", "trunk", "push", str(podspec_path)]
    if runner.verbose:
        command.append("--verbose")
    result = run_pod_command_with_optional_allow_warnings(
        runner,
        command,
        cwd=podspec_path.parent,
        stage="发布到 CocoaPods Trunk",
        allow_warnings=allow_warnings,
    )
    print_success("`pod trunk push` 执行成功。")
    return result


def print_summary(
    *,
    podspec_path: Path,
    metadata: PodspecMetadata,
    repository: RepositoryInfo,
    dry_run: bool,
    command_log: List[str],
) -> None:
    print()
    print("========== 发布摘要 ==========")
    print(f"Podspec: {podspec_path}")
    print(f"Pod: {metadata.name}")
    print(f"版本: {metadata.version}")
    print(f"Git tag: {metadata.tag}")
    print(f"提交: {repository.head_commit}")
    print(f"模式: {'dry-run 预演' if dry_run else '正式发布'}")
    print("已执行命令:")
    for command in command_log:
        print(f"  - {command}")
    print("==============================")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="安全地发布 podspec 到 CocoaPods Trunk。")
    parser.add_argument("--podspec", help="指定要发布的 .podspec；不传时在当前目录第一层查找。")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="执行全部发布前检查及 pod lib lint --quick，不创建 tag 或发布。",
    )
    parser.add_argument("--verbose", action="store_true", help="实时输出子命令的详细日志。")
    parser.add_argument("--yes", action="store_true", help="跳过正式发布前的交互确认。")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    working_dir = Path.cwd()
    runner = CommandRunner(verbose=args.verbose)
    local_tag_created = False
    remote_tag_pushed = False
    try:
        podspec_path = resolve_podspec(args.podspec, working_dir)
        ensure_command_available("git", runner, working_dir)
        ensure_command_available("pod", runner, working_dir)
        metadata = read_podspec_metadata(runner=runner, podspec_path=podspec_path)
        repo_dir = resolve_git_repository(runner, podspec_path.parent)
        repository = ensure_git_clean_and_synced(runner=runner, repo_dir=repo_dir)
        ensure_trunk_logged_in(runner, repo_dir)
        ensure_release_files(repo_dir)
        ensure_version_matches_tag(metadata)
        ensure_version_not_published(
            runner=runner, metadata=metadata, working_dir=repo_dir
        )
        ensure_valid_tag(runner=runner, tag=metadata.tag, repo_dir=repo_dir)
        tag_state = inspect_tag_state(
            runner=runner, tag=metadata.tag, repository=repository, repo_dir=repo_dir
        )
        if args.dry_run:
            lint_podspec(
                runner=runner,
                podspec_path=podspec_path,
                local=True,
                quick=True,
            )
            print_success("dry-run 完成；未创建 tag，也未发布 Pod。")
            print_summary(
                podspec_path=podspec_path,
                metadata=metadata,
                repository=repository,
                dry_run=True,
                command_log=runner.command_log,
            )
            return 0
        allow_warnings = lint_podspec(
            runner=runner,
            podspec_path=podspec_path,
            local=True,
            quick=False,
        )
        if not args.yes:
            confirm_release(metadata=metadata, repository=repository, tag_state=tag_state)
        if tag_state.local_commit is None and tag_state.remote_commit is None:
            runner.run(["git", "tag", "--", metadata.tag], cwd=repo_dir, stage="创建 Git tag")
            local_tag_created = True
            print_success(f"已创建本地 Git tag `{metadata.tag}`。")
        if tag_state.remote_commit is None:
            runner.run(
                ["git", "push", repository.remote, f"refs/tags/{metadata.tag}"],
                cwd=repo_dir,
                stage="推送 Git tag",
            )
            remote_tag_pushed = True
            print_success(f"已推送 Git tag `{metadata.tag}` 到 `{repository.remote}`。")
        allow_warnings = lint_podspec(
            runner=runner,
            podspec_path=podspec_path,
            local=False,
            quick=False,
            allow_warnings=allow_warnings,
        )
        push_to_trunk(
            runner=runner, podspec_path=podspec_path, allow_warnings=allow_warnings
        )
        print_success("CocoaPods 发布流程已完成。")
        print_summary(
            podspec_path=podspec_path,
            metadata=metadata,
            repository=repository,
            dry_run=False,
            command_log=runner.command_log,
        )
        return 0
    except ReleaseError as exc:
        print_error(str(exc))
        if local_tag_created or remote_tag_pushed:
            locations = []
            if local_tag_created:
                locations.append("本地 tag 已创建")
            if remote_tag_pushed:
                locations.append("远端 tag 已推送")
            print_warning(
                f"发布未完成，但{'、'.join(locations)}；脚本不会自动删除，请人工核对后处理。"
            )
        return 1
    except KeyboardInterrupt:
        print_error("用户中断了发布流程。")
        if local_tag_created or remote_tag_pushed:
            print_warning("tag 状态可能已改变，请人工检查本地和远端。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
