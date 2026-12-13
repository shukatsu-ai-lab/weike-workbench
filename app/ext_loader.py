# -*- coding: utf-8 -*-
"""worker 扩展模块加载器。

app/ext/*.py 里每个模块暴露 handle(handler, method, path, body) -> bool
返回 True 表示已响应（模块内自己调 handler._send(...)）。模块各自建缓存/建表，
互不干扰；新增能力不需要改 worker_server.py 的主路由链。
"""
import importlib
import os
import traceback

_EXT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ext")
_mods = None


def _load():
    """首次调用时按文件名顺序 import app/ext/*.py（跳过 _ 开头）。"""
    global _mods
    if _mods is None:
        _mods = []
        if os.path.isdir(_EXT_DIR):
            for fn in sorted(os.listdir(_EXT_DIR)):
                if fn.endswith(".py") and not fn.startswith("_"):
                    try:
                        _mods.append(importlib.import_module("ext." + fn[:-3]))
                    except Exception:
                        traceback.print_exc()
    return _mods


def dispatch(handler, method, path, body):
    """逐个问扩展模块；谁返回 True 就算已响应。"""
    for m in _load():
        fn = getattr(m, "handle", None)
        if fn and fn(handler, method, path, body):
            return True
    return False
