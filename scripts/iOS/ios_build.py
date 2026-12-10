#!/usr/bin/env python3
"""交互式归档原生 iOS App、导出 IPA，并可选上传 Crashlytics dSYM。

运行：python3 ios_build.py
需要 macOS、完整 Xcode，以及已配置好签名和依赖的 iOS App 工程。
不执行 pod install，不修改工程版本或签名配置，不上传到 App Store Connect。
"""

import json
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional


# /// Custom Funcs

def print_section(*, title: str) -> None:
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def read_path(*, value: str, base: Optional[Path] = None) -> Path:
    path = Path(value.strip().strip("'\"")).expanduser()
    if base is not None and not path.is_absolute():
        path = base / path
    return path.resolve()


def choose(*, title: str, options: list[str]) -> int:
    print_section(title=title)
    for index, option in enumerate(options, start=1):
        print(f"{index}. {option}")
    while True:
        value = input("请选择 [默认 1]: ").strip() or "1"
        if value.isdigit() and 1 <= int(value) <= len(options):
            return int(value) - 1
        print("请输入有效的序号。")


def run_command(
    *, command: list[str], project_root: Path, log_path: Optional[Path] = None,
) -> str:
    print(f"\n> {shlex.join(command)}", flush=True)
    if log_path is None:
        result = subprocess.run(
            command, cwd=project_root, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if result.returncode:
            print(result.stdout)
            print(result.stderr)
            raise RuntimeError(
                f"命令执行失败（退出码 {result.returncode}），请根据上方错误处理后重试。"
            )
        return result.stdout

    with log_path.open("w", encoding="utf-8") as log_file:
        log_file.write(f"> {shlex.join(command)}\n")
        with subprocess.Popen(
            command, cwd=project_root, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        ) as process:
            if process.stdout is None:
                raise RuntimeError("无法读取构建输出。")
            for line in process.stdout:
                print(line, end="", flush=True)
                log_file.write(line)
            code = process.wait()
    if code:
        raise RuntimeError(
            f"当前命令执行失败（退出码 {code}）。\n"
            f"完整日志：{log_path}\n"
            "请根据日志中的错误信息修复后重试；已生成的产物会保留。"
        )
    return ""


def ask_project() -> tuple[Path, Path]:
    print_section(title="原生 iOS 项目")
    print("输入包含工程的目录，或直接输入 .xcworkspace / .xcodeproj 路径。")
    print("CocoaPods 项目请选择 App 的 .xcworkspace；依赖需要提前安装。")
    while True:
        value = input("项目路径: ").strip()
        if not value:
            continue
        path = read_path(value=value)
        if not path.is_dir():
            print(f"目录不存在：{path}")
            continue
        if path.suffix in (".xcworkspace", ".xcodeproj"):
            return path.parent, path
        candidates = sorted(path.glob("*.xcworkspace")) + sorted(
            item for item in path.glob("*.xcodeproj") if item.stem != "Pods"
        )
        if not candidates:
            print("当前目录没有工程，请输入直接包含 .xcworkspace / .xcodeproj 的目录。")
            continue
        index = 0 if len(candidates) == 1 else choose(
            title="选择工程（优先使用 App 的 workspace）",
            options=[item.name for item in candidates],
        )
        return path, candidates[index]


def ask_scheme(*, project_args: list[str], project_root: Path) -> str:
    output = run_command(
        command=["xcodebuild", *project_args, "-list", "-json"],
        project_root=project_root,
    )
    try:
        data = json.loads(output)
        schemes = (data.get("workspace") or data.get("project") or {}).get(
            "schemes", []
        )
    except (ValueError, AttributeError) as error:
        raise RuntimeError(f"无法解析 Xcode 返回的 Scheme 列表：\n{output}") from error
    if not schemes:
        raise RuntimeError("没有可用 Scheme，请先在 Xcode 中创建 App Scheme。")
    index = 0 if len(schemes) == 1 else choose(
        title="选择 App Scheme（不要选择测试或依赖库）", options=schemes,
    )
    return schemes[index]


def ask_export_options(*, project_root: Path) -> dict[str, Any]:
    print_section(title="IPA 导出配置")
    print("自动签名项目可直接回车生成配置。")
    print("手动签名或有特殊导出要求时，请提供已有的 ExportOptions.plist。")
    while True:
        value = input("ExportOptions.plist 路径 [回车生成]: ").strip()
        if not value:
            break
        path = read_path(value=value, base=project_root)
        try:
            with path.open("rb") as file:
                options = plistlib.load(file)
        except (OSError, ValueError, plistlib.InvalidFileException) as error:
            print(f"无法读取导出配置：{error}")
            continue
        if not isinstance(options, dict) or not isinstance(options.get("method"), str):
            print("配置必须是包含 method 字段的 plist 字典。")
            continue
        if options.get("destination", "export") != "export":
            print("此脚本只导出本地 IPA，请使用 destination 为 export 的配置。")
            continue
        # 固定为本地导出，保留工程版本号。
        options["destination"] = "export"
        options["manageAppVersionAndBuildNumber"] = False
        return options

    help_result = subprocess.run(
        ["xcodebuild", "-help"], text=True, encoding="utf-8", errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True,
    )
    modern = "app-store-connect" in help_result.stdout
    methods = [
        "app-store-connect" if modern else "app-store",
        "release-testing" if modern else "ad-hoc",
        "debugging" if modern else "development",
        "enterprise",
    ]
    index = choose(title="选择导出用途", options=[
        "App Store / TestFlight（仅导出本地 IPA）",
        "Ad Hoc（已注册设备测试）",
        "Development（开发调试）",
        "Enterprise（需要企业开发者账号）",
    ])
    return {
        "method": methods[index],
        "destination": "export",
        "signingStyle": "automatic",
        "manageAppVersionAndBuildNumber": False,
    }


def ask_firebase_app_id() -> Optional[str]:
    print_section(title="Firebase Crashlytics（可选）")
    print("输入 Firebase Apple App ID，例如 1:1234567890:ios:abcdef。")
    print("这里不是 Bundle ID；没有接入 Crashlytics 时直接回车跳过。")
    while True:
        value = input("FIREBASE_APP_ID [回车跳过上传]: ").strip()
        if not value:
            return None
        if re.fullmatch(r"1:\d+:ios:[0-9a-fA-F]+", value):
            return value
        print("格式不正确，请从 Firebase 项目设置中复制 Apple App ID。")


def read_archive(*, archive_path: Path) -> tuple[dict[str, Any], Path]:
    with (archive_path / "Info.plist").open("rb") as file:
        properties = plistlib.load(file).get("ApplicationProperties", {})
    app_path = properties.get("ApplicationPath")
    if not app_path:
        raise RuntimeError(
            "归档中没有可导出的 App，请选择 App Scheme，并检查 App 的 SKIP_INSTALL=NO。"
        )
    app = archive_path / "Products" / app_path
    with (app / "Info.plist").open("rb") as file:
        app_info = plistlib.load(file)
    if "iPhoneOS" not in app_info.get("CFBundleSupportedPlatforms", []):
        raise RuntimeError("归档产物不是 iOS 真机 App，无法按当前流程导出。")
    return app_info, app


def find_version_outputs(
    *, output_root: Path, archive_name: str, app_info: dict[str, Any],
    current_output: Path,
) -> list[Path]:
    keys = ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion")
    matches = []
    for path in sorted(output_root.iterdir()):
        if path == current_output or path.is_symlink() or not path.is_dir():
            continue
        if path.name.startswith(f"{Path(archive_name).stem}-building-"):
            continue
        archive = path / archive_name
        if not archive.is_dir() or archive.is_symlink():
            continue
        try:
            previous_info, _ = read_archive(archive_path=archive)
        except (OSError, ValueError, RuntimeError):
            # 不完整的归档无法确认版本，不将它列入待删除目录。
            continue
        if all(previous_info.get(key) == app_info[key] for key in keys):
            matches.append(path)
    return matches


def ask_version_output(
    *, output_root: Path, output_dir: Path, archive_name: str,
    name: str, app_info: dict[str, Any],
) -> tuple[str, list[Path]]:
    version = str(app_info.get("CFBundleShortVersionString", "")).strip()
    build = str(app_info.get("CFBundleVersion", "")).strip()
    if not version or not build or not app_info.get("CFBundleIdentifier"):
        raise RuntimeError("归档缺少版本号、构建号或 Bundle ID，无法生成版本目录。")
    version_label = re.sub(r"[^\w.-]+", "_", f"{version}_{build}")
    folder_name = f"{name}-{version_label}"
    previous = find_version_outputs(
        output_root=output_root, archive_name=archive_name,
        app_info=app_info, current_output=output_dir,
    )
    if not previous:
        return folder_name, []
    print_section(title=f"已有相同版本：{version} ({build})")
    for path in previous:
        print(f"  {path}")
    index = choose(title="如何保留本次产物？", options=[
        "保留全部（新目录添加序号，例如 -2）",
        "只保留最新一份（新 IPA 导出成功后，删除上面列出的旧目录）",
    ])
    return folder_name, previous if index == 1 else []


def finalize_output(
    *, output_dir: Path, folder_name: str, previous: list[Path],
) -> Path:
    output_root = output_dir.parent
    # 先将成功导出的新产物放入版本目录，再清理用户选择替换的旧产物。
    # mkdir 原子占用目录名称，避免同时打包时覆盖其他进程的目录。
    index = 1
    while True:
        suffix = "" if index == 1 else f"-{index}"
        destination = output_root / f"{folder_name}{suffix}"
        try:
            destination.mkdir()
            break
        except FileExistsError:
            index += 1
    try:
        output_dir.rename(destination)
    except OSError:
        destination.rmdir()
        raise
    print(f"\n本次产物已保存：{destination}")
    for path in previous:
        try:
            shutil.rmtree(path)
            print(f"已删除同版本旧目录：{path}")
        except OSError as error:
            print(f"⚠️ 无法删除旧目录 {path}：{error}，本次产物已保留。")
    # 只保留最新一份时，尽量恢复不带序号的目录名称。
    canonical = output_root / folder_name
    if previous and destination != canonical and not canonical.exists():
        try:
            destination.rename(canonical)
            destination = canonical
        except OSError as error:
            print(f"⚠️ 无法移除目录序号：{error}，产物仍保存在 {destination}。")
    return destination


def read_uuids(*, path: Path, project_root: Path) -> set[str]:
    output = run_command(
        command=["xcrun", "dwarfdump", "--uuid", str(path)],
        project_root=project_root,
    )
    print(output.rstrip())
    uuids = set(re.findall(r"UUID: ([0-9A-Fa-f-]+)", output))
    if not uuids:
        raise RuntimeError(f"无法读取 UUID：{path}")
    return {value.upper() for value in uuids}


def validate_dsyms(
    *, archive_path: Path, app: Path, app_info: dict[str, Any], project_root: Path,
) -> Path:
    print_section(title="验证 App 与 dSYM 的 UUID")
    dsym_dir = archive_path / "dSYMs"
    dsyms = sorted(dsym_dir.glob("*.dSYM"))
    if not dsyms:
        raise RuntimeError("归档中没有 dSYM，请检查 DWARF with dSYM File 构建设置。")
    executable = app_info.get("CFBundleExecutable")
    if not executable:
        raise RuntimeError("归档 App 的 Info.plist 中缺少 CFBundleExecutable。")
    app_uuids = read_uuids(path=app / executable, project_root=project_root)
    symbol_uuids: set[str] = set()
    for dsym in dsyms:
        symbol_uuids.update(read_uuids(path=dsym, project_root=project_root))
    if not app_uuids.issubset(symbol_uuids):
        raise RuntimeError("App 与 dSYM 的 UUID 不匹配，不能确认符号表对应本次构建。")
    print("✅ 主 App 的每个架构均有匹配的 dSYM。")
    return dsym_dir


def upload_dsyms(
    *, firebase_app_id: str, dsym_dir: Path, project_root: Path,
    derived_data: Path, log_path: Path,
) -> None:
    print_section(title="上传 dSYM 到 Firebase Crashlytics")
    candidates = [
        project_root / "Pods" / "FirebaseCrashlytics" / "upload-symbols",
        derived_data / "SourcePackages" / "checkouts" / "firebase-ios-sdk"
        / "Crashlytics" / "upload-symbols",
    ]
    uploader = next((path for path in candidates if path.is_file()), None)
    while uploader is None:
        print("未找到 CocoaPods / Swift Package Manager 的 upload-symbols。")
        value = input("请输入 Firebase Crashlytics upload-symbols 路径: ").strip()
        if value:
            path = read_path(value=value, base=project_root)
            if path.is_file():
                uploader = path
    run_command(
        command=[str(uploader), "-ai", firebase_app_id, "-p", "ios", str(dsym_dir)],
        project_root=project_root, log_path=log_path,
    )
    print("✅ 上传命令执行成功，请到 Firebase Console 检查最终符号化结果。")


def main() -> None:
    print_section(title="原生 iOS Release Build")
    if sys.platform != "darwin" or not shutil.which("xcodebuild"):
        raise RuntimeError("需要在安装了完整 Xcode 的 macOS 上运行此脚本。")
    project_root, project = ask_project()
    project_args = [
        "-workspace" if project.suffix == ".xcworkspace" else "-project", str(project),
    ]
    scheme = ask_scheme(project_args=project_args, project_root=project_root)
    configuration = input("构建配置 [默认 Release]: ").strip() or "Release"
    options = ask_export_options(project_root=project_root)
    print("\n归档沿用工程现有的签名设置，请确保已在 Xcode 中配置开发团队。")
    print("允许更新描述文件时，Xcode 可能连接开发者网站并创建或更新签名资源。")
    allow_updates = input("允许 Xcode 更新签名资源？[y/N]: ").strip().lower() in (
        "y", "yes",
    )
    firebase_app_id = ask_firebase_app_id()

    output_root = project_root / "build" / "ios"
    output_root.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", scheme)[:80] or "App"
    output_dir = Path(tempfile.mkdtemp(prefix=f"{name}-building-", dir=output_root))
    archive_path = output_dir / f"{name}.xcarchive"
    export_path = output_dir / "ipa"
    derived_data = output_dir / "DerivedData"
    options_path = output_dir / "ExportOptions.plist"
    with options_path.open("wb") as file:
        plistlib.dump(options, file)

    print_section(title="开始归档")
    print(f"工程：{project}\nScheme：{scheme}\n配置：{configuration}")
    print(f"产物及日志：{output_dir}")
    provisioning_args = ["-allowProvisioningUpdates"] if allow_updates else []
    run_command(
        command=[
            "xcodebuild", *project_args, "-scheme", scheme,
            "-configuration", configuration, "-destination", "generic/platform=iOS",
            "-archivePath", str(archive_path), "-derivedDataPath", str(derived_data),
            *provisioning_args, "DEBUG_INFORMATION_FORMAT=dwarf-with-dsym", "archive",
        ],
        project_root=project_root, log_path=output_dir / "archive.log",
    )
    app_info, app = read_archive(archive_path=archive_path)
    dsym_dir = validate_dsyms(
        archive_path=archive_path, app=app, app_info=app_info, project_root=project_root,
    )
    folder_name, previous = ask_version_output(
        output_root=output_root, output_dir=output_dir,
        archive_name=archive_path.name, name=name, app_info=app_info,
    )

    print_section(title="导出 IPA")
    run_command(
        command=[
            "xcodebuild", "-exportArchive", "-archivePath", str(archive_path),
            "-exportPath", str(export_path), "-exportOptionsPlist", str(options_path),
            *provisioning_args,
        ],
        project_root=project_root, log_path=output_dir / "export.log",
    )
    ipa_files = sorted(export_path.glob("*.ipa"))
    if not ipa_files:
        raise RuntimeError(f"导出命令结束但没有生成 IPA，请检查 {output_dir / 'export.log'}")

    output_dir = finalize_output(
        output_dir=output_dir, folder_name=folder_name, previous=previous,
    )
    archive_path = output_dir / archive_path.name
    export_path = output_dir / "ipa"
    derived_data = output_dir / "DerivedData"
    dsym_dir = archive_path / "dSYMs"
    ipa_files = sorted(export_path.glob("*.ipa"))

    print_section(title="打包结果")
    print(f"Bundle ID：{app_info.get('CFBundleIdentifier', '未知')}")
    print(
        f"版本：{app_info.get('CFBundleShortVersionString', '未知')}"
        f" ({app_info.get('CFBundleVersion', '未知')})"
    )
    for path in ipa_files:
        print(f"✅ IPA：{path}（{path.stat().st_size / 1024 / 1024:.2f} MB）")
    print(f"Archive：{archive_path}\ndSYM：{dsym_dir}\n日志：{output_dir}")

    if firebase_app_id is not None:
        upload_dsyms(
            firebase_app_id=firebase_app_id, dsym_dir=dsym_dir,
            project_root=project_root, derived_data=derived_data,
            log_path=output_dir / "crashlytics.log",
        )
    else:
        print("已跳过 Firebase Crashlytics 上传。")
    print("\n✅ 原生 iOS 打包完成。")


# /// System Funcs

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n已取消；已生成的产物和日志会保留。")
        sys.exit(130)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"\n❌ {error}", file=sys.stderr)
        sys.exit(1)
