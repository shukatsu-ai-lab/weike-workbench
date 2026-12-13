//! 运行日志落盘与诊断导出。
//!
//! 日志目录：%APPDATA%\WeikeDigitalHuman\logs\
//!   - workbench-YYYY-MM-DD.log  追加写，格式 [HH:MM:SS][tag] msg
//!   - diag-<timestamp>.txt      最近日志 + 版本 + 系统信息
//!
//! 红线：
//!   - 绝不把任何 API key / token 写入日志或返回值（写盘前统一 redact）。
//!   - 系统信息不含硬件序列号 / key。
//!   - 所有文件操作用 std::fs，失败静默，绝不让主程序崩。

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use chrono::Local;

/// %APPDATA%\WeikeDigitalHuman\logs\
pub fn log_dir() -> PathBuf {
    #[cfg(windows)]
    let base = std::env::var_os("APPDATA")
        .map(PathBuf::from)
        .or_else(dirs::data_dir)
        .unwrap_or_else(|| PathBuf::from("."));
    #[cfg(not(windows))]
    let base = dirs::data_dir().unwrap_or_else(|| PathBuf::from("."));

    base.join("WeikeDigitalHuman").join("logs")
}

/// 追加一条日志；失败静默。
pub fn write_log(tag: &str, msg: &str) {
    let _ = write_log_to(&log_dir(), tag, msg);
}

/// 真正落盘的实现（带目录参数，便于单测用临时目录）。
fn write_log_to(dir: &Path, tag: &str, msg: &str) -> std::io::Result<()> {
    fs::create_dir_all(dir)?;
    let date = Local::now().format("%Y-%m-%d");
    let path = dir.join(format!("workbench-{}.log", date));
    let line = log_line(tag, msg);
    let mut f = OpenOptions::new().create(true).append(true).open(&path)?;
    f.write_all(line.as_bytes())?;
    f.flush()
}

/// [HH:MM:SS][tag] msg\n —— 写盘前统一脱敏。
fn log_line(tag: &str, msg: &str) -> String {
    format!(
        "[{}][{}] {}\n",
        Local::now().format("%H:%M:%S"),
        tag,
        redact(msg)
    )
}

/// 简单脱敏：把形如 key=value / key: value / sk-xxx / Bearer xxx 的敏感值遮掉。
/// 不依赖 regex crate，按空白切词做保守处理。
fn redact(msg: &str) -> String {
    const SECRET_KEYS: &[&str] = &[
        "api_key",
        "apikey",
        "api-key",
        "token",
        "secret",
        "password",
        "authorization",
        "bearer",
        "access_key",
        "private_key",
        "cookie",
        "session",
    ];

    let mut out: Vec<String> = Vec::new();
    let mut hide_next = false;
    for token in msg.split_whitespace() {
        if hide_next {
            out.push("[REDACTED]".to_string());
            hide_next = false;
            continue;
        }
        let lower = token.to_ascii_lowercase();
        let core = lower.trim_matches(|c: char| !c.is_ascii_alphanumeric() && c != '_' && c != '-');

        let mut matched = false;
        for key in SECRET_KEYS {
            let with_eq = format!("{}=", key);
            let with_colon = format!("{}:", key);
            if core == *key
                || core.starts_with(with_eq.as_str())
                || core.starts_with(with_colon.as_str())
            {
                matched = true;
                break;
            }
        }

        if matched {
            if let Some(pos) = token.find(|c| c == '=' || c == ':') {
                if pos + 1 < token.len() {
                    out.push(format!("{}[REDACTED]", &token[..=pos]));
                } else {
                    out.push(format!("{}[REDACTED]", token));
                    hide_next = true; // "token: xyz" 这种值在下一个词
                }
            } else {
                out.push("[REDACTED]".to_string());
                hide_next = true;
            }
        } else if lower.starts_with("sk-") {
            out.push("[REDACTED]".to_string());
        } else {
            out.push(token.to_string());
        }
    }
    out.join(" ")
}

/// 把最近日志 + 版本 + 系统信息打成 logs\diag-<timestamp>.txt，返回路径。
/// 失败返回 Err（仍不 panic）；内部读日志失败一律忽略。
pub fn export_diag() -> Result<PathBuf, String> {
    let dir = log_dir();
    fs::create_dir_all(&dir).map_err(|e| format!("create log dir failed: {}", e))?;

    let now = Local::now();
    let stamp = now.format("%Y%m%d-%H%M%S");
    let out = dir.join(format!("diag-{}.txt", stamp));

    let mut body = String::new();
    body.push_str("=== Weike Workbench Diagnostics ===\n");
    body.push_str(&format!("version: {}\n", env!("CARGO_PKG_VERSION")));
    body.push_str(&format!(
        "os: {} / arch: {}\n",
        std::env::consts::OS,
        std::env::consts::ARCH
    ));
    body.push_str(&format!("exported_at: {}\n", now.format("%Y-%m-%d %H:%M:%S")));
    body.push_str("note: secrets and tokens are never written to diagnostics.\n\n");

    // 最近的 .log 文件，按修改时间倒序，最多取 3 个
    let mut logs: Vec<PathBuf> = match fs::read_dir(&dir) {
        Ok(rd) => rd
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("log"))
            .collect(),
        Err(_) => Vec::new(),
    };
    logs.sort_by(|a, b| {
        let ma = fs::metadata(a).and_then(|m| m.modified()).ok();
        let mb = fs::metadata(b).and_then(|m| m.modified()).ok();
        mb.cmp(&ma)
    });
    logs.truncate(3);

    for p in logs {
        let name = p
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("workbench.log");
        body.push_str(&format!("--- {} ---\n", name));
        if let Ok(text) = fs::read_to_string(&p) {
            let lines: Vec<&str> = text.lines().collect();
            let start = lines.len().saturating_sub(500); // 每个文件最多保留末 500 行
            for line in &lines[start..] {
                body.push_str(&redact(line));
                body.push('\n');
            }
        }
        body.push('\n');
    }

    fs::write(&out, body).map_err(|e| format!("write diag failed: {}", e))?;
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!(
            "weike_diag_test_{}_{}",
            name,
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn test_log_dir_suffix() {
        let d = log_dir();
        assert!(d.ends_with("logs"));
        assert!(d.parent().unwrap().ends_with("WeikeDigitalHuman"));
    }

    #[test]
    fn test_redact_secret() {
        let a = redact("api_key=sk-abcdef123456");
        assert_eq!(a, "api_key=[REDACTED]");
        assert!(!a.contains("abcdef"));
        let b = redact("token: abc123");
        assert!(b.contains("[REDACTED]"));
        assert!(!b.contains("abc123"));
        let c = redact("exported 3 videos ok");
        assert_eq!(c, "exported 3 videos ok");
    }

    #[test]
    fn test_write_log_to_temp_dir() {
        let d = temp_dir("write");
        write_log_to(&d, "unit", "hello world").unwrap();
        write_log_to(&d, "unit", "api_key=SUPERSECRET").unwrap();

        let files: Vec<PathBuf> = fs::read_dir(&d)
            .unwrap()
            .filter_map(|e| e.ok().map(|e| e.path()))
            .collect();
        assert_eq!(files.len(), 1);
        let text = fs::read_to_string(&files[0]).unwrap();
        assert!(text.contains("[unit] hello world"));
        assert!(text.starts_with('['));
        assert!(text.contains("api_key=[REDACTED]"));
        assert!(!text.contains("SUPERSECRET"));
        fs::remove_dir_all(&d).ok();
    }
}
