# -*- coding: utf-8 -*-
"""
秒出视频 · 外部生图/生视频接入（可选增强）

原则（老板定的）：
  - 用户想接外部 API，用**他自己的** key、**他自己的**算力与额度
  - 我们不代理、不代付、不加价、不经手密钥
  - 不接就完全不影响出片（纯文字版式照常出片）

支持的生图后端（OpenAI 兼容 images 接口）：
  - 通义万相 / 阿里 DashScope 兼容模式
  - 硅基流动 SiliconFlow
  - OpenAI 官方 gpt-image-*
  - 任何 OpenAI 兼容 /v1/images/generations 的服务

支持的生视频后端：暂留接口，等确认后再开（见 README 里的说明）。
"""
import json
import os
import urllib.request

# 已知服务商预设（用户只要填 key，URL 与模型名自动带）
PROVIDERS = {
    "siliconflow": {
        "name": "硅基流动 SiliconFlow",
        "base": "https://api.siliconflow.cn/v1",
        "model": "Kwai-Kolors/Kolors",
        "key_env": "SILICONFLOW_API_KEY",
    },
    "dashscope": {
        "name": "通义万相（阿里 DashScope 兼容模式）",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "wanx-v1",
        "key_env": "DASHSCOPE_API_KEY",
    },
    "openai": {
        "name": "OpenAI 官方",
        "base": "https://api.openai.com/v1",
        "model": "gpt-image-1",
        "key_env": "OPENAI_API_KEY",
    },
    "custom": {
        "name": "自定义 OpenAI 兼容服务",
        "base": "",
        "model": "",
        "key_env": "MIAOCHU_IMAGE_KEY",
    },
}


def resolve_config(provider=None, base=None, model=None, key=None, env=None):
    """解析出可用的生图配置。返回 (ok, info)。
    优先级：显式参数 > 环境变量 > 预设。"""
    env = env or os.environ
    p = PROVIDERS.get((provider or "").lower())
    if p is None and base:
        p = PROVIDERS["custom"]
    if p is None:
        return False, {"error": "未知服务商 %r，可用：%s" % (provider, "、".join(PROVIDERS))}

    base = base or p["base"]
    model = model or p["model"]
    k = key or env.get(p["key_env"]) or env.get("MIAOCHU_IMAGE_KEY")
    if not base:
        return False, {"error": "自定义服务必须给 base URL"}
    if not model:
        return False, {"error": "必须指定模型名"}
    if not k:
        return False, {"error": "没有 API Key。请设置环境变量 %s，"
                              "或在场景里显式传 key（只存在本机，不上传）" % p["key_env"]}
    return True, {"base": base.rstrip("/"), "model": model, "key": k,
                  "provider": p["name"]}


def generate_image(prompt, out_path, size="1080x1920", provider=None, base=None,
                   model=None, key=None, env=None, timeout=180, extra=None):
    """调生图 API，下载图片到 out_path。
    返回 (ok, info)。ok=False 时 info["error"] 说明原因。"""
    ok, cfg = resolve_config(provider, base, model, key, env)
    if not ok:
        return False, cfg

    payload = {"model": cfg["model"], "prompt": prompt, "n": 1}
    # 竖版尺寸：尽量用服务支持的竖图规格
    if "1024x1792" in str(size) or "1792" in str(size):
        payload["size"] = "1024x1792"
    elif "1024x1536" in str(size):
        payload["size"] = "1024x1536"
    else:
        payload["size"] = "1024x1024"
    if extra:
        payload.update(extra)

    url = cfg["base"] + "/images/generations"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["key"]},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return False, {"error": "生图接口调用失败：%s" % e, "url": url}

    # 解析返回值：b64_json 或 url
    items = (data.get("data") or [])
    if not items:
        return False, {"error": "生图接口没返回图片数据", "raw": str(data)[:300]}
    it = items[0]
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    try:
        if it.get("b64_json"):
            import base64
            with open(out_path, "wb") as fh:
                fh.write(base64.b64decode(it["b64_json"]))
        elif it.get("url"):
            with urllib.request.urlopen(it["url"], timeout=timeout) as r:
                with open(out_path, "wb") as fh:
                    fh.write(r.read())
        else:
            return False, {"error": "生图返回格式不认识", "raw": str(it)[:200]}
    except Exception as e:
        return False, {"error": "下载/保存生图失败：%s" % e}

    return True, {"path": out_path, "provider": cfg["provider"], "model": cfg["model"]}


def describe_providers():
    """给用户看的可选服务商清单。"""
    lines = ["可选的生图服务商（用你自己的 key，不经手、不加价）：", ""]
    for k, v in PROVIDERS.items():
        lines.append("  %-14s %s" % (k, v["name"]))
        lines.append("  %-14s 模型默认 %s" % ("", v["model"] or "（需自己填）"))
        lines.append("  %-14s 环境变量 %s" % ("", v["key_env"]))
        lines.append("")
    lines.append("不接生图也能出片：画面走本地文字版式，功能不受影响。")
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe_providers())
