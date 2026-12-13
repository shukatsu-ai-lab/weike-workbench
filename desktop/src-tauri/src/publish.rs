//! 半自动发布辅助：一键复制文案 + 打开官方创作后台 + 定位成片目录。
//!
//! 红线：
//!   - 绝不存储平台 Cookie / 绝不 DOM 注入 / 绝不全自动代发。
//!   - 只做「复制文案、打开官方上传页、定位本地文件」三件事。
//!   - URL 只来自 platforms() 白名单，绝不信任前端传入的任意 url。

use std::path::Path;
use std::process::Command;

#[derive(serde::Serialize)]
pub struct Platform {
    pub key: String,
    pub label: String,
    pub url: String,
}

/// 5 个平台官方创作 / 上传页（只用于打开系统默认浏览器，不是爬虫）。
pub fn platforms() -> Vec<Platform> {
    vec![
        Platform {
            key: "douyin".into(),
            label: "抖音创作者服务中心".into(),
            url: "https://creator.douyin.com/creator-micro/content/upload".into(),
        },
        Platform {
            key: "wechat_channels".into(),
            label: "微信视频号助手".into(),
            url: "https://channels.weixin.qq.com/platform/post/create".into(),
        },
        Platform {
            key: "xiaohongshu".into(),
            label: "小红书创作服务平台".into(),
            url: "https://creator.xiaohongshu.com/publish/publish".into(),
        },
        Platform {
            key: "bilibili".into(),
            label: "B站投稿页".into(),
            url: "https://member.bilibili.com/platform/upload/video/frame".into(),
        },
        Platform {
            key: "kuaishou".into(),
            label: "快手创作者服务中心".into(),
            url: "https://cp.kuaishou.com/article/publish/video".into(),
        },
    ]
}

// ---------------------------------------------------------------------------
// 剪贴板：直接用 Win32 API，不拼 shell 命令、不起 clip.exe 子进程，避免注入。
// Cargo.toml 未开启 windows  crate 的 Win32_System_DataExchange feature，
// 因此这里用裸 extern 声明（链接 user32 / kernel32），保持自包含。
// ---------------------------------------------------------------------------
#[cfg(windows)]
mod win_clipboard {
    use std::ffi::c_void;

    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h_wnd: *mut c_void) -> i32;
        fn CloseClipboard() -> i32;
        fn EmptyClipboard() -> i32;
        fn SetClipboardData(u_format: u32, h_mem: *mut c_void) -> *mut c_void;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalAlloc(u_flags: u32, dw_bytes: usize) -> *mut c_void;
        fn GlobalFree(h_mem: *mut c_void) -> *mut c_void;
        fn GlobalLock(h_mem: *mut c_void) -> *mut c_void;
        fn GlobalUnlock(h_mem: *mut c_void) -> i32;
    }

    const GMEM_MOVEABLE: u32 = 0x0002;
    const CF_UNICODETEXT: u32 = 13;

    /// # Safety
    /// 仅使用 Win32 剪贴板 API；调用期间不持有其它剪贴板句柄。
    pub unsafe fn set_unicode_text(text: &str) -> Result<(), String> {
        // UTF-16LE + NUL 结尾
        let mut wide: Vec<u16> = text.encode_utf16().collect();
        wide.push(0);
        let bytes = wide.len().saturating_mul(2);

        let h_mem = GlobalAlloc(GMEM_MOVEABLE, bytes);
        if h_mem.is_null() {
            return Err("GlobalAlloc failed".into());
        }
        let ptr = GlobalLock(h_mem);
        if ptr.is_null() {
            GlobalFree(h_mem);
            return Err("GlobalLock failed".into());
        }
        std::ptr::copy_nonoverlapping(wide.as_ptr(), ptr as *mut u16, wide.len());
        GlobalUnlock(h_mem);

        if OpenClipboard(std::ptr::null_mut()) == 0 {
            GlobalFree(h_mem);
            return Err("OpenClipboard failed".into());
        }
        if EmptyClipboard() == 0 {
            CloseClipboard();
            GlobalFree(h_mem);
            return Err("EmptyClipboard failed".into());
        }
        let res = SetClipboardData(CF_UNICODETEXT, h_mem);
        CloseClipboard();
        if res.is_null() {
            // 失败时内存所有权仍归本进程，负责释放。
            GlobalFree(h_mem);
            return Err("SetClipboardData failed".into());
        }
        // 成功：HGLOBAL 归系统所有，此线程退出前不得释放。
        Ok(())
    }
}

/// 把文案写入系统剪贴板（UTF-16LE）。非 Windows 返回 Err。
pub fn copy_text(text: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        // SAFETY: 独立调用，无并发剪贴板操作。
        unsafe { win_clipboard::set_unicode_text(text) }
    }
    #[cfg(not(windows))]
    {
        let _ = text;
        Err("clipboard is only supported on Windows".into())
    }
}

// ---------------------------------------------------------------------------
// 打开浏览器 / 定位文件
// ---------------------------------------------------------------------------

#[cfg(windows)]
fn spawn_cmd(args: &[&str]) -> Result<(), String> {
    // 用参数数组，绝不拼字符串；空标题 "" 必须作为独立参数。
    let status = Command::new("cmd")
        .args(args)
        .status()
        .map_err(|e| format!("failed to spawn cmd: {}", e))?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("cmd exited with status {}", status))
    }
}

/// 打开平台官方上传页。key 必须在白名单内，否则 Err（绝不信任任意 url）。
pub fn open_platform(key: &str) -> Result<(), String> {
    let url = platforms()
        .into_iter()
        .find(|p| p.key == key)
        .map(|p| p.url)
        .ok_or_else(|| format!("unknown platform key: {}", key))?;

    #[cfg(windows)]
    {
        spawn_cmd(&["/c", "start", "", url.as_str()])
    }
    #[cfg(not(windows))]
    {
        let status = Command::new("xdg-open")
            .arg(&url)
            .status()
            .map_err(|e| format!("failed to open browser: {}", e))?;
        if status.success() {
            Ok(())
        } else {
            Err(format!("xdg-open exited with status {}", status))
        }
    }
}

/// 在资源管理器中定位文件（选中）。路径必须存在，否则 Err。
pub fn reveal_path(path: &str) -> Result<(), String> {
    if !Path::new(path).exists() {
        return Err(format!("path does not exist: {}", path));
    }
    #[cfg(windows)]
    {
        // explorer /select,<path> 作为单个参数传入；含空格时 Command 会自动加引号。
        // explorer /select 即使成功也常返回退出码 1，不能拿 status.success() 判成败；
        // spawn 成功即视为已交给资源管理器。
        let select_arg = format!("/select,{}", path);
        Command::new("explorer")
            .arg(&select_arg)
            .spawn()
            .map_err(|e| format!("failed to spawn explorer: {}", e))?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = path;
        Err("reveal_path is only supported on Windows".into())
    }
}

/// 用默认程序打开目录 / 文件。空标题 "" 作为独立参数，防止含空格路径被当标题。
pub fn open_path(path: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        spawn_cmd(&["/c", "start", "", path])
    }
    #[cfg(not(windows))]
    {
        let status = Command::new("xdg-open")
            .arg(path)
            .status()
            .map_err(|e| format!("failed to open path: {}", e))?;
        if status.success() {
            Ok(())
        } else {
            Err(format!("xdg-open exited with status {}", status))
        }
    }
}

// ---------------------------------------------------------------------------
// 发布包 ZIP 导出（对标秒出片「保存本机发布包 ZIP」）：
//   成片 + 封面 + 字幕 + 分平台文案.txt 打成 <成片名>-publish.zip，落在成片同目录。
//   只读本机渲染产物路径；texts 数量封顶，防前端塞垃圾。
// ---------------------------------------------------------------------------
#[derive(serde::Deserialize)]
pub struct PlatformText {
    pub platform: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub body: String,
}

#[derive(serde::Deserialize)]
pub struct PublishBundle {
    pub video: String,
    #[serde(default)]
    pub cover: Option<String>,
    #[serde(default)]
    pub subs: Option<String>,
    #[serde(default)]
    pub caption: String,
    #[serde(default)]
    pub texts: Vec<PlatformText>,
}

fn put_file(zip: &mut zip::ZipWriter<std::fs::File>, src: &Path, name: &str, stored: bool) -> Result<(), String> {
    use std::io::{Read, Write};
    let opts: zip::write::FileOptions<'_, '_, ()> = zip::write::FileOptions::default().compression_method(if stored {
        zip::CompressionMethod::Stored
    } else {
        zip::CompressionMethod::Deflated
    });
    zip.start_file(name, opts).map_err(|e| format!("zip start {}: {}", name, e))?;
    let mut f = std::fs::File::open(src).map_err(|e| format!("open {}: {}", name, e))?;
    let mut buf = vec![0u8; 1 << 16];
    loop {
        let n = f.read(&mut buf).map_err(|e| format!("read {}: {}", name, e))?;
        if n == 0 {
            break;
        }
        zip.write_all(&buf[..n]).map_err(|e| format!("write zip: {}", e))?;
    }
    Ok(())
}

pub fn export_zip(bundle: &PublishBundle) -> Result<String, String> {
    use std::io::Write;
    let vp = Path::new(&bundle.video);
    if !vp.is_file() {
        return Err("成片文件不存在，请先生成视频".into());
    }
    let stem = vp
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "video".into());
    let parent = vp.parent().ok_or("成片路径异常")?;
    let zpath = parent.join(format!("{}-publish.zip", stem));

    let mut zip = zip::ZipWriter::new(
        std::fs::File::create(&zpath).map_err(|e| format!("创建发布包失败: {}", e))?,
    );
    // 成片（已是压缩容器，Stored 提速）
    let vname = vp.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| "video.mp4".into());
    put_file(&mut zip, vp, &vname, true)?;
    // 封面 / 字幕（可选，缺失跳过不报错）
    if let Some(c) = &bundle.cover {
        let cp = Path::new(c);
        if cp.is_file() {
            let cn = cp.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| "cover.jpg".into());
            put_file(&mut zip, cp, &cn, false)?;
        }
    }
    if let Some(s) = &bundle.subs {
        let sp = Path::new(s);
        if sp.is_file() {
            let sn = sp.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| "subs.srt".into());
            put_file(&mut zip, sp, &sn, false)?;
        }
    }
    // 分平台文案（数量封顶 10，超限截断）
    let mut cap = String::new();
    if !bundle.caption.is_empty() {
        cap.push_str(&format!("【通用】\n{}\n\n", bundle.caption));
    }
    for pt in bundle.texts.iter().take(10) {
        cap.push_str(&format!("【{}】{}\n{}\n\n", pt.platform, pt.title, pt.body));
    }
    if !cap.is_empty() {
        let opts: zip::write::FileOptions<'_, '_, ()> = zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        zip.start_file("文案.txt", opts).map_err(|e| e.to_string())?;
        zip.write_all(cap.as_bytes()).map_err(|e| e.to_string())?;
    }
    zip.finish().map_err(|e| format!("打包收尾失败: {}", e))?;
    Ok(zpath.to_string_lossy().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_platform_whitelist() {
        let ps = platforms();
        assert_eq!(ps.len(), 5);
        for p in &ps {
            assert!(p.url.starts_with("https://"));
            assert!(!p.key.is_empty());
        }
        // 白名单 key 应可命中
        assert!(ps.iter().any(|p| p.key == "douyin"));
    }

    #[test]
    fn test_open_platform_rejects_unknown_key() {
        // 未知 key 必须直接 Err，且绝不启动任何进程。
        assert!(open_platform("__not_in_whitelist__").is_err());
        assert!(open_platform("javascript:alert(1)").is_err());
    }

    #[test]
    fn test_export_zip_bundles_files_and_text() {
        use std::io::Read;
        let dir = std::env::temp_dir().join(format!("wk-pubzip-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let video = dir.join("out.mp4");
        std::fs::write(&video, b"FAKE-MP4-BYTES").unwrap();
        let cover = dir.join("cover.jpg");
        std::fs::write(&cover, b"FAKE-JPG").unwrap();
        let bundle = PublishBundle {
            video: video.to_string_lossy().into(),
            cover: Some(cover.to_string_lossy().into()),
            subs: Some(dir.join("missing.srt").to_string_lossy().into()), // 缺失应跳过
            caption: "通用文案".into(),
            texts: vec![PlatformText { platform: "抖音".into(), title: "标题".into(), body: "正文".into() }],
        };
        let zp = export_zip(&bundle).unwrap();
        assert!(zp.ends_with("out-publish.zip"));
        let zf = std::fs::File::open(&zp).unwrap();
        let mut z = zip::ZipArchive::new(zf).unwrap();
        let names: Vec<String> = (0..z.len())
            .map(|i| z.by_index(i).unwrap().name().unwrap().to_string())
            .collect();
        assert!(names.iter().any(|n| n == "out.mp4"), "{:?}", names);
        assert!(names.iter().any(|n| n == "cover.jpg"), "{:?}", names);
        assert!(!names.iter().any(|n| n.contains("missing")), "{:?}", names);
        assert!(names.iter().any(|n| n == "文案.txt"), "{:?}", names);
        let mut f = z.by_name("文案.txt").unwrap();
        let mut s = String::new();
        f.read_to_string(&mut s).unwrap();
        assert!(s.contains("【抖音】标题") && s.contains("正文") && s.contains("【通用】"), "{s}");
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn test_export_zip_rejects_missing_video() {
        let bundle = PublishBundle {
            video: "Z:\\不存在的\\nope.mp4".into(),
            cover: None,
            subs: None,
            caption: String::new(),
            texts: vec![],
        };
        assert!(export_zip(&bundle).is_err());
    }
}
