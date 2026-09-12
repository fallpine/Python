#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

LINE_WIDTH = 78

def print_section(title: str) -> None:
    print()
    print("=" * LINE_WIDTH)
    print(title)
    print("=" * LINE_WIDTH)

def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m {seconds:02d}s"

def ask_project_root() -> Path:
    print_section("Flutter 项目")
    print("请输入 Flutter 项目根目录")
    print("示例: /Users/fbhdev/Desktop/demo")
    print("也支持输入 ~/Desktop/demo")
    print()

    while True:
        raw_path = input("Flutter 项目根目录: ").strip().strip("'\"")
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
        if not (project_root / "pubspec.yaml").exists():
            print("❌ 该目录下没有 pubspec.yaml，请输入 Flutter 项目根目录。")
            continue
        if not (project_root / "android").is_dir():
            print("❌ 当前 Flutter 项目没有 android 目录。")
            continue

        print(f"\n✅ Flutter 项目: {project_root}")
        return project_root

def ask_build_type() -> str:
    print_section("选择 Android 构建类型")
    print("1. APK")
    print("2. AAB（Google Play）")
    print("3. APK + AAB")
    while True:
        choice = input("\n请选择 [1/2/3，默认 1]: ").strip()
        if choice in ("", "1"):
            return "apk"
        if choice == "2":
            return "aab"
        if choice == "3":
            return "both"
        print("⚠️ 请输入 1、2 或 3。")

def ask_verbose() -> bool:
    print_section("构建日志")
    print("开启 verbose 后，会尽量输出 Flutter / Gradle / Android 的详细构建过程。")
    print("日志会非常多，但更方便观察进度和排查错误。")
    value = input("\n是否开启详细日志？[Y/n]: ").strip().lower()
    return value in ("", "y", "yes")

def command_exists(command: str) -> bool:
    return shutil.which(command) is not None

def get_flutter_version(pubspec_path: Path) -> Tuple[str, str]:
    content = pubspec_path.read_text(encoding="utf-8")
    match = re.search(r"^version:\s*([^\s+]+)(?:\+([^\s]+))?", content, re.MULTILINE)
    if not match:
        print("❌ pubspec.yaml 中未找到 version 字段")
        sys.exit(1)
    return match.group(1), match.group(2) or "0"

def get_java_version() -> Optional[str]:
    if not command_exists("java"):
        return None
    try:
        result = subprocess.run(
            ["java", "-version"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
        )
        output = (result.stdout or "").strip()
        return output.splitlines()[0] if output else None
    except Exception:
        return None

def run_command(
    command: List[str],
    project_root: Path,
    title: str,
    verbose: bool,
    exit_on_error: bool = True,
) -> int:
    print_section(title)
    print(f"> {' '.join(str(x) for x in command)}")
    print(f"  cwd: {project_root}")
    print("-" * LINE_WIDTH)
    if verbose:
        print("下面为实时输出，左侧 [时间] 为当前命令已运行时长。\n")
    else:
        print("执行中……")

    start = time.monotonic()
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    try:
        process = subprocess.Popen(
            [str(x) for x in command],
            cwd=str(project_root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            universal_newlines=True,
        )
    except FileNotFoundError:
        print(f"❌ 找不到命令: {command[0]}")
        if exit_on_error:
            sys.exit(1)
        return 1

    assert process.stdout is not None
    output_lines = []
    for raw_line in iter(process.stdout.readline, ""):
        line = raw_line.rstrip("\n")
        elapsed = format_duration(time.monotonic() - start)
        formatted_line = f"[{elapsed:>9}] {line}"
        if verbose:
            print(formatted_line, flush=True)
        else:
            output_lines.append(formatted_line)

    process.stdout.close()
    code = process.wait()
    elapsed = format_duration(time.monotonic() - start)

    print("\n" + "-" * LINE_WIDTH)
    if code == 0:
        print(f"✅ 命令执行完成，用时 {elapsed}")
    else:
        if not verbose and output_lines:
            print("命令输出:\n")
            print("\n".join(output_lines))
            print("\n" + "-" * LINE_WIDTH)
        print(f"❌ 命令执行失败，退出码: {code}，用时 {elapsed}")
        if exit_on_error:
            sys.exit(code)
    return code

def find_android_sdk() -> Optional[Path]:
    candidates = []
    if os.environ.get("ANDROID_HOME"):
        candidates.append(Path(os.environ["ANDROID_HOME"]).expanduser())
    if os.environ.get("ANDROID_SDK_ROOT"):
        candidates.append(Path(os.environ["ANDROID_SDK_ROOT"]).expanduser())
    candidates += [
        Path.home() / "Library" / "Android" / "sdk",
        Path.home() / "Android" / "Sdk",
    ]
    for path in candidates:
        if path.is_dir():
            return path.resolve()
    return None

def version_key(name: str):
    result = []
    for part in re.split(r"([0-9]+)", name):
        result.append((0, int(part)) if part.isdigit() else (1, part.lower()))
    return result

def find_apksigner() -> Optional[Path]:
    direct = shutil.which("apksigner")
    if direct:
        return Path(direct).resolve()

    sdk = find_android_sdk()
    if not sdk:
        return None

    build_tools = sdk / "build-tools"
    if not build_tools.is_dir():
        return None

    versions = sorted(
        [p for p in build_tools.iterdir() if p.is_dir()],
        key=lambda p: version_key(p.name),
        reverse=True,
    )
    for version_dir in versions:
        candidate = version_dir / "apksigner"
        if candidate.is_file():
            return candidate.resolve()
    return None

def find_jarsigner() -> Optional[Path]:
    direct = shutil.which("jarsigner")
    if direct:
        return Path(direct).resolve()

    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home).expanduser() / "bin" / "jarsigner"
        if candidate.is_file():
            return candidate.resolve()
    return None

def read_key_properties(android_dir: Path) -> Optional[dict]:
    path = android_dir / "key.properties"
    if not path.is_file():
        return None

    values = {}
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
        return values
    except Exception:
        return None

def print_signing_config(android_dir: Path) -> None:
    print_section("Android Release 签名配置")
    properties_path = android_dir / "key.properties"
    props = read_key_properties(android_dir)

    if not props:
        print(f"⚠️ 未读取到: {properties_path}")
        print("请确认 release signingConfig 已正确配置。")
        return

    print(f"✅ key.properties: {properties_path}")
    print(f"Key Alias      : {props.get('keyAlias', '⚠️ 未配置')}")

    store_file = props.get("storeFile")
    if store_file:
        store_path = Path(store_file).expanduser()
        if not store_path.is_absolute():
            store_path = (android_dir / store_path).resolve()
        print(f"Keystore       : {store_path}")
        print(f"Keystore File  : {'✅ 存在' if store_path.exists() else '❌ 不存在'}")
    else:
        print("Keystore       : ⚠️ 未配置 storeFile")

    print("Passwords      : ******（已隐藏）")

def prepare_symbol_dir(project_root: Path, version_id: str) -> Path:
    symbol_dir = project_root / "symbols" / "android" / version_id
    if symbol_dir.exists():
        print(f"\n⚠️ Symbols 目录已存在:\n   {symbol_dir}")
        overwrite = input("是否删除旧 symbols 后重新构建？[Y/n]: ").strip().lower()
        if overwrite in ("", "y", "yes"):
            shutil.rmtree(symbol_dir)
        else:
            print("已取消构建。")
            sys.exit(0)

    symbol_dir.mkdir(parents=True, exist_ok=True)
    return symbol_dir

def find_apks(build_dir: Path) -> List[Path]:
    files = []
    for root in [
        build_dir / "app" / "outputs" / "flutter-apk",
        build_dir / "app" / "outputs" / "apk",
    ]:
        if root.exists():
            files.extend(root.rglob("*.apk"))
    return sorted(set(p.resolve() for p in files if p.is_file()))

def find_aabs(build_dir: Path) -> List[Path]:
    root = build_dir / "app" / "outputs" / "bundle"
    if not root.exists():
        return []
    return sorted(set(p.resolve() for p in root.rglob("*.aab") if p.is_file()))

def find_symbol_files(symbol_dir: Path) -> List[Path]:
    files = []
    for pattern in ("*.symbols", "*.map", "*.json"):
        files.extend(symbol_dir.rglob(pattern))
    return sorted(set(p.resolve() for p in files if p.is_file()))

def format_size(path: Path) -> str:
    value = float(path.stat().st_size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{path.stat().st_size} B"

def verify_apk(
    apk: Path,
    apksigner: Optional[Path],
    project_root: Path,
    verbose: bool,
) -> bool:
    print_section(f"APK 签名验证: {apk.name}")
    if not apksigner:
        print("⚠️ 未找到 apksigner，跳过 APK 签名验证。")
        return False

    if verbose:
        print(f"apksigner: {apksigner}\n")
    result = subprocess.run(
        [str(apksigner), "verify", "--verbose", "--print-certs", str(apk)],
        cwd=str(project_root),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    if result.stdout and (verbose or result.returncode != 0):
        print(result.stdout.strip())

    if result.returncode == 0:
        print("\n✅ APK 签名验证通过")
        return True

    print(f"\n❌ APK 签名验证失败，退出码: {result.returncode}")
    return False

def verify_aab(
    aab: Path,
    jarsigner: Optional[Path],
    project_root: Path,
    verbose: bool,
) -> bool:
    print_section(f"AAB 签名验证: {aab.name}")
    if not jarsigner:
        print("⚠️ 未找到 jarsigner，跳过 AAB 签名验证。")
        return False

    if verbose:
        print(f"jarsigner: {jarsigner}\n")
    result = subprocess.run(
        [
            str(jarsigner),
            "-J-Duser.language=en",
            "-J-Duser.country=US",
            "-verify",
            "-certs",
            str(aab),
        ],
        cwd=str(project_root),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    output = (result.stdout or "").lower()

    # jarsigner 即使发现未签名的 JAR 也可能返回 0，因此还需要
    # 确认完整的验证成功行。固定英文输出后，可避免系统语言影响解析。
    verified = re.search(r"(?m)^\s*jar verified\.\s*$", output) is not None
    unsigned = re.search(r"(?m)^\s*jar is unsigned\.\s*$", output) is not None
    succeeded = result.returncode == 0 and verified and not unsigned

    if result.stdout and (verbose or not succeeded):
        print(result.stdout.strip())

    if succeeded:
        print("\n✅ AAB 签名验证通过")
        return True

    print(f"\n❌ AAB 签名验证未通过，退出码: {result.returncode}")
    return False

def build_command(kind: str, symbol_dir: Path, verbose: bool) -> List[str]:
    command = [
        "flutter",
        "build",
        "apk" if kind == "apk" else "appbundle",
        "--release",
        "--obfuscate",
        f"--split-debug-info={symbol_dir}",
    ]
    if verbose:
        command.append("--verbose")
    return command

def main() -> None:
    print_section("Flutter Android Release Build")
    project_root = ask_project_root()

    pubspec_path = project_root / "pubspec.yaml"
    android_dir = project_root / "android"
    build_dir = project_root / "build"

    if not command_exists("flutter"):
        print("❌ 找不到 flutter 命令，请先配置 Flutter PATH。")
        sys.exit(1)

    version_name, build_number = get_flutter_version(pubspec_path)
    version_id = f"{version_name}_{build_number}"
    build_type = ask_build_type()
    verbose = ask_verbose()

    print_section("构建环境")
    print(f"Project Root : {project_root}")
    print(f"Script Path  : {Path(__file__).resolve()}")
    print(f"Version      : {version_name}")
    print(f"Build Number : {build_number}")
    print(f"Build ID     : {version_id}")
    print(f"Build Type   : {build_type.upper()}")
    print(f"Verbose      : {'ON' if verbose else 'OFF'}")

    java_version = get_java_version()
    if java_version:
        print(f"Java          : {java_version}")
        if re.search(r'[" ]25(?:\.|")', java_version):
            print("⚠️ 检测到 Java 25；若 Gradle 报仅显示 25.0.x 的错误，建议改用 JDK 21。")

    sdk = find_android_sdk()
    apksigner = find_apksigner()
    jarsigner = find_jarsigner()

    print(f"Android SDK   : {sdk if sdk else '⚠️ 未找到'}")
    print(f"apksigner     : {apksigner if apksigner else '⚠️ 未找到'}")
    print(f"jarsigner     : {jarsigner if jarsigner else '⚠️ 未找到'}")

    print_signing_config(android_dir)
    symbol_dir = prepare_symbol_dir(project_root, version_id)

    print_section("本次构建")
    print(f"工作目录      : {project_root}")
    print(f"Dart Symbols : {symbol_dir}")
    print("\n流程:")
    print("  1. flutter clean")
    print("  2. flutter pub get")
    if build_type in ("apk", "both"):
        print("  3. Release APK")
    if build_type in ("aab", "both"):
        print("  4. Release AAB")
    print("  5. 检查产物")
    print("  6. 验证签名")

    total_start = time.monotonic()

    run_command(
        ["flutter", "clean"],
        project_root,
        "1/6 Flutter Clean",
        verbose=verbose,
    )
    run_command(
        ["flutter", "pub", "get"],
        project_root,
        "2/6 Flutter Pub Get",
        verbose=verbose,
    )

    if build_type in ("apk", "both"):
        run_command(
            build_command("apk", symbol_dir, verbose),
            project_root,
            "3/6 构建 Release APK",
            verbose=verbose,
        )

    if build_type in ("aab", "both"):
        run_command(
            build_command("aab", symbol_dir, verbose),
            project_root,
            "4/6 构建 Release AAB",
            verbose=verbose,
        )

    print_section("5/6 检查构建产物")
    apks = [p for p in find_apks(build_dir) if "release" in p.name.lower()]
    aabs = [p for p in find_aabs(build_dir) if "release" in p.name.lower()]

    if build_type in ("apk", "both"):
        if not apks:
            print("❌ 未找到 Release APK")
            sys.exit(1)
        print("APK:")
        for apk in apks:
            print(f"✅ {apk}")
            print(f"   Size: {format_size(apk)}")

    if build_type in ("aab", "both"):
        if not aabs:
            print("❌ 未找到 Release AAB")
            sys.exit(1)
        print("\nAAB:")
        for aab in aabs:
            print(f"✅ {aab}")
            print(f"   Size: {format_size(aab)}")

    print("\nDart Symbols:")
    symbol_files = find_symbol_files(symbol_dir)
    if symbol_files:
        for file in symbol_files:
            print(f"✅ {file}")
    else:
        print(f"⚠️ 未找到常见 symbols 文件，请检查: {symbol_dir}")

    print_section("6/6 Release 签名验证")
    apk_verify_results = []
    aab_verify_results = []

    for apk in apks if build_type in ("apk", "both") else []:
        apk_verify_results.append(
            (apk, verify_apk(apk, apksigner, project_root, verbose=verbose))
        )

    for aab in aabs if build_type in ("aab", "both") else []:
        aab_verify_results.append(
            (aab, verify_aab(aab, jarsigner, project_root, verbose=verbose))
        )

    print_section("构建结果")
    print(f"项目          : {project_root}")
    print(f"版本          : {version_name}+{build_number}")
    print(f"构建类型      : {build_type.upper()}")
    print(f"总用时        : {format_duration(time.monotonic() - total_start)}")
    print(f"Dart Symbols : {symbol_dir}")

    if apks:
        print("\nAPK:")
        for apk in apks:
            print(f"  ✅ {apk} ({format_size(apk)})")

    if aabs:
        print("\nAAB:")
        for aab in aabs:
            print(f"  ✅ {aab} ({format_size(aab)})")

    if apk_verify_results:
        print("\nAPK Signing:")
        for apk, ok in apk_verify_results:
            print(f"  {'✅' if ok else '⚠️'} {apk.name}")

    if aab_verify_results:
        print("\nAAB Signing:")
        for aab, ok in aab_verify_results:
            print(f"  {'✅' if ok else '⚠️'} {aab.name}")

    print()
    print("=" * LINE_WIDTH)
    print("✅ Android Release 构建完成")
    print("=" * LINE_WIDTH)

if __name__ == "__main__":
    main()
