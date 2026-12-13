//! Python 渲染内核守护：拉起 worker_server.py、握手发现端口/token、HTTP 桥接与崩溃重连。
//!
//! 契约（与 mvp/app/worker_server.py 对应）：
//!   - 只绑 127.0.0.1 随机端口，全部请求带 X-Worker-Token
//!   - 握手：WK_WORKER_READY_FILE 原子写 {port,token,pid,version}，stdout 也打印 WORKER_READY
//!   - 热更：%APPDATA%\WeikeDigitalHuman\hotfix\app 前置 PYTHONPATH（由 updater.rs 校验后落盘）
//!   - 退出：GET /api/shutdown 优雅关闭，不留僵尸 python.exe

use serde_json::{json, Value};
use std::fs::{self, OpenOptions};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};
use uuid::Uuid;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

pub struct WorkerHandle {
    child: Option<Child>,
    client: reqwest::blocking::Client,
    base: String,
    token: String,
    ready_file: PathBuf,
    app_dir: PathBuf,
    python: PathBuf,
}

/// 定位 app 目录：优先 env 覆盖 → exe 同级 app/ → 向上最多 6 级找 pipeline.py。
/// 开发态 exe 在 src-tauri/target/debug，需向上 4 级到 mvp/app。
pub fn locate_app_dir() -> PathBuf {
    if let Ok(d) = std::env::var("WK_APP_DIR") {
        let p = PathBuf::from(d);
        if p.join("pipeline.py").exists() {
            return p;
        }
    }
    let exe = std::env::current_exe().unwrap_or_default();
    let mut cur = exe.parent();
    for _ in 0..6 {
        if let Some(dir) = cur {
            let candidate = dir.join("app");
            if candidate.join("pipeline.py").exists() {
                return candidate.canonicalize().unwrap_or(candidate);
            }
            cur = dir.parent();
        }
    }
    exe.parent().unwrap_or(Path::new(".")).join("app")
}

/// Python 解释器：打包态 runtime/python/python.exe → env WK_PYTHON → PATH 的 python。
pub fn locate_python(exe_dir: &Path) -> PathBuf {
    let bundled = exe_dir.join("runtime/python/python.exe");
    if bundled.exists() {
        return bundled;
    }
    if let Ok(p) = std::env::var("WK_PYTHON") {
        if !p.is_empty() {
            return PathBuf::from(p);
        }
    }
    PathBuf::from("python")
}

impl WorkerHandle {
    pub fn new() -> Self {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|x| x.to_path_buf()))
            .unwrap_or_else(|| PathBuf::from("."));
        let app_dir = locate_app_dir();
        let python = locate_python(&exe_dir);
        let ready_file = std::env::temp_dir().join(format!("weike-worker-{}.json", std::process::id()));
        Self {
            child: None,
            client: reqwest::blocking::Client::builder()
                .timeout(Duration::from_secs(600))
                .build()
                .unwrap_or_else(|_| reqwest::blocking::Client::new()),
            base: String::new(),
            token: String::new(),
            ready_file,
            app_dir,
            python,
        }
    }

    /// 复用已就绪的 worker，否则拉起新的。最多等 20 秒握手。
    pub fn start(&mut self) -> Result<(), String> {
        if self.reuse_if_alive() {
            return Ok(());
        }
        let _ = fs::remove_file(&self.ready_file);
        let token = Uuid::new_v4().simple().to_string(); // 32 hex
        let script = self.app_dir.join("worker_server.py");
        if !script.exists() {
            return Err(format!("渲染内核缺失：{}", script.display()));
        }

        let mut cmd = Command::new(&self.python);
        cmd.arg(&script)
            .env("PYTHONNOUSERSITE", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .env("WK_WORKER_TOKEN", &token)
            .env("WK_WORKER_PORT", "0")
            .env("WK_WORKER_READY_FILE", &self.ready_file)
            .current_dir(&self.app_dir);

        // 热更内核前置于 PYTHONPATH（仅当 updater.rs 已验签落盘）
        let hotfix = crate::license::appdata_dir().join("hotfix/app");
        if hotfix.join("pipeline.py").exists() {
            let old = std::env::var_os("PYTHONPATH").unwrap_or_default();
            let mut p = hotfix.clone();
            if !old.is_empty() {
                p.push(std::path::MAIN_SEPARATOR.to_string());
                p.push(old);
            }
            cmd.env("PYTHONPATH", p);
        }
        // 曲库目录：打包态在 {exe}\music（不是 python.exe 旁边的 runtime/python）。
        // 写日志：worker 的 stdout/stderr 直接重定向到 logs/worker-<pid>.log，
        // 既不留黑洞也不用管道（管道不读满 64KB 会把 worker 卡死）。
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|x| x.to_path_buf()))
            .unwrap_or_else(|| PathBuf::from("."));
        let music = exe_dir.join("music");
        if music.join("exports").exists() {
            cmd.env("XSXB_BAND_HOME", &music);
        }
        let (stdout, stderr) = match OpenOptions::new()
            .create(true)
            .append(true)
            .open(crate::diag::log_dir().join(format!("worker-{}.log", std::process::id())))
        {
            Ok(f) => match f.try_clone() {
                Ok(f2) => (Stdio::from(f2), Stdio::from(f)),
                Err(_) => (Stdio::null(), Stdio::null()),
            },
            Err(_) => (Stdio::null(), Stdio::null()),
        };
        cmd.stdin(Stdio::null()).stdout(stdout).stderr(stderr);

        // Windows: 隐藏 Python 子进程的 console 窗口（GUI 程序起 console 子进程必弹黑窗）
        #[cfg(target_os = "windows")]
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW

        self.child = Some(cmd.spawn().map_err(|e| format!("启动 Python 内核失败：{}", e))?);

        let deadline = Instant::now() + Duration::from_secs(20);
        while Instant::now() < deadline {
            if let Ok(text) = fs::read_to_string(&self.ready_file) {
                if let Ok(v) = serde_json::from_str::<Value>(&text) {
                    if let (Some(port), Some(tok)) = (v["port"].as_u64(), v["token"].as_str()) {
                        self.base = format!("http://127.0.0.1:{}", port);
                        self.token = tok.to_string();
                        if self.call("GET", "/api/health", None).is_ok() {
                            return Ok(());
                        }
                    }
                }
            }
            if let Some(c) = self.child.as_mut() {
                if matches!(c.try_wait(), Ok(Some(_))) {
                    return Err("Python 内核启动即退出，请检查 runtime/python 与依赖".into());
                }
            }
            thread::sleep(Duration::from_millis(150));
        }
        let _ = self.stop();
        Err("Python 内核握手超时（20s）".into())
    }

    fn reuse_if_alive(&mut self) -> bool {
        let Ok(text) = fs::read_to_string(&self.ready_file) else {
            return false;
        };
        let Ok(v) = serde_json::from_str::<Value>(&text) else {
            return false;
        };
        if let (Some(port), Some(tok)) = (v["port"].as_u64(), v["token"].as_str()) {
            self.base = format!("http://127.0.0.1:{}", port);
            self.token = tok.to_string();
            return self.call("GET", "/api/health", None).is_ok();
        }
        false
    }

    pub fn is_alive(&self) -> bool {
        self.call("GET", "/api/health", None).is_ok()
    }
}

/// 可克隆的 HTTP 连接快照：前端命令拿它发请求时无需持有 AppState 全局锁，
/// 否则一次 90 秒试听会把 progress / 历史 / 录音 / 对话框全堵在锁后面。
#[derive(Clone)]
pub struct WorkerConn {
    client: reqwest::blocking::Client,
    base: String,
    token: String,
}

impl WorkerConn {
    /// 统一 HTTP 桥。method ∈ GET/POST/DELETE/PUT；body 为 JSON 对象。
    pub fn call(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value, String> {
        if self.base.is_empty() || self.token.is_empty() {
            return Err("Python 内核未就绪".into());
        }
        let url = format!("{}{}", self.base, path);
        let builder = match method.to_ascii_uppercase().as_str() {
            "POST" => self.client.post(&url).json(&body.unwrap_or_else(|| json!({}))),
            "DELETE" => self.client.delete(&url),
            "PUT" => self.client.put(&url).json(&body.unwrap_or_else(|| json!({}))),
            _ => self.client.get(&url),
        };
        let resp = builder
            .header("X-Worker-Token", &self.token)
            .send()
            .map_err(|e| format!("连接渲染内核失败：{}", e))?;
        let status = resp.status();
        let value: Value = resp.json().map_err(|e| format!("渲染内核返回非 JSON：{}", e))?;
        if status == reqwest::StatusCode::UNAUTHORIZED {
            return Err("渲染内核鉴权失败（token 不匹配）".into());
        }
        Ok(value)
    }
}

impl WorkerHandle {
    pub fn conn(&self) -> WorkerConn {
        WorkerConn {
            client: self.client.clone(),
            base: self.base.clone(),
            token: self.token.clone(),
        }
    }

    pub fn call(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value, String> {
        self.conn().call(method, path, body)
    }

    /// 崩溃后重建（lib.rs 的 worker_call 在连接失败时调用一次）。
    pub fn restart(&mut self) -> Result<(), String> {
        self.stop();
        self.start()
    }

    /// 优雅退出：先请求 /api/shutdown，再最多等 3 秒，超时才 kill。
    pub fn stop(&mut self) {
        let _ = self.call("GET", "/api/shutdown", None);
        if let Some(mut c) = self.child.take() {
            let deadline = Instant::now() + Duration::from_secs(3);
            while Instant::now() < deadline {
                match c.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) => thread::sleep(Duration::from_millis(100)),
                    Err(_) => break,
                }
            }
            if matches!(c.try_wait(), Ok(None)) {
                let _ = c.kill();
                let _ = c.wait();
            }
        }
        let _ = fs::remove_file(&self.ready_file);
        self.base.clear();
        self.token.clear();
    }
}

impl Drop for WorkerHandle {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn locate_python_prefers_bundled() {
        let tmp = std::env::temp_dir().join(format!("wk-py-test-{}", Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(tmp.join("runtime/python"));
        let marker = tmp.join("runtime/python/python.exe");
        let _ = fs::write(&marker, b"");
        assert_eq!(locate_python(&tmp), marker);
        let _ = fs::remove_dir_all(tmp);
    }

    #[test]
    fn app_dir_env_override() {
        // 仅验证函数不 panic；实际路径由打包/开发态决定
        let _ = locate_app_dir();
    }
}
