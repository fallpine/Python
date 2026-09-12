#!/usr/bin/env python3

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional


def print_section(title: str) -> None:
    print()
    print("=" * 70)
    print(title)
    print("=" * 70)


def ask_project_root() -> Path:
    """启动脚本后交互式输入 Flutter 项目根目录。"""
    print_section("Flutter 项目")

    print("请输入 Flutter 项目根目录")
    print("示例: /Users/mac/Desktop/demo")
    print("也支持输入 ~/Desktop/demo")
    print()

    while True:
        raw_path = input("Flutter 项目根目录: ").strip()

        # 允许把 Finder/终端复制出来的路径带引号
        raw_path = raw_path.strip("'\"")

        if not raw_path:
            print("⚠️ 项目根目录不能为空，请重新输入。")
            continue

        project_root = Path(raw_path).expanduser().resolve()

        if not project_root.exists():
            print(f"❌ 目录不存在: {project_root}")
            continue

        if not project_root.is_dir():
            print(f"❌ 不是目录: {project_root}")
            continue

        pubspec = project_root / "pubspec.yaml"
        ios_dir = project_root / "ios"

        if not pubspec.exists():
            print(f"❌ 该目录下没有 pubspec.yaml: {project_root}")
            print("   请输入 Flutter 项目的根目录。")
            continue

        if not ios_dir.is_dir():
            print(f"❌ 该 Flutter 项目没有 ios 目录: {project_root}")
            continue

        print()
        print(f"✅ Flutter 项目: {project_root}")
        return project_root


def run_command(
    command: list[str],
    project_root: Path,
    exit_on_error: bool = True,
) -> subprocess.CompletedProcess:
    print()
    print(f"> {' '.join(str(item) for item in command)}")
    print("-" * 70)

    result = subprocess.run(
        [str(item) for item in command],
        cwd=project_root,
        text=True,
    )

    if result.returncode != 0 and exit_on_error:
        print()
        print(f"❌ 命令执行失败，退出码: {result.returncode}")
        sys.exit(result.returncode)

    return result


def command_exists(command: str) -> bool:
    return shutil.which(command) is not None


def get_flutter_version(pubspec_path: Path) -> tuple[str, str]:
    content = pubspec_path.read_text(encoding="utf-8")

    match = re.search(
        r"^version:\s*([^\s+]+)(?:\+([^\s]+))?",
        content,
        re.MULTILINE,
    )

    if not match:
        print("❌ pubspec.yaml 中未找到 version 字段")
        sys.exit(1)

    return match.group(1), match.group(2) or "0"


def ask_firebase_app_id() -> Optional[str]:
    print_section("Firebase Crashlytics")

    print("请输入 Firebase Apple App ID")
    print("示例: 1:1234567890:ios:abcdef1234567890")
    print("注意: 这里不是 Bundle ID（例如 com.example.app）")
    print()

    while True:
        app_id = input("FIREBASE_APP_ID: ").strip()

        if not app_id:
            skip_upload = input(
                "FIREBASE_APP_ID 为空，确认不需要上传符号表吗？[y/N]: "
            ).strip().lower()

            if skip_upload in ("y", "yes"):
                print("⚠️ 已确认跳过 Firebase Crashlytics dSYM 上传。")
                return None

            print("请重新输入 Firebase Apple App ID。")
            continue

        if ":ios:" not in app_id:
            print("⚠️ 这个值看起来不像 Firebase Apple App ID。")
            retry = input("仍然继续使用这个值吗？[y/N]: ").strip().lower()
            if retry not in ("y", "yes"):
                continue

        return app_id


def find_ipa_files(build_dir: Path) -> list[Path]:
    ipa_dir = build_dir / "ios" / "ipa"
    return sorted(ipa_dir.glob("*.ipa")) if ipa_dir.exists() else []


def get_archive_dir(build_dir: Path) -> Optional[Path]:
    archive_root = build_dir / "ios" / "archive"

    if not archive_root.exists():
        return None

    archives = sorted(archive_root.glob("*.xcarchive"))
    if not archives:
        archives = sorted(archive_root.rglob("*.xcarchive"))

    return archives[-1] if archives else None


def get_dsyms_dir(build_dir: Path) -> Optional[Path]:
    archive = get_archive_dir(build_dir)

    if archive:
        dsym_dir = archive / "dSYMs"
        if dsym_dir.exists():
            return dsym_dir

    archive_root = build_dir / "ios" / "archive"
    if archive_root.exists():
        dirs = [p for p in archive_root.rglob("dSYMs") if p.is_dir()]
        if dirs:
            return dirs[0]

    return None


def find_dsym_files(build_dir: Path) -> list[Path]:
    dsym_dir = get_dsyms_dir(build_dir)
    return sorted(dsym_dir.glob("*.dSYM")) if dsym_dir else []


def find_symbol_files(symbol_dir: Path) -> list[Path]:
    return sorted(symbol_dir.rglob("*.symbols")) if symbol_dir.exists() else []


def print_dsym_uuids(dsym_files: list[Path], project_root: Path) -> None:
    print_section("验证 dSYM UUID")

    if not command_exists("dwarfdump"):
        print("⚠️ 未找到 dwarfdump，跳过 UUID 检查。")
        return

    all_ok = True

    for dsym in dsym_files:
        print()
        print(f"检查: {dsym.relative_to(project_root)}")

        result = subprocess.run(
            ["dwarfdump", "--uuid", str(dsym)],
            cwd=project_root,
            text=True,
            capture_output=True,
        )

        output = (result.stdout or "").strip()
        error = (result.stderr or "").strip()

        if result.returncode == 0 and output:
            print(output)
        else:
            all_ok = False
            print("❌ UUID 读取失败")
            if error:
                print(error)

    print()
    print("✅ dSYM UUID 检查通过" if all_ok else "⚠️ 部分 dSYM UUID 检查失败")


def validate_crashlytics_uploader(uploader: Path, project_root: Path) -> None:
    print_section("检查 Crashlytics upload-symbols")

    if not uploader.exists():
        print("❌ 未找到 Firebase Crashlytics upload-symbols:")
        print(f"   {uploader}")
        print()
        print("请确认 Firebase Crashlytics 已通过 CocoaPods 安装。")
        print("可尝试:")
        print("   cd ios")
        print("   pod install")
        sys.exit(1)

    print(f"✅ {uploader.relative_to(project_root)}")


def upload_dsyms(
    firebase_app_id: str,
    dsym_dir: Path,
    uploader: Path,
    project_root: Path,
) -> bool:
    print_section("上传 iOS dSYM 到 Firebase Crashlytics")

    print(f"Firebase App ID : {firebase_app_id}")
    print(f"dSYM Directory  : {dsym_dir.relative_to(project_root)}")

    command = [
        str(uploader),
        "-ai",
        firebase_app_id,
        "-p",
        "ios",
        str(dsym_dir),
    ]

    print()
    print(f"> {' '.join(command)}")
    print("-" * 70)

    result = subprocess.run(
        command,
        cwd=project_root,
        text=True,
        capture_output=True,
    )

    if result.stdout:
        print(result.stdout.rstrip())
    if result.stderr:
        print(result.stderr.rstrip())

    print_section("Crashlytics 上传验证")

    if result.returncode == 0:
        print("✅ upload-symbols 返回退出码 0")
        print("✅ 本次 dSYM 上传命令执行成功")
        print()
        print("最终线上验证请到 Firebase Console -> Crashlytics 检查")
        print("Missing dSYM 提示和 Crash 堆栈符号化结果。")
        return True

    print(f"❌ dSYM 上传失败，退出码: {result.returncode}")
    return False


def main() -> None:
    print_section("Flutter iOS Release Build")

    # 先由用户输入项目根目录；build_ios.py 自己可以放在任意位置。
    project_root = ask_project_root()

    pubspec_path = project_root / "pubspec.yaml"
    build_dir = project_root / "build"
    symbols_root = project_root / "symbols" / "ios"
    ios_dir = project_root / "ios"
    crashlytics_uploader = (
        ios_dir / "Pods" / "FirebaseCrashlytics" / "upload-symbols"
    )

    if not command_exists("flutter"):
        print("❌ 找不到 flutter 命令，请先配置 Flutter PATH。")
        sys.exit(1)

    version_name, build_number = get_flutter_version(pubspec_path)
    version_id = f"{version_name}_{build_number}"

    print()
    print(f"Version      : {version_name}")
    print(f"Build Number : {build_number}")
    print(f"Build ID     : {version_id}")

    firebase_app_id = ask_firebase_app_id()

    symbol_dir = symbols_root / version_id

    if symbol_dir.exists():
        print()
        print(f"⚠️ Symbols 目录已存在:")
        print(f"   {symbol_dir}")
        overwrite = input("是否删除旧 symbols 后重新构建？[Y/n]: ").strip().lower()

        if overwrite in ("", "y", "yes"):
            shutil.rmtree(symbol_dir)
        else:
            print("已取消构建。")
            sys.exit(0)

    symbol_dir.mkdir(parents=True, exist_ok=True)

    print_section("开始构建")
    print(f"工作目录: {project_root}")
    print(f"Symbols : {symbol_dir}")

    run_command(["flutter", "clean"], project_root)
    run_command(["flutter", "pub", "get"], project_root)

    run_command([
        "flutter",
        "build",
        "ipa",
        "--release",
        "--obfuscate",
        f"--split-debug-info={symbol_dir}",
    ], project_root)

    ipa_files = find_ipa_files(build_dir)

    print_section("IPA")
    if not ipa_files:
        print("❌ 未找到 IPA 文件")
        sys.exit(1)
    for file in ipa_files:
        print(f"✅ {file.relative_to(project_root)}")

    symbol_files = find_symbol_files(symbol_dir)

    print_section("Dart Symbols (--split-debug-info)")
    if not symbol_files:
        print("❌ 未找到 Dart .symbols 文件")
        sys.exit(1)
    for file in symbol_files:
        print(f"✅ {file.relative_to(project_root)}")

    dsym_files = find_dsym_files(build_dir)
    dsym_dir = get_dsyms_dir(build_dir)

    print_section("iOS dSYM")
    if not dsym_files or not dsym_dir:
        print("❌ 未找到 dSYM")
        sys.exit(1)

    for file in dsym_files:
        print(f"✅ {file.relative_to(project_root)}")

    print_dsym_uuids(dsym_files, project_root)
    upload_ok: Optional[bool] = None
    if firebase_app_id is not None:
        validate_crashlytics_uploader(crashlytics_uploader, project_root)
        upload_ok = upload_dsyms(
            firebase_app_id,
            dsym_dir,
            crashlytics_uploader,
            project_root,
        )

    print_section("构建结果")
    print(f"项目: {project_root}")
    print(f"版本: {version_name}+{build_number}")
    print(f"IPA: {build_dir / 'ios' / 'ipa'}")
    print(f"Dart Symbols: {symbol_dir}")

    archive = get_archive_dir(build_dir)
    if archive:
        print(f"Xcode Archive: {archive}")

    if upload_ok is None:
        print("Firebase Crashlytics dSYM Upload: ⏭️ 已跳过")
    else:
        print(
            "Firebase Crashlytics dSYM Upload: "
            + ("✅ 成功" if upload_ok else "❌ 失败")
        )

    if upload_ok is False:
        sys.exit(1)

    print()
    print("=" * 70)
    if upload_ok is None:
        print("✅ iOS Release 构建完成（已跳过 dSYM 上传）")
    else:
        print("✅ iOS Release 构建 + dSYM 上传完成")
    print("=" * 70)


if __name__ == "__main__":
    main()
