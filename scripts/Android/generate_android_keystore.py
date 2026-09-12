#!/usr/bin/env python3
import getpass
import shutil
import subprocess
import sys
from pathlib import Path


VALIDITY_DAYS = "18918"


def check_keytool():
    keytool = shutil.which("keytool")
    if keytool:
        return keytool

    print("❌ 未找到 keytool。")
    print("请先确认 Java/JDK 已安装，并执行：")
    print("  java -version")
    print("  keytool -help")
    sys.exit(1)


def prompt_non_empty(prompt: str) -> str:
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("输入不能为空，请重新输入。")


def prompt_password(prompt: str) -> str:
    while True:
        value = getpass.getpass(prompt)
        if not value:
            print("密码不能为空，请重新输入。")
            continue
        if len(value) < 6:
            print("keytool 要求密码通常至少 6 位，请重新输入。")
            continue
        return value


def normalize_keystore_path(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()

    if path.suffix.lower() not in {".jks", ".keystore"}:
        path = path.with_suffix(".jks")

    return path.resolve()


def write_key_properties(
    properties_path: Path,
    keystore_path: Path,
    alias: str,
    store_password: str,
    key_password: str,
):
    content = (
        f"storePassword={store_password}\n"
        f"keyPassword={key_password}\n"
        f"keyAlias={alias}\n"
        f"storeFile={keystore_path}\n"
    )

    properties_path.write_text(content, encoding="utf-8")


def main():
    print("=" * 60)
    print("Android 签名生成工具")
    print("=" * 60)

    keytool = check_keytool()

    print("\n请输入 keystore 保存路径和文件名。")
    print("例如：~/Desktop/demo.keystore.jks")
    keystore_input = prompt_non_empty("Keystore 路径: ")
    keystore_path = normalize_keystore_path(keystore_input)

    alias = prompt_non_empty("Alias: ")

    store_password = prompt_password("Keystore 密码: ")
    confirm_store_password = getpass.getpass("再次输入 Keystore 密码: ")

    if store_password != confirm_store_password:
        print("❌ 两次输入的 Keystore 密码不一致。")
        sys.exit(1)

    print("\nKey 密码可以和 Keystore 密码一致。")
    key_password = getpass.getpass(
        "Key 密码（直接回车则使用 Keystore 密码）: "
    )

    if not key_password:
        key_password = store_password
    elif len(key_password) < 6:
        print("❌ Key 密码至少需要 6 位。")
        sys.exit(1)

    keystore_path.parent.mkdir(parents=True, exist_ok=True)

    if keystore_path.exists():
        answer = input(
            f"\n⚠️ 文件已存在：{keystore_path}\n是否覆盖？[y/N]: "
        ).strip().lower()

        if answer != "y":
            print("已取消。")
            sys.exit(0)

        keystore_path.unlink()

    cmd = [
        keytool,
        "-genkeypair",
        "-v",
        "-keystore", str(keystore_path),
        "-alias", alias,
        "-keyalg", "RSA",
        "-keysize", "2048",
        "-validity", VALIDITY_DAYS,
        "-storepass", store_password,
        "-keypass", key_password,
    ]

    print("\n正在生成 Android 签名...")
    print(f"Keystore: {keystore_path}")
    print(f"Alias:    {alias}")
    print(f"Validity: {VALIDITY_DAYS} days")
    print()

    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"\n❌ keytool 执行失败，退出码：{e.returncode}")
        sys.exit(e.returncode)

    properties_path = keystore_path.parent / "key.properties"

    if properties_path.exists():
        answer = input(
            f"\n⚠️ {properties_path} 已存在，是否覆盖？[y/N]: "
        ).strip().lower()

        if answer != "y":
            print("\n✅ Keystore 已生成。")
            print(f"   {keystore_path}")
            print("⚠️ key.properties 未覆盖。")
            return

    write_key_properties(
        properties_path=properties_path,
        keystore_path=keystore_path,
        alias=alias,
        store_password=store_password,
        key_password=key_password,
    )

    print("\n" + "=" * 60)
    print("✅ Android 签名生成完成")
    print("=" * 60)
    print(f"Keystore 文件:")
    print(f"  {keystore_path}")
    print()
    print(f"key.properties:")
    print(f"  {properties_path}")
    print()
    print("key.properties 内容格式：")
    print(f"  storePassword=******")
    print(f"  keyPassword=******")
    print(f"  keyAlias={alias}")
    print(f"  storeFile={keystore_path}")
    print()
    print("⚠️ 请妥善保存 keystore 和密码，不要提交到公共 Git 仓库。")


if __name__ == "__main__":
    main()
