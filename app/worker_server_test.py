# -*- coding: utf-8 -*-
"""worker_server.py 端到端自测：握手/鉴权/接口/优雅退出。"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(APP, "worker_server.py")
TOKEN = secrets.token_hex(16)
READY = os.path.join(tempfile.gettempdir(), "wk_worker_ready_%s.json" % TOKEN[:8])


def _declared_version():
    """从 worker_server.py 源码读 WORKER_VERSION，避免升版漏改本测试硬编码。"""
    import re
    src = open(WORKER, encoding="utf-8").read()
    m = re.search(r'^WORKER_VERSION\s*=\s*["\']([^"\']+)["\']', src, re.M)
    return m.group(1) if m else None


def call(method, path, body=None, token=TOKEN):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path),
                                 data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "X-Worker-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


env = dict(os.environ)
env.update(WK_WORKER_TOKEN=TOKEN, WK_WORKER_PORT="0",
           WK_WORKER_READY_FILE=READY, PYTHONIOENCODING="utf-8")
if os.path.exists(READY):
    os.remove(READY)

p = subprocess.Popen([sys.executable, WORKER], env=env,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    # 握手
    deadline = time.time() + 30
    while time.time() < deadline and not os.path.exists(READY):
        if p.poll() is not None:
            raise RuntimeError("worker 提前退出 rc=%s\n%s" % (
                p.returncode, p.stderr.read().decode("utf-8", "ignore")))
        time.sleep(0.2)
    assert os.path.exists(READY), "握手文件未生成"
    info = json.load(open(READY, encoding="ascii"))
    PORT = info["port"]
    assert info["token"] == TOKEN and info["version"] == _declared_version()
    print("HANDSHAKE_OK port=%d pid=%d" % (PORT, info["pid"]))

    # 鉴权
    st, d = call("GET", "/api/health", token="wrong")
    assert st == 401 and d.get("error") == "unauthorized", (st, d)
    st, d = call("GET", "/api/health", token="")
    assert st == 401, (st, d)
    print("AUTH_401_OK")

    # 探活
    st, d = call("GET", "/api/health")
    assert st == 200 and d["ok"] and d["service"] == "weike-worker", (st, d)
    print("HEALTH_OK ffmpeg=%s ffprobe=%s kokoro=%s activated=%s" % (
        d["ffmpeg"], d["ffprobe"], d["kokoro"], d["activated"]))

    # 状态
    st, d = call("GET", "/api/state")
    assert st == 200 and "machine_code" in d and "credits" in d, (st, d)
    print("STATE_OK activated=%s credits=%s mc=%s" % (
        d["activated"], d["credits"], d["machine_code"]))

    # 纠偏读写
    st, d = call("GET", "/api/pronunciation")
    assert st == 200 and "重庆" in d["rules"], d
    st, d = call("POST", "/api/pronunciation", {"set": {"测试词": "测试捫"}})
    assert st == 200 and d["rules"].get("测试词") == "测试捫", d
    st, d = call("POST", "/api/pronunciation", {"delete": ["测试词"]})
    assert "测试词" not in d["rules"], d
    print("PRONUNCIATION_OK")

    # 音色列表
    st, d = call("GET", "/api/voices")
    assert st == 200 and len(d["presets"]) == 6, d
    print("VOICES_OK presets=%d cloned=%d" % (len(d["presets"]), len(d["cloned"])))

    # 生成校验（空文案应拒绝，不能起线程）
    st, d = call("POST", "/api/generate", {"scenes": []})
    assert st == 200 and d.get("ok") is False and "文案" in d.get("msg", ""), d
    print("GENERATE_GUARD_OK")

    # 进度
    st, d = call("GET", "/api/progress")
    assert st == 200 and d["stage"] == "待机", d
    print("PROGRESS_OK stage=%s" % d["stage"])

    # 缓存清理（批1-D）：删旧试听缓存与 3 天前录音，保护新鲜录音
    vc = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                      "WeikeDigitalHuman", "voice_cache")
    os.makedirs(vc, exist_ok=True)
    oldw = os.path.join(vc, "wkcachetest.wav")
    with open(oldw, "wb") as _f:
        _f.write(b"RIFF" + b"\0" * 512)
    os.utime(oldw, (time.time() - 86400, time.time() - 86400))
    rc = os.path.join(tempfile.gettempdir(), "WeikeClone")
    os.makedirs(rc, exist_ok=True)
    rec_old = os.path.join(rc, "wkrec_old.wav")
    rec_new = os.path.join(rc, "wkrec_new.wav")
    for _fp, _age in ((rec_old, 4 * 86400), (rec_new, 60)):
        with open(_fp, "wb") as _f:
            _f.write(b"RIFF" + b"\0" * 512)
        os.utime(_fp, (time.time() - _age, time.time() - _age))
    st, d = call("POST", "/api/cache/clean", {})
    assert st == 200 and d.get("ok") is True, (st, d)
    assert not os.path.exists(oldw), "旧试听缓存应被删"
    assert not os.path.exists(rec_old), "3天前录音应被删"
    assert os.path.exists(rec_new), "新鲜录音必须保留"
    assert d.get("files", 0) >= 2, d
    try:
        os.remove(rec_new)
    except OSError:
        pass
    print("CACHE_CLEAN_OK files=%s dirs=%s freed_mb=%s" % (d["files"], d.get("dirs"), d["freed_mb"]))

    # 精剪接口（批4）：清单读取 + 入参校验（只走校验路径，不起真渲染）
    _od = tempfile.mkdtemp()
    os.makedirs(os.path.join(_od, "parts"), exist_ok=True)
    with open(os.path.join(_od, "parts", "recut.json"), "w", encoding="utf-8") as _f:
        json.dump({"version": 1, "mode": "graphic",
                   "marks": [{"index": 0, "text": "第一句", "start": 0, "end": 2, "duration": 2},
                             {"index": 1, "text": "第二句", "start": 2, "end": 4, "duration": 2}]}, _f)
    st, d = call("POST", "/api/recut/info", {"out_dir": _od})
    assert st == 200 and d.get("ok") and len(d["sentences"]) == 2, d
    assert d["sentences"][1]["text"] == "第二句", d
    st, d = call("POST", "/api/recut", {"out_dir": _od, "keep": []})
    assert d.get("ok") is False and "勾选" in d["msg"], d
    st, d = call("POST", "/api/recut", {"out_dir": _od, "keep": ["x"]})
    assert d.get("ok") is False and "不合法" in d["msg"], d
    st, d = call("POST", "/api/recut", {"out_dir": tempfile.mkdtemp(), "keep": [0]})
    assert d.get("ok") is False and "精剪" in d["msg"], d
    st, d = call("POST", "/api/recut/info", {"out_dir": tempfile.mkdtemp()})
    assert d.get("ok") is False, d
    print("RECUT_GUARD_OK")

    # 中转代理白名单
    st, d = call("POST", "/api/relay", {"action": "__nope__"})
    assert st == 200 and d.get("ok") is False, d
    print("RELAY_GUARD_OK")

    # 404
    st, d = call("GET", "/api/nope")
    assert st == 404, (st, d)
    print("404_OK")

    # 优雅退出
    st, d = call("GET", "/api/shutdown")
    assert st == 200 and d.get("ok"), (st, d)
    p.wait(timeout=10)
    print("SHUTDOWN_OK rc=%d" % p.returncode)
    print("ALL_OK")
finally:
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    if os.path.exists(READY):
        try:
            os.remove(READY)
        except Exception:
            pass
    err = p.stderr.read().decode("utf-8", "ignore")
    if err.strip():
        print("--- worker stderr ---")
        print(err[-3000:])
