# 构建排障

## re2c 和 Lemon 宿主路径

从 vcpkg-cache 的恢复回执取 `root`，分别设置
`SALTSNET_RE2C_ROOT` 和 `LEMON_ROOT`。Android 交叉构建使用宿主机的
re2c 和 Lemon，以及目标 ABI 的 SDK。Lemon 还依赖同一 payload 中的
`share/lemon/lempar.c`。用 `slate doctor --preset tests` 检查变量来源。
VS Code 已打开的窗口会把启动时的环境传给 Slate，仓库专用的
`SALTSNET_RE2C_ROOT` 避免继承其他项目的 `RE2C_ROOT`。

用 `slate tool query --build-dir <dir> -- <absolute-parser.c>` 检查生成边。
实际 Ninja 图中，ASN.1 的 `parser.c` 依赖 `parser.y`、`lempar.c`
及 Lemon 可执行文件。Lemon 包版本见 [锁文件](slates/lemon.lock.json)。

## SNMP ASN.1 头文件搜索顺序

当 `mib_compiler.c` 或 `scanner.re` 编译报 `g_parse_state` 未声明时，
检查所选构建目录的 `compile_commands.json`。SaltsBase SDK 和
`snmp/asn1/include` 都提供 `ast.h`、`mib_compiler.h`。
SNMP Support 把本模块的头文件目标列为第一个公开依赖，使其优先。
用 `slate gen --preset release --explain saltsnet_snmp_support` 检查顺序。

MIME 同样把仓库内的 `uri_parser` 放在 Base SDK 之前。两个 SDK 头文件
使用相同的 `uri_parser.h` 文件名，声明的 `uri_t` 结构不同。

## 安装和验证 SDK

遇到 `SDK export has no install mapping` 时，检查 SaltsNet 自有头文件目录和
静态链接依赖的 `install` 映射。Base、CNet 和 CMeta 的公开包由
`dependencyVersions` 记录准确版本，消费方从原 SDK 加载这些包。
SaltsNet 自有 ASN.1 和 URI 头文件按现有模块的顺序参与编译。

选择 `sdk-tests` 或 `msvc-sdk-tests`，并点名 `installed_saltsnet_c11` 和
`installed_saltsnet_cpp17`，用解包后的 `SALTSNET_ROOT` 验证实际交付物。
这两个 preset 的测试图省略源码共享库，防止 Slate 把导入的 DLL 或 SO 暂存到
同名构建产物的位置。LLVM-MinGW 的 C++ 运行库由使用它的测试目标暂存。

## Linux 加载 SaltsCNet 的加密库

SaltsCNet 0.1.25 的 Linux `libcnet.so` 依赖同目录的
`libsalts_crypto.so`。遇到 `error while loading shared libraries` 时，
用 `readelf -d` 核对链接产物的 `NEEDED` 和 `RUNPATH`。ELF 加载器用
`RUNPATH` 查找当前对象的直接依赖。Slate 把 Crypto 链入 Linux 的
CNet 使用方，并将 `--no-as-needed` 限制在 Crypto 库本身，使构建树与
安装 SDK 都可以从该使用方的相对路径加载 Crypto。
