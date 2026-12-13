# -*- coding: utf-8 -*-
"""激活桥接层 · AGPL 社区版：免激活，所有本地功能开箱即用。

原商业版通过 license_tool.py 做 MT1- 机器码 + Ed25519 激活码验签；
社区版剥离该商业激活体系（license_tool.py 不随开源仓分发），保留同一
API 接口（machine_code / tail / is_activated / activate），上层代码
（worker_server / pipeline）零改动即可运行。托管态计费与激活由自建
中转服务承担，见 relay_client.py。
"""
import hashlib
import platform
import uuid


def machine_code() -> str:
    """本机设备指纹（社区版通用格式）：硬件+系统信息哈希前 16 位 hex。
    仅用于自建中转的设备注册（一机一号），与商业激活体系无关。"""
    raw = "|".join([
        platform.node() or "",
        platform.machine() or "",
        platform.system() + platform.release(),
        str(uuid.getnode()),          # MAC
        str(uuid.UUID(int=uuid.getnode())),
        platform.processor() or "",
    ])
    return "WK-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16].upper()


def tail() -> str:
    mc = machine_code()
    return mc[-4:] if mc else ""


def is_activated() -> bool:
    """社区版免激活：恒 True，全部本地功能（含 BYOK 直连）开箱即用。"""
    return True


def activate(key: str):
    """社区版无激活码体系。想用托管服务（零配置计费/克隆音色）请在
    设置 → AI 服务模式切换或对接自建中转。"""
    return False, "社区版无需激活，所有功能已开放。托管服务请在「AI 服务模式」里切换。"


if __name__ == "__main__":
    print("machine:", machine_code(), "activated:", is_activated())
