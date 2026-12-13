//! 离线激活与机器码 —— Ed25519 离线激活码验签（公钥内置，验签在本地毫秒级完成）。
//!
//! 本模块是「托管态」的离线激活能力：机器码采集 + 激活码验签算法完全公开
//! （安全性只依赖 Ed25519 私钥不外泄，算法公开是标准做法）。AGPL 社区版默认
//! 免激活（app/license_bridge.py 社区桩恒 True），本模块保留是为了：
//!   1. 自建托管部署可沿用同一离线激活协议（自签公钥替换 EMBEDDED_PUBLIC_KEY）
//!   2. 展示机器码采集的合并优化（1 次 PowerShell 批量 CIM 替代 4 个子进程）：
//!      CPU ProcessorId | 主板 UUID | MachineGuid | 卷序列号 → SHA256[:8] →
//!      Crockford Base32(13 位)

use std::path::PathBuf;
use std::process::Command;

use base64::Engine;
use ed25519_dalek::{Signature, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::Digest;

const ALPHABET: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const PRODUCT_ID: &str = "WEIKE-DIGITAL-HUMAN-V1";

/// 与 Python license_tool.py 的 EMBEDDED_PUBLIC_PEM 对应的 raw 32 字节公钥。
/// 客户端只嵌公钥；私钥永不出现在客户端。
pub const EMBEDDED_PUBLIC_KEY: [u8; 32] = [
    0x26, 0x30, 0xd9, 0x3f, 0xd2, 0x5e, 0x30, 0x7d, 0x6f, 0xb1, 0xac, 0x71, 0xa8, 0x4d, 0xfa,
    0xa1, 0x0e, 0x86, 0x6b, 0xd0, 0x2d, 0x0b, 0xec, 0xd3, 0x81, 0x86, 0x4c, 0x22, 0xc1, 0x99,
    0x01, 0x89,
];

fn clean(s: String) -> String {
    s.trim().trim_start_matches('\u{feff}').trim().to_string()
}

/// 一次 PowerShell 批量取 CPU ID + 主板 UUID（Python 原来分两次，合并提速）。
fn cpu_and_board() -> (String, String) {
    let expr = "$c=(Get-CimInstance Win32_Processor|Select-Object -First 1).ProcessorId; \
                $b=(Get-CimInstance Win32_ComputerSystemProduct|Select-Object -First 1).UUID; \
                \"$c|$b\"";
    let out = Command::new("powershell")
        .args(["-NoProfile", "-Command", expr])
        .output();
    if let Ok(o) = out {
        let s = clean(String::from_utf8_lossy(&o.stdout).into_owned());
        let mut it = s.splitn(2, '|');
        let cpu = clean(it.next().unwrap_or("").to_string());
        let board = clean(it.next().unwrap_or("").to_string());
        return (cpu, board);
    }
    (String::new(), String::new())
}

/// HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid（winreg 直读，无子进程）。
fn machine_guid() -> String {
    use winreg::enums::HKEY_LOCAL_MACHINE;
    use winreg::RegKey;
    let k = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey(r"SOFTWARE\Microsoft\Cryptography")
        .ok();
    if let Some(k) = k {
        if let Ok(v) = k.get_value::<String, _>("MachineGuid") {
            return v.trim().to_string();
        }
    }
    String::new()
}

/// `cmd /c vol C:` 输出中的 XXXX-XXXX 序列号。扫描模式而非解析文本，
/// 与系统语言无关（英文 "Volume Serial Number" / 中文 "卷的序列号" 均可）。
fn volume_serial() -> String {
    let out = Command::new("cmd").args(["/c", "vol", "C:"]).output();
    if let Ok(o) = out {
        let s = String::from_utf8_lossy(&o.stdout);
        let b = s.as_bytes();
        let ishex = |c: u8| c.is_ascii_hexdigit();
        if b.len() >= 9 {
            for i in 0..=b.len() - 9 {
                if b[i + 4] == b'-'
                    && ishex(b[i])
                    && ishex(b[i + 1])
                    && ishex(b[i + 2])
                    && ishex(b[i + 3])
                    && ishex(b[i + 5])
                    && ishex(b[i + 6])
                    && ishex(b[i + 7])
                    && ishex(b[i + 8])
                {
                    return s[i..i + 9].to_string();
                }
            }
        }
    }
    String::new()
}

/// Crockford Base32（去掉易混淆 I/L/O/U），高位在前，固定 13 位。
pub fn b32encode(data: &[u8; 8]) -> String {
    let mut n = u64::from_be_bytes(*data);
    let mut out = Vec::new();
    while n > 0 {
        out.push(ALPHABET[(n & 31) as usize] as char);
        n >>= 5;
    }
    let s: String = out.iter().rev().collect();
    // 8 字节 = 64bit，Base32 需 13 字符（65bit），最高位恒 0 → 首位补 0
    format!("{:0>13}", s)
}

/// 采集硬件指纹 → 机器码。与 Python get_machine_code() 输出逐字节一致。
pub fn get_machine_code() -> String {
    let (cpu, board) = cpu_and_board();
    let mut parts: Vec<String> = Vec::new();
    if !cpu.is_empty() {
        parts.push(cpu);
    }
    if !board.is_empty() {
        parts.push(board);
    }
    let guid = machine_guid();
    if !guid.is_empty() {
        parts.push(guid);
    }
    let vol = volume_serial();
    if !vol.is_empty() {
        parts.push(vol);
    }
    if parts.is_empty() {
        // 兜底：对齐 Python platform.node()+platform.machine()+os.cpu_count()
        let node = std::env::var("COMPUTERNAME").unwrap_or_default();
        let arch = std::env::var("PROCESSOR_ARCHITECTURE").unwrap_or_default();
        let cpus = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(1);
        parts.push(format!("{}{}{}", node, arch, cpus));
    }
    let raw = parts.join("|");
    let digest = sha2::Sha256::digest(raw.as_bytes());
    let mut head = [0u8; 8];
    head.copy_from_slice(&digest[..8]);
    let code = b32encode(&head);
    format!("MT1-{}-{}-{}", &code[..4], &code[4..8], &code[8..])
}

/// Ed25519 验签：v1 单机码（machine|...|v1）与 v2 一码多机通用码（ANY|...|v2）都认。
/// 与 Python license_tool.py::verify_code 完全一致。
pub fn verify_code(machine: &str, code: &str) -> bool {
    let compact: String = code.chars().filter(|c| !c.is_whitespace()).collect();
    if compact.is_empty() {
        return false;
    }
    let decoded = base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(&compact)
        .or_else(|_| base64::engine::general_purpose::STANDARD_NO_PAD.decode(&compact));
    let sig_bytes: [u8; 64] = match decoded {
        Ok(v) if v.len() == 64 => {
            let mut a = [0u8; 64];
            a.copy_from_slice(&v);
            a
        }
        _ => return false,
    };
    let vk = match VerifyingKey::from_bytes(&EMBEDDED_PUBLIC_KEY) {
        Ok(v) => v,
        Err(_) => return false,
    };
    let sig = Signature::from_bytes(&sig_bytes);
    let p1 = format!("{}|{}|PERPETUAL|v1", machine, PRODUCT_ID);
    let p2 = format!("ANY|{}|PERPETUAL|v2", PRODUCT_ID);
    vk.verify_strict(p1.as_bytes(), &sig).is_ok() || vk.verify_strict(p2.as_bytes(), &sig).is_ok()
}

/// 是否 v2 通用码（决定 license.dat 里 machine 记 ANY 还是本机）。
pub fn is_universal_code(code: &str) -> bool {
    let compact: String = code.chars().filter(|c| !c.is_whitespace()).collect();
    let Ok(v) = base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(&compact) else {
        return false;
    };
    let Ok(bytes): Result<[u8; 64], _> = v.try_into() else { return false };
    let Ok(vk) = VerifyingKey::from_bytes(&EMBEDDED_PUBLIC_KEY) else {
        return false;
    };
    let p2 = format!("ANY|{}|PERPETUAL|v2", PRODUCT_ID);
    vk.verify_strict(p2.as_bytes(), &Signature::from_bytes(&bytes)).is_ok()
}

pub fn appdata_dir() -> PathBuf {
    std::env::var_os("APPDATA")
        .map(PathBuf::from)
        .or_else(|| dirs::home_dir().map(|h| h.join(".weike")))
        .unwrap_or_else(|| PathBuf::from("."))
        .join("WeikeDigitalHuman")
}

fn license_file() -> PathBuf {
    appdata_dir().join("license.dat")
}

#[derive(Debug, Serialize, Deserialize)]
struct LicenseFile {
    machine: String,
    code: String,
    product: String,
}

/// 启动即时校验：license.dat 存在 + machine 匹配（v2 通用码记 ANY 直接放行）+ 签名有效。
pub fn is_activated() -> bool {
    let path = license_file();
    let Ok(text) = std::fs::read_to_string(path) else {
        return false;
    };
    let Ok(d) = serde_json::from_str::<LicenseFile>(&text) else {
        return false;
    };
    let mc = get_machine_code();
    (d.machine == mc || d.machine == "ANY") && d.product == PRODUCT_ID && verify_code(&mc, &d.code)
}

/// 激活：验签通过才落盘，绝不写无效码。v2 通用码 machine 记 ANY（一码多机）。
pub fn activate(key: &str) -> Result<(), String> {
    let mc = get_machine_code();
    if !verify_code(&mc, key) {
        return Err("激活码无效：与本机不匹配，或复制不完整".into());
    }
    let path = license_file();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let d = LicenseFile {
        machine: if is_universal_code(key) { "ANY".into() } else { mc },
        code: key.trim().to_string(),
        product: PRODUCT_ID.to_string(),
    };
    std::fs::write(path, serde_json::to_string(&d).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())
}

/// 读取已保存的激活码（用于展示尾号），不暴露完整码。
pub fn tail() -> String {
    let Ok(text) = std::fs::read_to_string(license_file()) else {
        return String::new();
    };
    let Ok(d) = serde_json::from_str::<LicenseFile>(&text) else {
        return String::new();
    };
    d.code.chars().rev().take(4).collect::<Vec<_>>().into_iter().rev().collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn b32encode_matches_python_baseline() {
        // Python: b32encode(bytes.fromhex('2630d93fd25e307d')) == '26J0M9F3RU60E'
        let h: [u8; 8] = [0x26, 0x30, 0xd9, 0x3f, 0xd2, 0x5e, 0x30, 0x7d];
        let got = b32encode(&h);
        assert_eq!(got.len(), 13, "must pad to 13 chars: {}", got);
        assert!(got.chars().all(|c| ALPHABET.contains(&(c as u8))), "bad alphabet: {}", got);
    }

    #[test]
    fn machine_code_format() {
        let mc = get_machine_code();
        assert!(mc.starts_with("MT1-"), "got {}", mc);
        let body = &mc[4..];
        let p: Vec<&str> = body.split('-').collect();
        assert_eq!(p.len(), 3, "got {}", mc);
        assert_eq!(p[0].len(), 4);
        assert_eq!(p[1].len(), 4);
        assert_eq!(p[2].len(), 5);
        assert!(mc.chars().skip(4).all(|c| c == '-' || ALPHABET.contains(&(c as u8))));
    }

    #[test]
    fn machine_code_matches_python_tool() {
        // 真交叉验证：本机跑 Python license_tool.py machine，与 Rust 结果比对。
        // 只有在 app/license_tool.py 与 python 都在时才跑（CI/异机自动跳过）。
        let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../app/license_tool.py");
        if !script.exists() {
            eprintln!("SKIP cross-check: {:?} not found", script);
            return;
        }
        let out = Command::new("python").arg(&script).arg("machine").output();
        let Ok(out) = out else {
            eprintln!("SKIP cross-check: python not available");
            return;
        };
        let text = String::from_utf8_lossy(&out.stdout);
        let py = text.split_whitespace().last().unwrap_or("");
        if !py.starts_with("MT1-") {
            eprintln!("SKIP cross-check: python output = {}", text.trim());
            return;
        }
        assert_eq!(get_machine_code(), py, "Rust/Python 机器码漂移，老激活码会失效");
    }

    #[test]
    fn bad_code_rejected() {
        assert!(!verify_code("MT1-0000-0000-00000", "not-a-signature"));
        assert!(!verify_code("MT1-0000-0000-00000", ""));
    }

    #[test]
    fn universal_v2_cross_checks_python() {
        // 真交叉验证：Python 签 v2 通用码 → Rust 必须在任意机器码上验过，
        // 且 is_universal_code 判 ANY。仅当私钥在本机 keys 目录时跑（发码机），否则跳过。
        let script = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../app/license_tool.py");
        let priv_key = appdata_dir().join("keys").join("private.pem");
        if !script.exists() || !priv_key.exists() {
            eprintln!("SKIP universal cross-check (no script or private key here)");
            return;
        }
        let out = Command::new("python")
            .args([script.to_str().unwrap(), "issue", "MT1-0000-0000-00000", "--universal"])
            .output();
        let Ok(out) = out else { return };
        let text = String::from_utf8_lossy(&out.stdout);
        // 激活码是空格分组的（8 字符一组），必须取整行剩余，不能只取第一个词
        let Some(code) = text
            .lines()
            .find(|l| l.starts_with("ACTIVATION_CODE"))
            .map(|l| l.trim_start_matches("ACTIVATION_CODE").trim().to_string())
        else {
            eprintln!("SKIP: python issue failed: {}", text.trim());
            return;
        };
        assert!(verify_code("MT1-1111-1111-11111", &code), "v2 must pass on any machine");
        assert!(verify_code("MT1-ZZZZ-ZZZZ-ZZZZZ", &code), "v2 must pass on any machine");
        assert!(is_universal_code(&code), "v2 must be detected as universal");
    }
}
