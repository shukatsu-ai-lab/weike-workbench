#!/usr/bin/env bash
# 本机 MSVC 工具链环境（工具链装在 C:\msvc，未写进系统环境，故显式导出）
# 用法：source ./msvc_env.sh && cargo +stable-x86_64-pc-windows-msvc <check|test|build>
# 注意：link.exe / rc.exe 是原生 Windows 程序，LIB/INCLUDE 必须 C:\ 形式，
#       不能用 MSYS 的 /c/ 形式（否则 LNK1181 找不到 kernel32.lib）
# 构成：MSVC 14.44.35207（cl/link/lib）+ Windows SDK 10.0.26100.0
#       （头文件 um/shared/ucrt + 333 个 lib + rc.exe）
# 已验证：cargo check 零错误；cargo test 31 passed / 0 failed
MSVC_ROOT='C:\msvc'
MSVC_VER='14.44.35207'
SDK_ROOT='C:\msvc\sdk-libs'
SDK_VER='10.0.26100.0'

export VC_BIN="$MSVC_ROOT\\VC\\Tools\\MSVC\\$MSVC_VER\\bin\\Hostx64\\x64"
export SDK_INC="$SDK_ROOT\\all\\c\\Include\\$SDK_VER"
export SDK_LIB="$SDK_ROOT\\x64\\c"

export PATH="/c/msvc/VC/Tools/MSVC/$MSVC_VER/bin/Hostx64/x64:/c/msvc/sdk-libs/all/c/bin/$SDK_VER/x64:$PATH"
export RC="$SDK_ROOT\\all\\c\\bin\\$SDK_VER\\x64\\rc.exe"
export INCLUDE="$SDK_INC\\um;$SDK_INC\\shared;$SDK_INC\\ucrt;$MSVC_ROOT\\VC\\Tools\\MSVC\\$MSVC_VER\\include"
export LIB="$SDK_LIB\\um\\x64;$SDK_LIB\\ucrt\\x64;$MSVC_ROOT\\VC\\Tools\\MSVC\\$MSVC_VER\\lib\\x64"
export LIBPATH="$LIB"
export CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER="$VC_BIN\\link.exe"
