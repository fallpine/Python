# Python 脚本使用说明

本目录收录 3 个用于 Flutter、iOS 和 Android 开发的辅助脚本。脚本建议使用 Python 3.10 或更高版本，可直接通过 `python3` 运行，不需要额外安装 Python 第三方库。

## 脚本总览

| 脚本 | 用途 | 运行平台 | 是否会修改数据 |
| --- | --- | --- | --- |
| `scripts/flutter_build_ios.py` | 构建 Flutter iOS Release IPA，保存混淆符号，并可上传 dSYM 到 Firebase Crashlytics | macOS | 会清理并重新生成项目构建产物 |
| `scripts/dev_cleanup.py` | 清理可重新生成的 Xcode、Android、Flutter、CocoaPods 和 SwiftPM 缓存 | macOS | 默认会直接删除列出的缓存目录 |
| `scripts/release_to_cocoapods.py` | 校验 Git/CocoaPods 环境并发布 podspec 到 CocoaPods Trunk | macOS | 正式模式会创建、推送 Git tag 并发布 Pod |

## 基本用法

进入脚本目录：

```bash
cd /Users/fbhdev/Desktop/Python
```

使用 Python 3 运行脚本：

```bash
python3 scripts/<脚本文件名>
```

也可以先添加执行权限，再直接运行：

```bash
chmod +x scripts/<脚本文件名>
./scripts/<脚本文件名>
```

## `flutter_build_ios.py`

### 用途

交互式构建 Flutter iOS Release IPA，并完成以下工作：

1. 读取 Flutter 项目 `pubspec.yaml` 中的版本号和构建号。
2. 执行 `flutter clean` 和 `flutter pub get`。
3. 使用代码混淆和 `--split-debug-info` 构建 IPA。
4. 检查 IPA、Dart `.symbols` 文件和 iOS dSYM 是否生成。
5. 在系统存在 `dwarfdump` 时检查 dSYM UUID。
6. 可选上传 dSYM 到 Firebase Crashlytics。

### 前置条件

- macOS 已安装并配置 Flutter，终端中可执行 `flutter`。
- Flutter 项目包含 `pubspec.yaml` 和 `ios/` 目录。
- iOS 签名、证书、Provisioning Profile 和 Xcode 构建环境已配置完成。
- 如需上传 Crashlytics dSYM，项目需已通过 CocoaPods 安装 Firebase Crashlytics，并能找到 `ios/Pods/FirebaseCrashlytics/upload-symbols`。

### 运行方法

脚本可以放在任意目录，无需在 Flutter 项目内运行：

```bash
python3 /Users/fbhdev/Desktop/Python/scripts/flutter_build_ios.py
```

运行后按提示输入：

- Flutter 项目根目录，例如 `/Users/mac/Desktop/demo` 或 `~/Desktop/demo`。
- Firebase Apple App ID，例如 `1:1234567890:ios:abcdef1234567890`。这不是 Bundle ID。
- 如果不需要上传 dSYM，可将 App ID 留空，然后输入 `y` 确认跳过。

### 实际执行的主要命令

```bash
flutter clean
flutter pub get
flutter build ipa --release --obfuscate --split-debug-info=<项目目录>/symbols/ios/<版本号_构建号>
```

如启用 Crashlytics 上传，还会执行：

```bash
ios/Pods/FirebaseCrashlytics/upload-symbols \
  -ai <Firebase Apple App ID> \
  -p ios \
  <dSYM 目录>
```

### 输出位置

- IPA：`<项目目录>/build/ios/ipa/`
- Xcode Archive：`<项目目录>/build/ios/archive/`
- Dart 混淆符号：`<项目目录>/symbols/ios/<版本号_构建号>/`

例如 `pubspec.yaml` 中版本为 `1.2.0+15` 时，符号目录为 `symbols/ios/1.2.0_15/`。

### 注意事项

- 脚本会执行 `flutter clean`，项目已有构建缓存会被清理。
- 如果对应版本的符号目录已经存在，脚本会询问是否删除旧目录；直接回车等同于确认删除。
- 请妥善保存 Dart `.symbols` 文件。混淆后的堆栈还原需要与发布版本匹配的符号文件。
- `upload-symbols` 返回成功只代表上传命令成功；最终仍需在 Firebase Console 的 Crashlytics 页面确认符号化结果。
- 脚本没有命令行参数，所有配置均在运行过程中交互输入。

## `dev_cleanup.py`

### 用途

统计或清理当前 macOS 用户目录下可重新生成的开发缓存，包括：

- Xcode DerivedData、Products 和 iOS DeviceSupport。
- Gradle caches、daemon 状态和 Android build cache。
- Android Studio 缓存。
- Dart/Flutter hosted 与 Git 包缓存、Flutter 工具缓存。
- CocoaPods 缓存和本地 Specs 仓库。
- Swift Package Manager 缓存。
- CoreSimulator 缓存，但不会删除模拟器设备和 App 数据。

脚本只处理源码中预设的缓存路径，不扫描或删除项目目录。

### 推荐：先预览

```bash
python3 scripts/dev_cleanup.py --dry-run
```

该模式只列出候选目录和预估大小，不删除任何文件。

### 正式清理

```bash
python3 scripts/dev_cleanup.py
```

### 参数

| 参数 | 说明 |
| --- | --- |
| `-h`、`--help` | 显示帮助信息 |
| `--dry-run` | 只预览待清理内容和预估大小，不执行删除 |

### 重要注意事项

- 不带 `--dry-run` 时，脚本会直接删除所有找到的候选缓存，不会逐项询问。
- 删除后，Xcode、Gradle、Flutter、CocoaPods 或 SwiftPM 可能需要重新下载依赖或重建索引，下一次构建会更慢。
- 显示的释放空间是删除前统计的预估值，可能与磁盘实际增加的可用空间略有差异。
- 部分正在使用或权限不足的目录可能删除失败；脚本会在摘要中列出失败项，并返回非零退出码。

## `release_to_cocoapods.py`

### 用途

自动执行 CocoaPods 官方 Trunk 发布流程。脚本会：

1. 查找或读取指定的 `.podspec` 文件。
2. 使用 CocoaPods 解析 podspec，并读取 `name`、`version` 和实际的 `source.tag`。
3. 检查 `git`、`pod`、Git 仓库状态和 CocoaPods Trunk 登录状态。
4. 确认当前分支工作区干净、已配置上游分支且与远端完全同步。
5. 校验本地与远端 Git tag 是否指向当前提交。
6. 预演模式执行 `pod spec lint --quick`。
7. 正式模式展示发布信息并确认，随后补齐 tag、执行完整 lint 和 `pod trunk push`。

### 前置条件

- 已安装 Git 和 CocoaPods，终端中可执行 `git`、`pod`。
- 已登录 CocoaPods Trunk，可使用 `pod trunk me` 检查。
- podspec 所在目录必须是 Git 仓库。
- 当前分支必须配置上游分支，工作区无未提交修改，并与远端完全同步。
- podspec 中包含可解析的名称、版本和 Git source tag；例如 `s.source = { :git => '...', :tag => 'v1.2.3' }`。

### 推荐：先预演

在 Pod 项目目录运行：

```bash
python3 /Users/fbhdev/Desktop/Python/scripts/release_to_cocoapods.py --dry-run
```

`--dry-run` 会检查环境、Git 状态、Trunk 登录和 tag 状态，并执行 `pod spec lint --quick`。该模式不会创建或推送 tag，不会下载、构建源码，也不会发布 Pod。

### 正式发布

当前目录只有一个 podspec 时：

```bash
python3 /Users/fbhdev/Desktop/Python/scripts/release_to_cocoapods.py
```

当前目录有多个 podspec 时，脚本会提示选择。也可以显式指定文件：

```bash
python3 /Users/fbhdev/Desktop/Python/scripts/release_to_cocoapods.py \
  --podspec MyLibrary.podspec
```

输出详细命令日志：

```bash
python3 /Users/fbhdev/Desktop/Python/scripts/release_to_cocoapods.py \
  --podspec MyLibrary.podspec \
  --verbose
```

### 参数

| 参数 | 说明 |
| --- | --- |
| `-h`、`--help` | 显示帮助信息 |
| `--podspec <路径>` | 指定 podspec；不传时只在当前目录的第一层查找 |
| `--dry-run` | 执行环境、仓库、登录、tag 和 quick lint 检查，不修改或发布 |
| `--verbose` | 实时输出子命令日志，并让 Pod 校验/发布命令使用 `--verbose` |
| `--yes` | 跳过正式发布前的交互确认，适用于明确授权的 CI 或无人值守流程 |

### Warning 处理

如果 `pod spec lint` 或 `pod trunk push` 因 warning 未通过，脚本会展示原始输出，并询问是否使用 `--allow-warnings` 重试。只有输入 `y` 或 `yes` 才会继续。

### 重要注意事项

- 正式模式会先展示 Pod、版本、tag、分支、提交和远端；输入 `y` 或 `yes` 后才会继续，也可显式使用 `--yes`。
- tag 使用 CocoaPods 解析后的 `source.tag`，因此支持 `v1.2.3` 等与版本号不同的形式。
- 已存在的本地和远端 tag 必须指向当前提交；只存在于本地且指向正确时，脚本会补推远端。
- 正式模式会先确保远端 tag 可访问，再执行完整 `pod spec lint`。如果 lint 或发布失败，脚本会报告已经发生的 tag 变更，但不会自动回滚。
- CocoaPods Trunk 发布通常不可撤销。正式运行前应先确认版本号、源码地址、许可证和依赖配置正确。
- `--dry-run` 仅执行 `pod spec lint --quick`，不能替代正式模式中的源码下载和构建校验。
- 如果当前目录没有指定的 podspec，可通过 `--podspec` 传入相对路径或绝对路径。

## 常用检查命令

查看参数帮助：

```bash
python3 scripts/dev_cleanup.py --help
python3 scripts/release_to_cocoapods.py --help
```

检查脚本是否存在 Python 语法错误：

```bash
python3 -m py_compile \
  scripts/flutter_build_ios.py \
  scripts/dev_cleanup.py \
  scripts/release_to_cocoapods.py
```
