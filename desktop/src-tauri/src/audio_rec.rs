//! cpal 录音 → 16kHz / mono / 16bit WAV。
//!
//! 设计要点：
//!   - 音频采集回调里绝不做文件 IO：只把转换后的采样 push 进 Mutex<Vec<i16>>
//!     并更新 AtomicU32 电平，避免回调卡顿。
//!   - start() 只写 44 字节 WAV 头占位并启动输入流；stop() 停流后一次性回填
//!     头（数据长度 / 总长度）并写入 PCM 数据。
//!   - 设备原生采样率不是 16k 时用线性插值重采样（仅标准库）。

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

pub struct Recorder {
    /// f32 电平的位模式（RMS 0.0~1.0）
    level: Arc<AtomicU32>,
    /// 设备采样率下的 mono i16 采样，stop 时重采样到 16k 并写盘
    samples: Arc<Mutex<Vec<i16>>>,
    stream: Option<cpal::Stream>,
    out_path: Option<PathBuf>,
    device_rate: u32,
}

impl Default for Recorder {
    fn default() -> Self {
        Self::new()
    }
}

impl Recorder {
    pub fn new() -> Self {
        Self {
            level: Arc::new(AtomicU32::new(0.0f32.to_bits())),
            samples: Arc::new(Mutex::new(Vec::new())),
            stream: None,
            out_path: None,
            device_rate: 16000,
        }
    }

    /// 建 WAV 头占位文件，启动默认输入设备的采集流；返回后录音在后台线程持续。
    pub fn start(&mut self, out_path: &Path) -> Result<(), String> {
        if self.stream.is_some() {
            return Err("already recording; call stop() first".into());
        }
        // 清空上次残留
        if let Ok(mut g) = self.samples.lock() {
            g.clear();
        }
        self.level.store(0.0f32.to_bits(), Ordering::Relaxed);

        // 先写 44 字节占位头（主线程 IO，不在音频回调里）
        create_wav_placeholder(out_path)?;

        let host = cpal::default_host();
        let device = host
            .default_input_device()
            .ok_or_else(|| "no default input device found".to_string())?;
        let supported = device
            .default_input_config()
            .map_err(|e| format!("default_input_config failed: {}", e))?;
        let device_rate = supported.sample_rate().0;
        let sample_format = supported.sample_format();
        let config: cpal::StreamConfig = supported.into();

        let level = Arc::clone(&self.level);
        let samples = Arc::clone(&self.samples);
        let stream = match sample_format {
            cpal::SampleFormat::I8 => build_stream::<i8>(&device, &config, samples, level),
            cpal::SampleFormat::I16 => build_stream::<i16>(&device, &config, samples, level),
            cpal::SampleFormat::I32 => build_stream::<i32>(&device, &config, samples, level),
            cpal::SampleFormat::I64 => build_stream::<i64>(&device, &config, samples, level),
            cpal::SampleFormat::U8 => build_stream::<u8>(&device, &config, samples, level),
            cpal::SampleFormat::U16 => build_stream::<u16>(&device, &config, samples, level),
            cpal::SampleFormat::U32 => build_stream::<u32>(&device, &config, samples, level),
            cpal::SampleFormat::U64 => build_stream::<u64>(&device, &config, samples, level),
            cpal::SampleFormat::F32 => build_stream::<f32>(&device, &config, samples, level),
            cpal::SampleFormat::F64 => build_stream::<f64>(&device, &config, samples, level),
            _ => Err(format!("unsupported sample format: {:?}", sample_format)),
        }?;

        stream
            .play()
            .map_err(|e| format!("failed to start input stream: {}", e))?;

        self.stream = Some(stream);
        self.out_path = Some(out_path.to_path_buf());
        self.device_rate = device_rate;
        Ok(())
    }

    /// 停流、回填 WAV 头并写 PCM；返回 (文件路径, 秒数)。
    pub fn stop(&mut self) -> Result<(String, f64), String> {
        let stream = self
            .stream
            .take()
            .ok_or_else(|| "not recording".to_string())?;
        // 释放流即停止采集（drop 会关闭设备）
        stream
            .pause()
            .map_err(|e| format!("failed to pause stream: {}", e))?;
        drop(stream);

        let out_path = self
            .out_path
            .take()
            .ok_or_else(|| "no output path recorded".to_string())?;
        let raw = {
            let guard = self
                .samples
                .lock()
                .map_err(|_| "sample buffer lock poisoned".to_string())?;
            guard.clone()
        };
        let pcm = resample_linear(&raw, self.device_rate, TARGET_RATE);
        finalize_wav(&out_path, &pcm)?;

        let seconds = pcm.len() as f64 / TARGET_RATE as f64;
        Ok((out_path.to_string_lossy().into_owned(), seconds))
    }

    /// 当前 RMS 电平 0.0~1.0，供前端画波形。
    pub fn level(&self) -> f32 {
        f32::from_bits(self.level.load(Ordering::Relaxed)).clamp(0.0, 1.0)
    }
}

const TARGET_RATE: u32 = 16000;
const WAV_HEADER_LEN: usize = 44;

/// 唯一的音频采集回调构造处。回调内只做数值转换 + 更新电平 + push 采样，无文件 IO。
fn build_stream<E>(
    device: &cpal::Device,
    config: &cpal::StreamConfig,
    samples: Arc<Mutex<Vec<i16>>>,
    level: Arc<AtomicU32>,
) -> Result<cpal::Stream, String>
where
    E: cpal::SizedSample + 'static,
    f32: cpal::FromSample<E>,
{
    let channels = config.channels as usize;
    if channels == 0 {
        return Err("invalid channel count: 0".into());
    }

    let stream = device
        .build_input_stream(
            config,
            move |data: &[E], _: &cpal::InputCallbackInfo| {
                // 逐帧下混为 mono（各通道 f32 求平均）
                let mut mono: Vec<f32> = Vec::with_capacity(data.len() / channels);
                for frame in data.chunks(channels) {
                    let mut sum = 0.0f32;
                    for s in frame {
                        sum += cpal::Sample::to_sample::<f32>(*s);
                    }
                    mono.push(sum / channels as f32);
                }

                // RMS 电平
                let rms = if mono.is_empty() {
                    0.0
                } else {
                    let mut sum_sq = 0.0f64;
                    for &v in &mono {
                        sum_sq += (v as f64) * (v as f64);
                    }
                    (sum_sq / mono.len() as f64).sqrt().min(1.0) as f32
                };
                level.store(rms.to_bits(), Ordering::Relaxed);

                // f32 -> i16 并追加到采样缓冲（不做 IO）
                if let Ok(mut guard) = samples.lock() {
                    for &v in &mono {
                        let scaled = (v * 32767.0).round();
                        let clamped = scaled.max(-32768.0).min(32767.0) as i16;
                        guard.push(clamped);
                    }
                }
            },
            |err| eprintln!("[audio_rec] input stream error: {}", err),
            None,
        )
        .map_err(|e| format!("build_input_stream failed: {}", e))?;
    Ok(stream)
}

/// 线性插值重采样 mono 采样。from_rate == to_rate 时原样返回。
fn resample_linear(input: &[i16], from_rate: u32, to_rate: u32) -> Vec<i16> {
    if input.is_empty() || from_rate == 0 || to_rate == 0 {
        return Vec::new();
    }
    if from_rate == to_rate {
        return input.to_vec();
    }

    let ratio = from_rate as f64 / to_rate as f64; // 每个输出样本对应的输入位置步长
    let out_len = ((input.len() as f64) / ratio).round() as usize;
    let mut out = Vec::with_capacity(out_len);
    let last = input.len() - 1;
    for i in 0..out_len {
        let pos = i as f64 * ratio;
        let idx = pos.floor() as usize;
        let frac = pos - idx as f64;
        let a = input[idx.min(last)] as f64;
        let b = input[(idx + 1).min(last)] as f64;
        let v = a + (b - a) * frac;
        out.push(v.round().max(-32768.0).min(32767.0) as i16);
    }
    out
}

/// 生成 44 字节标准 PCM WAV 头。
fn wav_header(data_len: u32, sample_rate: u32, channels: u16, bits: u16) -> [u8; WAV_HEADER_LEN] {
    let mut h = [0u8; WAV_HEADER_LEN];
    h[0..4].copy_from_slice(b"RIFF");
    h[4..8].copy_from_slice(&(36u32 + data_len).to_le_bytes());
    h[8..12].copy_from_slice(b"WAVE");
    h[12..16].copy_from_slice(b"fmt ");
    h[16..20].copy_from_slice(&16u32.to_le_bytes()); // PCM chunk 长度
    h[20..22].copy_from_slice(&1u16.to_le_bytes()); // PCM 格式
    h[22..24].copy_from_slice(&channels.to_le_bytes());
    h[24..28].copy_from_slice(&sample_rate.to_le_bytes());
    let byte_rate = sample_rate * channels as u32 * (bits as u32 / 8);
    h[28..32].copy_from_slice(&byte_rate.to_le_bytes());
    let block_align = channels * (bits / 8);
    h[32..34].copy_from_slice(&block_align.to_le_bytes());
    h[34..36].copy_from_slice(&bits.to_le_bytes());
    h[36..40].copy_from_slice(b"data");
    h[40..44].copy_from_slice(&data_len.to_le_bytes());
    h
}

fn create_wav_placeholder(path: &Path) -> Result<(), String> {
    use std::io::Write;
    let mut f = std::fs::File::create(path)
        .map_err(|e| format!("create wav failed: {}", e))?;
    // 16kHz / mono / 16bit，数据长度先用 0 占位
    f.write_all(&wav_header(0, TARGET_RATE, 1, 16))
        .map_err(|e| format!("write wav header failed: {}", e))?;
    Ok(())
}

/// 回填 WAV 头（数据长度 / 总长度），再写入 16bit PCM 数据。
fn finalize_wav(path: &Path, pcm: &[i16]) -> Result<(), String> {
    use std::io::{Seek, SeekFrom, Write};
    let data_len = (pcm.len().saturating_mul(2)) as u32;
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .open(path)
        .map_err(|e| format!("open wav for finalize failed: {}", e))?;

    f.seek(SeekFrom::Start(0))
        .map_err(|e| format!("seek wav header failed: {}", e))?;
    f.write_all(&wav_header(data_len, TARGET_RATE, 1, 16))
        .map_err(|e| format!("rewrite wav header failed: {}", e))?;
    f.seek(SeekFrom::Start(WAV_HEADER_LEN as u64))
        .map_err(|e| format!("seek wav data failed: {}", e))?;
    for &s in pcm {
        f.write_all(&s.to_le_bytes())
            .map_err(|e| format!("write wav data failed: {}", e))?;
    }
    f.set_len(WAV_HEADER_LEN as u64 + data_len as u64)
        .map_err(|e| format!("set wav length failed: {}", e))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn temp_path(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!("weike_audio_{}_{}.wav", name, std::process::id()))
    }

    #[test]
    fn test_wav_header_layout() {
        let h = wav_header(100, 16000, 1, 16);
        assert_eq!(&h[0..4], b"RIFF");
        assert_eq!(&h[8..12], b"WAVE");
        assert_eq!(&h[12..16], b"fmt ");
        assert_eq!(&h[36..40], b"data");
        assert_eq!(u32::from_le_bytes([h[24], h[25], h[26], h[27]]), 16000);
        assert_eq!(u16::from_le_bytes([h[22], h[23]]), 1); // mono
        assert_eq!(u16::from_le_bytes([h[34], h[35]]), 16); // 16bit
        assert_eq!(u32::from_le_bytes([h[40], h[41], h[42], h[43]]), 100);
        assert_eq!(u32::from_le_bytes([h[4], h[5], h[6], h[7]]), 36 + 100);
    }

    #[test]
    fn test_resample_linear() {
        let src: Vec<i16> = vec![0, 1000, 2000, 3000];
        // 同采样率原样返回
        assert_eq!(resample_linear(&src, 16000, 16000), src);
        // 16k -> 8k 降采样，取偶数点
        let down = resample_linear(&src, 16000, 8000);
        assert_eq!(down.len(), 2);
        assert_eq!(down, vec![0i16, 2000i16]);
        // 空输入
        assert!(resample_linear(&[], 16000, 16000).is_empty());
    }

    #[test]
    fn test_placeholder_and_finalize() {
        let p = temp_path("roundtrip");
        let _ = fs::remove_file(&p);
        create_wav_placeholder(&p).unwrap();
        assert_eq!(fs::metadata(&p).unwrap().len(), WAV_HEADER_LEN as u64);

        let pcm: Vec<i16> = vec![0, 100, -100, 32767, -32768];
        finalize_wav(&p, &pcm).unwrap();
        let bytes = fs::read(&p).unwrap();
        assert_eq!(bytes.len(), WAV_HEADER_LEN + pcm.len() * 2);
        let data_len = u32::from_le_bytes([bytes[40], bytes[41], bytes[42], bytes[43]]) as usize;
        assert_eq!(data_len, pcm.len() * 2);
        assert_eq!(i16::from_le_bytes([bytes[44], bytes[45]]), 0);
        let n = bytes.len();
        assert_eq!(i16::from_le_bytes([bytes[n - 2], bytes[n - 1]]), -32768);
        fs::remove_file(&p).ok();
    }
}
