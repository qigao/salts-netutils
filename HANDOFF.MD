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

## 远端退出后 ICE 连通性检查仍占用调用线程

Windows 上复现时，远端只收包而不应答，另一线程在 `ICE_STATE_CONNECTING` 期间调用
`ice_agent_close`。TurboMedia 的 SFU 因此在删除媒体会话时等到检查超时，健康检查也无法响应。
调用栈显示关闭方停在 `turbo_ice_owner_close`，检查方仍在 `run_connectivity_checks`。

跨线程关闭只会设置关闭请求并唤醒已登记的 CNet 等待。只有当前 ICE 所有者可以提交
`ICE_STATE_CLOSED` 并执行回调。检查循环从网络处理返回后必须观察关闭请求，
否则仅比较状态仍会看到 `ICE_STATE_CONNECTING`，并继续等待或重发。

在 0.1.8 源码 `180e9d5` 上运行 `slate test --preset tests --compiler llvm-mingw --targets test_ice`。
回归用例设置 4 秒连通性超时，修复前关闭耗时 3960 毫秒。修复后 49 项通过，
包括 1 秒内返回 `ICE_AGENT_ERROR_CLOSED` 和关闭回调仍在检查线程执行。完整 `tests` 通过 37 组。

## Linux 全新并行构建有时找不到 libcnet.so

在 Ubuntu 24.04 使用 Slate 0.1.26 和独立目录执行
`slate build --preset tests --platform linux-x64 --compiler clang`。
如果 `libSaltsICE.so` 已生成，链接 `turn_test` 却报告找不到 `libcnet.so`，
检查该可执行文件的链接输入和 `-rpath-link`。生成图里的运行库复制任务可能晚于链接。
已经有构建产物的目录和不同的并行顺序都会隐藏这个问题。

Slate 0.1.26 会从直接使用的共享 SDK 包推导链接时搜索目录。Linux 示例和测试显式私有依赖
相应的 CNet 或 Base 包。这样链接器能从 SDK 解析间接依赖，安装包不记录构建机路径。
同样的顺序问题在 LDAP 和负载均衡目标上复现。修正后全新构建完成 170 步，ICE 通过 49 项。

同次运行中，SNMP 畸形响应测试耗时 39 毫秒，超过原先用于丢包场景的 25 毫秒，
提前返回了超时。SNMPv3 的引擎时间窗口用例也曾在收到响应前超时。两个用例都需要
收到数据并返回响应错误，因此使用普通响应期限并检查对端发包成功。
丢包和重传仍使用短期限，生产超时语义不变。
