// 微客AI 自媒体全能工作台 · Windows 入口
// 无条件隐藏控制台黑窗（debug/release 一致）：诊断日志落 %APPDATA%\WeikeDigitalHuman\logs\，
// 不依赖 stdout。root 的 devtools 由 wry 按 debug_assertions 决定，根治靠 --release 出包。
#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

fn main() {
    weike_workbench_lib::run()
}
