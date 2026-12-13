// 版本检查 + 热更包下载 / 验签 / 解压。
// 安全约定：
//   1. 客户端零密钥：仅内置 Ed25519 验签公钥（公开信息），不含任何私钥 / API key / token。
//   2. fail-closed：SHA256 或 Ed25519 任一不符即拒绝，绝不降级放行。
//   3. 不做自动发布、不存平台 Cookie、不播语音、不调整音量。

use std::fs;
use std::io::{self, Cursor};
use std::path::{Path, PathBuf};
use std::time::Duration;

use base64::engine::general_purpose::{STANDARD, STANDARD_NO_PAD, URL_SAFE, URL_SAFE_NO_PAD};
use base64::Engine;
use ed25519_dalek::{Signature, VerifyingKey};
use reqwest::blocking::Client;
use serde_json::Value;
use sha2::{Digest, Sha256};
use zip::ZipArchive;

// 热更清单服务地址：默认本机（自建部署），可用环境变量 DSH_RELAY_BASE 覆盖。
const DEFAULT_RELAY_BASE: &str = "http://127.0.0.1:8787";

// 与 Python license_tool.py 的 EMBEDDED_PUBLIC_PEM 对应的 RAW32 验签公钥。
const EMBEDDED_PUBLIC_KEY: [u8; 32] = [
    0x26, 0x30, 0xd9, 0x3f, 0xd2, 0x5e, 0x30, 0x7d, 0x6f, 0xb1, 0xac, 0x71, 0xa8, 0x4d, 0xfa,
    0xa1, 0x0e, 0x86, 0x6b, 0xd0, 0x2d, 0x0b, 0xec, 0xd3, 0x81, 0x86, 0x4c, 0x22, 0xc1, 0x99,
    0x01, 0x89,
];

fn normalize_base(raw: &str) -> String {
    let t = raw.trim();
    if t.is_empty() {
        return DEFAULT_RELAY_BASE.to_string();
    }
    t.trim_end_matches('/').to_string()
}

fn relay_base() -> String {
    match std::env::var("DSH_RELAY_BASE") {
        Ok(v) => normalize_base(&v),
        Err(_) => DEFAULT_RELAY_BASE.to_string(),
    }
}

/// GET /api/version，请求超时 8 秒。失败一律返回 Err，不返回缓存 / 默认值。
pub fn check_version(http: &Client) -> Result<Value, String> {
    let url = format!("{}/api/version", relay_base());
    let resp = http
        .get(url.as_str())
        .timeout(Duration::from_secs(8))
        .send()
        .map_err(|e| format!("版本检查请求失败: {}", e))?;
    let resp = resp
        .error_for_status()
        .map_err(|e| format!("版本检查返回异常状态: {}", e))?;
    resp.json::<Value>()
        .map_err(|e| format!("版本检查响应解析失败: {}", e))
}

// 兼容 STANDARD / URL_SAFE 两种字母表，以及带 / 不带 '=' 的填充。
fn decode_signature(sig: &str) -> Result<Vec<u8>, String> {
    let s = sig.trim();
    if s.is_empty() {
        return Err("签名为空".to_string());
    }
    if let Ok(v) = STANDARD.decode(s) {
        return Ok(v);
    }
    if let Ok(v) = URL_SAFE.decode(s) {
        return Ok(v);
    }
    if let Ok(v) = STANDARD_NO_PAD.decode(s) {
        return Ok(v);
    }
    if let Ok(v) = URL_SAFE_NO_PAD.decode(s) {
        return Ok(v);
    }
    Err("签名 base64 解码失败".to_string())
}

/// 用内置公钥校验热更包：SHA256 hex 必须一致，且 Ed25519 strict 验签必须通过。
pub fn verify_package(data: &[u8], sha256_hex: &str, sig: &str) -> Result<(), String> {
    verify_package_with_key(data, sha256_hex, sig, &EMBEDDED_PUBLIC_KEY)
}

fn verify_package_with_key(
    data: &[u8],
    sha256_hex: &str,
    sig: &str,
    public_key: &[u8; 32],
) -> Result<(), String> {
    let expected = sha256_hex.trim();
    if expected.len() != 64 {
        return Err("SHA256 长度无效".to_string());
    }
    let digest = {
        let mut h = Sha256::new();
        h.update(data);
        h.finalize()
    };
    let actual = format!("{:x}", digest);
    if !actual.eq_ignore_ascii_case(expected) {
        return Err("SHA256 校验失败".to_string());
    }

    let sig_bytes = decode_signature(sig)?;
    let verifying_key = VerifyingKey::from_bytes(public_key)
        .map_err(|e| format!("内置公钥无效: {}", e))?;
    let signature = Signature::from_slice(&sig_bytes)
        .map_err(|e| format!("签名长度无效: {}", e))?;
    verifying_key
        .verify_strict(data, &signature)
        .map_err(|_| "Ed25519 签名校验失败".to_string())
}

fn hotfix_root() -> Result<PathBuf, String> {
    let base = if cfg!(windows) {
        std::env::var_os("APPDATA")
            .map(PathBuf::from)
            .or_else(dirs::data_dir)
    } else {
        dirs::data_dir()
    };
    let base = base.ok_or_else(|| "无法确定应用数据目录".to_string())?;
    Ok(base.join("WeikeDigitalHuman").join("hotfix"))
}

fn json_str<'a>(v: &'a Value, key: &str) -> Result<&'a str, String> {
    v.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("hotfix 缺少字段: {}", key))
}

fn read_applied_version(root: &Path) -> Option<String> {
    fs::read_to_string(root.join("applied_version"))
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

fn version_tuple(s: &str) -> Vec<u64> {
    s.split('.')
        .map(|part| {
            let digits: String = part.chars().take_while(|c| c.is_ascii_digit()).collect();
            if digits.is_empty() {
                0
            } else {
                digits.parse().unwrap_or(0)
            }
        })
        .collect()
}

fn version_newer(candidate: &str, current: &str) -> bool {
    let a = version_tuple(candidate);
    let b = version_tuple(current);
    let n = a.len().max(b.len());
    for i in 0..n {
        let x = a.get(i).copied().unwrap_or(0);
        let y = b.get(i).copied().unwrap_or(0);
        if x != y {
            return x > y;
        }
    }
    false
}

fn should_apply(target_shell: &str, version: &str, app_version: &str, applied: Option<&str>) -> bool {
    if target_shell != app_version {
        return false;
    }
    match applied {
        None => true,
        Some(cur) => version_newer(version, cur),
    }
}

fn remove_any(path: &Path) -> Result<(), String> {
    if !path.exists() {
        return Ok(());
    }
    let result = if path.is_dir() {
        fs::remove_dir_all(path)
    } else {
        fs::remove_file(path)
    };
    result.map_err(|e| format!("清理 {} 失败: {}", path.display(), e))
}

// 拒绝绝对路径、盘符路径，以及任何含 '..' 的条目名（fail-closed）。
fn safe_zip_name(name: &str) -> bool {
    if name.is_empty() || name.contains("..") {
        return false;
    }
    if name.starts_with('/') || name.starts_with('\\') {
        return false;
    }
    let b = name.as_bytes();
    if b.len() >= 2 && b[1] == b':' {
        return false;
    }
    true
}

fn extract_zip(data: &[u8], staging: &Path) -> Result<(), String> {
    fs::create_dir_all(staging).map_err(|e| format!("创建解压目录失败: {}", e))?;
    let mut archive =
        ZipArchive::new(Cursor::new(data)).map_err(|e| format!("热更包不是有效的 ZIP: {}", e))?;
    for i in 0..archive.len() {
        let mut entry = archive
            .by_index(i)
            .map_err(|e| format!("读取 ZIP 条目失败: {}", e))?;
        let name = entry
            .name()
            .map_err(|e| format!("读取 ZIP 条目名失败: {}", e))?
            .to_string();
        if !safe_zip_name(&name) {
            return Err(format!("热更包包含不安全路径，已拒绝: {}", name));
        }
        let out = staging.join(&name);
        if !out.starts_with(staging) {
            return Err("热更包路径越界，已拒绝".to_string());
        }
        if entry.is_dir() {
            fs::create_dir_all(&out).map_err(|e| format!("创建目录失败: {}", e))?;
        } else {
            if let Some(parent) = out.parent() {
                fs::create_dir_all(parent).map_err(|e| format!("创建目录失败: {}", e))?;
            }
            let mut f = fs::File::create(&out).map_err(|e| format!("写入文件失败: {}", e))?;
            io::copy(&mut entry, &mut f).map_err(|e| format!("解压文件失败: {}", e))?;
        }
    }
    Ok(())
}

// app.new -> app 原子替换；先备份旧 app 为 app.old，失败时回滚。
fn swap_staging(root: &Path) -> Result<(), String> {
    let staging = root.join("app.new");
    let target = root.join("app");
    let backup = root.join("app.old");
    if !staging.is_dir() {
        return Err("解压暂存目录不存在".to_string());
    }
    remove_any(&backup)?;
    if target.exists() {
        fs::rename(&target, &backup).map_err(|e| format!("备份旧版本失败: {}", e))?;
    }
    if let Err(e) = fs::rename(&staging, &target) {
        if backup.exists() {
            let _ = fs::rename(&backup, &target);
        }
        return Err(format!("替换应用目录失败: {}", e));
    }
    let _ = remove_any(&backup);
    Ok(())
}

fn write_applied_version(root: &Path, version: &str) -> Result<(), String> {
    let tmp = root.join("applied_version.new");
    let dst = root.join("applied_version");
    fs::write(&tmp, version).map_err(|e| format!("写入版本标记失败: {}", e))?;
    if dst.exists() {
        fs::remove_file(&dst).map_err(|e| format!("清理旧版本标记失败: {}", e))?;
    }
    fs::rename(&tmp, &dst).map_err(|e| format!("提交版本标记失败: {}", e))
}

// data 必须已经过 verify_package，本函数不再做任何信任假设之外的处理。
fn install_package(data: &[u8], version: &str, root: &Path) -> Result<(), String> {
    fs::create_dir_all(root).map_err(|e| format!("创建热更目录失败: {}", e))?;
    let staging = root.join("app.new");
    remove_any(&staging)?;
    fs::create_dir_all(&staging).map_err(|e| format!("创建暂存目录失败: {}", e))?;
    extract_zip(data, &staging)?;
    swap_staging(root)?;
    write_applied_version(root, version)?;
    Ok(())
}

/// 下载 -> 验签 -> 解压替换。返回人类可读状态字符串。
pub fn apply_hotfix(
    http: &Client,
    hotfix: &Value,
    app_version: &str,
) -> Result<String, String> {
    let root = hotfix_root()?;
    apply_hotfix_at(http, hotfix, app_version, &root)
}

fn apply_hotfix_at(
    http: &Client,
    hotfix: &Value,
    app_version: &str,
    root: &Path,
) -> Result<String, String> {
    if hotfix.is_null() {
        return Ok("无需更新".to_string());
    }
    if !hotfix.is_object() {
        return Err("hotfix 字段格式无效".to_string());
    }
    let version = json_str(hotfix, "version")?;
    let target_shell = json_str(hotfix, "target_shell")?;
    let url = json_str(hotfix, "url")?;
    let sha256 = json_str(hotfix, "sha256")?;
    let sig = json_str(hotfix, "sig")?;
    if version.is_empty() || url.is_empty() || sha256.is_empty() || sig.is_empty() {
        return Err("hotfix 字段不完整".to_string());
    }

    let applied = read_applied_version(root);
    if !should_apply(target_shell, version, app_version, applied.as_deref()) {
        return Ok("无需更新".to_string());
    }

    let resp = http
        .get(url)
        .timeout(Duration::from_secs(30))
        .send()
        .map_err(|e| format!("下载热更包失败: {}", e))?;
    let resp = resp
        .error_for_status()
        .map_err(|e| format!("下载热更包失败: {}", e))?;
    let data = resp
        .bytes()
        .map_err(|e| format!("读取热更包失败: {}", e))?;

    // 任一不符立即返回 Err：绝不跳过验签、绝不降级放行。
    verify_package(&data, sha256, sig)?;
    install_package(&data, version, root)?;
    Ok(format!("已应用 {}", version))
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};
    use std::io::Write;

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(tag: &str) -> Self {
            let p = std::env::temp_dir().join(format!(
                "weike_updater_{}_{}_{}",
                tag,
                std::process::id(),
                uuid::Uuid::new_v4()
            ));
            fs::create_dir_all(&p).unwrap();
            Self(p)
        }

        fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn hex_sha256(data: &[u8]) -> String {
        let mut h = Sha256::new();
        h.update(data);
        format!("{:x}", h.finalize())
    }

    fn make_zip(entries: &[(&str, &[u8])]) -> Vec<u8> {
        let mut buf = Vec::new();
        {
            let mut w = zip::ZipWriter::new(Cursor::new(&mut buf));
            for (name, data) in entries {
                let opts: zip::write::FileOptions<'_, '_, ()> = zip::write::FileOptions::default()
                    .compression_method(zip::CompressionMethod::Stored);
                w.start_file(*name, opts).unwrap();
                w.write_all(data).unwrap();
            }
            w.finish().unwrap();
        }
        buf
    }

    #[test]
    fn verify_package_accepts_valid_signature() {
        let signing_key = SigningKey::from_bytes(&[7u8; 32]);
        let verifying_key: VerifyingKey = (&signing_key).into();
        let msg: &[u8] = b"hotfix-payload-v3";
        let sig = signing_key.sign(msg);
        let sig_b64 = URL_SAFE_NO_PAD.encode(sig.to_bytes());
        let result = verify_package_with_key(msg, &hex_sha256(msg), &sig_b64, &verifying_key.to_bytes());
        assert!(result.is_ok(), "{:?}", result);
    }

    #[test]
    fn verify_package_accepts_all_base64_variants() {
        let signing_key = SigningKey::from_bytes(&[9u8; 32]);
        let verifying_key: VerifyingKey = (&signing_key).into();
        let msg: &[u8] = b"base64 compatibility check";
        let sig_bytes = signing_key.sign(msg).to_bytes();
        let sha = hex_sha256(msg);
        let variants = [
            STANDARD.encode(sig_bytes),
            URL_SAFE.encode(sig_bytes),
            STANDARD_NO_PAD.encode(sig_bytes),
            URL_SAFE_NO_PAD.encode(sig_bytes),
            format!("{}\n", URL_SAFE_NO_PAD.encode(sig_bytes)),
        ];
        for s in &variants {
            let r = verify_package_with_key(msg, &sha, s, &verifying_key.to_bytes());
            assert!(r.is_ok(), "变体解码失败: {:?}", r);
        }
    }

    #[test]
    fn verify_package_rejects_wrong_sha256() {
        let signing_key = SigningKey::from_bytes(&[3u8; 32]);
        let verifying_key: VerifyingKey = (&signing_key).into();
        let msg: &[u8] = b"payload";
        let sig_b64 = URL_SAFE_NO_PAD.encode(signing_key.sign(msg).to_bytes());
        let wrong = "0".repeat(64);
        assert!(verify_package_with_key(msg, &wrong, &sig_b64, &verifying_key.to_bytes()).is_err());
        // 大小写不敏感：正确哈希的大写形式应通过。
        let upper = hex_sha256(msg).to_uppercase();
        assert!(verify_package_with_key(msg, &upper, &sig_b64, &verifying_key.to_bytes()).is_ok());
    }

    #[test]
    fn verify_package_rejects_tampered_data_and_bad_signature() {
        let signing_key = SigningKey::from_bytes(&[11u8; 32]);
        let verifying_key: VerifyingKey = (&signing_key).into();
        let msg: &[u8] = b"original payload";
        let sig_b64 = URL_SAFE_NO_PAD.encode(signing_key.sign(msg).to_bytes());
        let tampered: &[u8] = b"original payloaD";
        assert!(verify_package_with_key(tampered, &hex_sha256(tampered), &sig_b64, &verifying_key.to_bytes()).is_err());
        assert!(verify_package_with_key(msg, &hex_sha256(msg), "not-a-base64-signature!!!", &verifying_key.to_bytes()).is_err());
        assert!(verify_package_with_key(msg, &hex_sha256(msg), "", &verifying_key.to_bytes()).is_err());
    }

    #[test]
    fn verify_package_rejects_signature_from_foreign_key() {
        // 公开函数固定使用内置公钥：任何外部私钥签出的包都必须被拒绝。
        let foreign = SigningKey::from_bytes(&[42u8; 32]);
        let msg: &[u8] = b"forged hotfix";
        let sig_b64 = STANDARD.encode(foreign.sign(msg).to_bytes());
        let result = verify_package(msg, &hex_sha256(msg), &sig_b64);
        assert!(result.is_err(), "外部密钥签名不得通过: {:?}", result);
    }

    #[test]
    fn version_newer_handles_numeric_segments() {
        assert!(version_newer("3.0.1", "3.0.0"));
        assert!(version_newer("3.1.0", "3.0.9"));
        assert!(version_newer("4.0.0", "3.99.99"));
        assert!(version_newer("3.0.1+build", "3.0.0"));
        assert!(!version_newer("3.0.0", "3.0.0"));
        assert!(!version_newer("2.9.9", "3.0.0"));
        assert!(!version_newer("3.0", "3.0.0"));
    }

    #[test]
    fn should_apply_gates_on_shell_and_version() {
        assert!(should_apply("3.0.0", "3.0.1", "3.0.0", None));
        assert!(should_apply("3.0.0", "3.0.1", "3.0.0", Some("3.0.0")));
        assert!(!should_apply("3.0.0", "3.0.1", "3.0.0", Some("3.0.1")));
        assert!(!should_apply("3.0.0", "3.0.1", "3.0.0", Some("3.0.2")));
        assert!(!should_apply("2.9.0", "3.0.1", "3.0.0", None));
    }

    #[test]
    fn extract_zip_rejects_path_traversal() {
        let tmp = TempDir::new("traversal");
        let staging = tmp.path().join("app.new");
        let pkg = make_zip(&[("good.txt", b"ok"), ("../evil.txt", b"bad")]);
        let err = extract_zip(&pkg, &staging);
        assert!(err.is_err(), "含 .. 的条目必须被拒绝");
        assert!(!tmp.path().join("evil.txt").exists(), "不得在暂存目录外落盘");
    }

    #[test]
    fn install_package_swaps_atomically_and_records_version() {
        let tmp = TempDir::new("install");
        let root = tmp.path();
        fs::create_dir_all(root.join("app")).unwrap();
        fs::write(root.join("app/old.txt"), b"old").unwrap();

        let pkg = make_zip(&[("index.html", b"<h1>hi</h1>")]);
        install_package(&pkg, "3.0.1", root).unwrap();

        assert_eq!(
            fs::read_to_string(root.join("app/index.html")).unwrap(),
            "<h1>hi</h1>"
        );
        assert!(!root.join("app/old.txt").exists(), "旧版本文件应被整体替换");
        assert_eq!(read_applied_version(root).as_deref(), Some("3.0.1"));
        assert!(!root.join("app.new").exists(), "暂存目录应已被重命名");
        assert!(!root.join("app.old").exists(), "备份应被清理");
    }

    #[test]
    fn normalize_base_trims_trailing_slash() {
        assert_eq!(normalize_base("  https://example.com/relay/  "), "https://example.com/relay");
        assert_eq!(normalize_base(""), DEFAULT_RELAY_BASE);
        assert_eq!(normalize_base("   "), DEFAULT_RELAY_BASE);
    }
}
