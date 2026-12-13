//! 微客AI 自媒体全能工作台 · Tauri 2 外壳入口。
//!
//! 职责：窗口/托盘/单实例/系统能力；渲染与云端调用全部桥接给 Python worker。
//! 红线：客户端零密钥；不做平台 Cookie 与全自动代发；不做语音播报、不动系统音量。

mod audio_rec;
mod diag;
mod history;
mod license;
mod publish;
mod updater;
mod worker;

use serde_json::{json, Value};
use std::fs;
use std::sync::Mutex;
use std::time::Duration;
use tauri::{Manager, State};
use worker::WorkerHandle;

pub struct AppState {
    pub worker: WorkerHandle,
    pub db: Mutex<rusqlite::Connection>,
    pub http: reqwest::blocking::Client,
    pub recorder: audio_rec::Recorder,
}

// cpal::Stream 内部是平台句柄（Win32 WASAPI），跨线程 stop 安全；
// 所有字段访问都经外层 Mutex 串行化，因此 AppState 作为 Tauri 全局 state 是线程安全的。
unsafe impl Send for AppState {}
unsafe impl Sync for AppState {}

impl AppState {
    fn new() -> Result<Self, String> {
        let dir = license::appdata_dir();
        fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        // 缺陷③修复：版本号不再硬编码（曾写死 3.1.2 导致日志与实际包版本对不上），
        // 统一取 Cargo.toml 的 CARGO_PKG_VERSION，与 app_version()/tauri.conf 同源。
        diag::write_log("boot", &format!("WeikeWorkbench {} starting", env!("CARGO_PKG_VERSION")));

        let db = history::open_db(&dir.join("workbench.db"))?;
        let mut worker = WorkerHandle::new();
        if let Err(e) = worker.start() {
            // 内核暂不可用不阻断窗口；前端首次 worker_call 会触发重连
            diag::write_log("worker", &format!("初始化失败：{}", e));
        }
        let http = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(30))
            .build()
            .map_err(|e| e.to_string())?;
        Ok(Self {
            worker,
            db: Mutex::new(db),
            http,
            recorder: audio_rec::Recorder::new(),
        })
    }
}

// ── 通用渲染桥 ──────────────────────────────────────────────

/// 前端统一走这个 command 调 Python worker 的全部 HTTP 接口。
/// 连接失败自动重建一次 worker（覆盖崩溃/被安全软件杀掉场景）。
///
/// 卡顿修复（3.1.5）：旧版是**同步 command**，`reqwest::blocking` 直接在主线程跑，
/// 一次 refreshState（api_state 串行打 5~6 个网络往返，实测 659ms）就把整个窗口冻结
/// 0.6s+，期间点击/输入/切页全无响应——这是「实际操作很卡顿」的主因。
/// 现把「阻塞 HTTP + 崩溃重建」整段放进 `spawn_blocking`（tokio 专用阻塞线程池，
/// 不占用异步 worker 线程，避免长时间阻塞饿死其它命令）；主线程只剩渲染，
/// HTTP 往返期间界面照常可点、可切页、可弹原生对话框。
#[tauri::command]
async fn worker_call(
    app: tauri::AppHandle,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<AppState>>();
        // 只借锁取连接快照，HTTP 往返期间不持 AppState 锁。
        let conn = state.lock().map_err(|_| "状态锁被占用".to_string())?.worker.conn();
        match conn.call(&method, &path, body.clone()) {
            Ok(v) => Ok(v),
            Err(first) => {
                diag::write_log("worker", &format!("call {} {} 失败，尝试重建：{}", method, path, first));
                let mut st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
                match st.worker.restart() {
                    Ok(()) => st.worker.call(&method, &path, body).map_err(|e| format!("重建后仍失败：{}", e)),
                    Err(e) => Err(format!("{}；重建失败：{}", first, e)),
                }
            }
        }
    })
    .await
    .map_err(|e| format!("渲染桥调度失败：{}", e))?
}

#[tauri::command(async)]
fn worker_alive(state: State<'_, Mutex<AppState>>) -> bool {
    state.lock().map(|st| st.worker.is_alive()).unwrap_or(false)
}

// ── 激活 / 机器码（Rust 本地，毫秒级，无需等 worker）────────

#[tauri::command(async)]
fn get_machine_code() -> String {
    license::get_machine_code()
}

#[tauri::command(async)]
fn get_license_state() -> Value {
    json!({
        "activated": license::is_activated(),
        "machine_code": license::get_machine_code(),
        "tail": license::tail(),
    })
}

#[tauri::command(async)]
fn activate_license(key: String) -> Result<Value, String> {
    match license::activate(&key) {
        Ok(()) => Ok(json!({"ok": true, "msg": "永久授权已生效"})),
        Err(e) => Ok(json!({"ok": false, "msg": e})),
    }
}

// ── 原生文件对话框（替代有 Bug 的 pywebview FOLDER_DIALOG）──

#[tauri::command]
async fn pick_images(app: tauri::AppHandle, multi: bool) -> Result<Value, String> {
    // 卡顿修复（3.1.5）：blocking_pick_* 会阻塞到用户选完（可能数分钟），
    // 旧版同步 command 在主线程跑 → 文件框打开期间整个窗口冻结。
    // 放进 spawn_blocking：主线程照常渲染，只有对话框本身是模态的（原生行为）。
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let dlg = app.dialog().file().add_filter("图片", &["png", "jpg", "jpeg", "webp"]);
        if multi {
            let files = dlg.blocking_pick_files().unwrap_or_default();
            let paths: Vec<String> = files.iter().map(|p| p.to_string()).collect();
            Ok(json!({"ok": !paths.is_empty(), "paths": paths}))
        } else {
            match dlg.blocking_pick_file() {
                Some(p) => Ok(json!({"ok": true, "path": p.to_string()})),
                None => Ok(json!({"ok": false, "path": ""})),
            }
        }
    })
    .await
    .map_err(|e| format!("对话框调度失败：{}", e))?
}

#[tauri::command]
async fn pick_audio(app: tauri::AppHandle) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let dlg = app.dialog().file().add_filter("音频", &["wav", "mp3", "m4a"]);
        match dlg.blocking_pick_file() {
            Some(p) => Ok(json!({"ok": true, "path": p.to_string()})),
            None => Ok(json!({"ok": false, "path": ""})),
        }
    })
    .await
    .map_err(|e| format!("对话框调度失败：{}", e))?
}

/// 批5 实景混剪：多选本地视频素材（手机实拍/相机片段）。
#[tauri::command]
async fn pick_videos(app: tauri::AppHandle) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let dlg = app
            .dialog()
            .file()
            .add_filter("视频", &["mp4", "mov", "m4v", "avi", "mkv", "webm"]);
        let files = dlg.blocking_pick_files().unwrap_or_default();
        let paths: Vec<String> = files.iter().map(|p| p.to_string()).collect();
        Ok(json!({"ok": !paths.is_empty(), "paths": paths}))
    })
    .await
    .map_err(|e| format!("对话框调度失败：{}", e))?
}

/// WP17 讲义课件：选一个 PPTX / PDF 课件（单选）。
#[tauri::command]
async fn pick_lecture(app: tauri::AppHandle) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let dlg = app
            .dialog()
            .file()
            .add_filter("课件", &["pptx", "pdf"]);
        match dlg.blocking_pick_file() {
            Some(p) => Ok(json!({"ok": true, "path": p.to_string()})),
            None => Ok(json!({"ok": false, "path": ""})),
        }
    })
    .await
    .map_err(|e| format!("对话框调度失败：{}", e))?
}

/// 选输出目录（设置里改"成片存哪"）。可写性由 Python 侧 settings.save 复核。
/// initial：上次位置（目录或其中文件的路径），存在则作为对话框起始目录。
#[tauri::command]
async fn pick_folder(app: tauri::AppHandle, initial: Option<String>) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let mut dlg = app.dialog().file();
        if let Some(s) = initial.map(|v| v.trim().to_string()).filter(|v| !v.is_empty()) {
            let p = std::path::Path::new(&s);
            let dir = if p.is_dir() {
                p.to_path_buf()
            } else {
                p.parent().map(|x| x.to_path_buf()).unwrap_or_default()
            };
            if !dir.as_os_str().is_empty() && dir.exists() {
                dlg = dlg.set_directory(dir);
            }
        }
        match dlg.blocking_pick_folder() {
            Some(p) => Ok(json!({"ok": true, "path": p.to_string()})),
            None => Ok(json!({"ok": false, "path": ""})),
        }
    })
    .await
    .map_err(|e| format!("对话框调度失败：{}", e))?
}

// ── 录音（cpal，16kHz mono）─────────────────────────────────

#[tauri::command(async)]
fn rec_start(state: State<'_, Mutex<AppState>>, path: String) -> Result<Value, String> {
    let mut st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    // 前端传空串时落到 %TEMP%\WeikeClone\wktb_rec_<时间戳>.wav，
    // 每次录音唯一文件名；否则第二次短录音会覆盖上一次的好音频。
    let out = if path.trim().is_empty() {
        let dir = std::env::temp_dir().join("WeikeClone");
        fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let tag = chrono::Local::now().format("%Y%m%d%H%M%S%3f").to_string();
        dir.join(format!("wktb_rec_{}.wav", tag))
    } else {
        std::path::PathBuf::from(&path)
    };
    let shown = out.to_string_lossy().into_owned();
    st.recorder.start(&out)?;
    Ok(json!({"ok": true, "path": shown}))
}

#[tauri::command(async)]
fn rec_stop(state: State<'_, Mutex<AppState>>) -> Result<Value, String> {
    let mut st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    let (path, seconds) = st.recorder.stop()?;
    Ok(json!({"ok": true, "path": path, "seconds": seconds}))
}

#[tauri::command(async)]
fn rec_level(state: State<'_, Mutex<AppState>>) -> Result<f32, String> {
    let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    Ok(st.recorder.level())
}

// ── 草稿箱 / 历史 ───────────────────────────────────────────

#[tauri::command(async)]
fn history_list(state: State<'_, Mutex<AppState>>, limit: i64) -> Result<Vec<history::Project>, String> {
    let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    let db = st.db.lock().map_err(|_| "数据库锁被占用".to_string())?;
    history::list_projects(&db, limit)
}

#[tauri::command(async)]
fn history_save(state: State<'_, Mutex<AppState>>, project: history::Project) -> Result<i64, String> {
    let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    let db = st.db.lock().map_err(|_| "数据库锁被占用".to_string())?;
    history::save_project(&db, &project)
}

#[tauri::command(async)]
fn history_delete(state: State<'_, Mutex<AppState>>, id: i64) -> Result<(), String> {
    let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
    let db = st.db.lock().map_err(|_| "数据库锁被占用".to_string())?;
    history::delete_project(&db, id)
}

// ── 更新 ────────────────────────────────────────────────────

#[tauri::command]
async fn check_update(app: tauri::AppHandle) -> Result<Value, String> {
    // 阻塞 HTTP（reqwest::blocking）：同 worker_call，放阻塞线程池，不冻主线程
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<AppState>>();
        let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
        updater::check_version(&st.http)
    })
    .await
    .map_err(|e| format!("更新检查调度失败：{}", e))?
}

#[tauri::command]
async fn apply_hotfix_cmd(app: tauri::AppHandle, hotfix: Value) -> Result<String, String> {
    // 下载 + 验签 + 解压整段可能数秒~数十秒，必须在阻塞线程池跑
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<AppState>>();
        let st = state.lock().map_err(|_| "状态锁被占用".to_string())?;
        let result = updater::apply_hotfix(&st.http, &hotfix, env!("CARGO_PKG_VERSION"));
        diag::write_log("updater", &format!("hotfix: {:?}", result));
        result
    })
    .await
    .map_err(|e| format!("热更调度失败：{}", e))?
}

// ── 半自动发布辅助（复制 / 打开官方后台 / 定位文件）────────

#[tauri::command(async)]
fn publish_platforms() -> Vec<publish::Platform> {
    publish::platforms()
}

#[tauri::command(async)]
fn publish_copy(text: String) -> Result<(), String> {
    publish::copy_text(&text)
}

#[tauri::command(async)]
fn publish_open(key: String) -> Result<(), String> {
    publish::open_platform(&key)
}

#[tauri::command(async)]
fn reveal_path(path: String) -> Result<(), String> {
    publish::reveal_path(&path)
}

#[tauri::command(async)]
fn open_path(path: String) -> Result<(), String> {
    publish::open_path(&path)
}

/// 导出发布包 ZIP（成片+封面+字幕+分平台文案.txt），返回 zip 路径。
#[tauri::command]
async fn publish_export_zip(bundle: publish::PublishBundle) -> Result<String, String> {
    // 打包几十 MB 成片 + 杀软实时扫描可能数秒，放阻塞线程池
    tauri::async_runtime::spawn_blocking(move || publish::export_zip(&bundle))
        .await
        .map_err(|e| format!("导出调度失败：{}", e))?
}

// ── 诊断 / 版本 ─────────────────────────────────────────────

#[tauri::command(async)]
fn diag_export() -> Result<String, String> {
    let p = diag::export_diag()?;
    Ok(p.to_string_lossy().to_string())
}

#[tauri::command(async)]
fn app_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

// ── 应用生命周期 ────────────────────────────────────────────

fn setup_tray(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
    let icon = app
        .default_window_icon()
        .cloned()
        .ok_or("缺少默认窗口图标")?;
    TrayIconBuilder::new()
        .icon(icon)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                if let Some(w) = tray.app_handle().get_webview_window("main") {
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            }
        })
        .build(app)?;
    Ok(())
}

/// Windows 原生命名互斥体实现单实例（替代引入 zbus 死链的 tauri-plugin-single-instance）。
/// 返回 true 表示本进程是首个实例；false 表示已有实例在运行。
#[cfg(windows)]
fn acquire_single_instance() -> bool {
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
    use windows::Win32::System::Threading::CreateMutexW;
    let name: Vec<u16> = "Local\\WeikeWorkbench_SingleInstance_v3\0"
        .encode_utf16()
        .collect();
    unsafe {
        match CreateMutexW(None, true, PCWSTR::from_raw(name.as_ptr())) {
            Ok(h) => {
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    false
                } else {
                    // 持有句柄到进程退出；drop 会 CloseHandle 让互斥体失效
                    let _ = h;
                    true
                }
            }
            Err(_) => true, // 拿不到互斥体时保守放行，不阻断启动
        }
    }
}

/// 二次启动时唤醒已有主窗口而非弹"已运行"错误。
#[cfg(windows)]
fn focus_existing_window() {
    use windows::core::PCWSTR;
    use windows::Win32::UI::WindowsAndMessaging::{
        FindWindowW, SetForegroundWindow, ShowWindow, SW_RESTORE,
    };
    let title: Vec<u16> = "微客AI · 自媒体全能工作台\0".encode_utf16().collect();
    unsafe {
        if let Ok(hwnd) = FindWindowW(None, PCWSTR::from_raw(title.as_ptr())) {
            let _ = ShowWindow(hwnd, SW_RESTORE);
            let _ = SetForegroundWindow(hwnd);
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(windows)]
    if !acquire_single_instance() {
        focus_existing_window();
        return;
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let state = AppState::new()?;
            app.manage(Mutex::new(state));
            setup_tray(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if let Some(st) = window.app_handle().try_state::<Mutex<AppState>>() {
                    if let Ok(mut s) = st.lock() {
                        s.worker.stop();
                        diag::write_log("exit", "worker stopped");
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            worker_call,
            worker_alive,
            get_machine_code,
            get_license_state,
            activate_license,
            pick_images,
            pick_videos,
            pick_lecture,
            pick_audio,
            pick_folder,
            rec_start,
            rec_stop,
            rec_level,
            history_list,
            history_save,
            history_delete,
            check_update,
            apply_hotfix_cmd,
            publish_platforms,
            publish_copy,
            publish_open,
            reveal_path,
            open_path,
            publish_export_zip,
            diag_export,
            app_version,
        ])
        .run(tauri::generate_context!())
        .expect("Tauri 应用启动失败");
}
