# Weike Workbench MCP Server

把本机「微客 AI 自媒体工作台」的出片能力暴露给任何支持 MCP 的 AI 助手：让 Claude / Cursor / WorkBuddy 直接帮你写分镜、起渲染、查进度。

零依赖，Node.js 18+ 即可运行。

## 前置条件

1. 工作台正在运行（官方版打开客户端，或源码模式 `python app/worker_server.py`）。worker 会打印 `WORKER_READY {port, token}`，并写握手文件到临时目录。
2. 文案工具需要 DeepSeek BYOK key（社区版自带密钥）或官方托管账号；纯离线模式可自己写 `scenes` 直接调 `weike_generate`。

MCP Server 会自动从 `%TEMP%\wk_worker_ready_*.json` 找到本地 worker 的地址和 token；也可以显式指定：

```bash
set WK_WORKER_URL=http://127.0.0.1:53210
set WK_WORKER_TOKEN=你的worker_token
```

## 客户端配置

### Claude Desktop / Cursor / WorkBuddy

在 MCP 配置里加：

```json
{
  "mcpServers": {
    "weike": {
      "command": "node",
      "args": ["D:\\path\\to\\weike-workbench\\mcp\\server.js"]
    }
  }
}
```

如果机器上有多个 Node 版本，用绝对路径指向 `node.exe` 亦可。

### Codex / 其他支持 stdio MCP 的客户端

启动命令：`node <仓库路径>/mcp/server.js`，协议为标准 MCP stdio（换行分隔 JSON-RPC）。

## 可用工具

| 工具 | 作用 |
|---|---|
| `weike_health` | 检查本机 ffmpeg / ffprobe / Kokoro 与激活状态 |
| `weike_state` | 机器码、余额（秒）、服务模式 |
| `weike_pricing` | 当前计费规则与套餐 |
| `weike_voices` | 预设音色与克隆音色列表 |
| `weike_script` | 用主题生成分镜脚本（标题、封面标题、发布文案、话题、scenes） |
| `weike_generate` | 提交本地渲染任务，返回 `job_id` |
| `weike_progress` | 轮询当前任务进度、成片路径或错误 |

典型用法：

1. 对用户说「帮我把『新手怎么挑空气炸锅』做成一条 30 秒纯图文视频」；
2. 助手调用 `weike_script({topic, duration_key:"30秒", video_type:"知识口播"})`；
3. 把返回的 `scenes` 交给 `weike_generate({mode:"graphic", scenes, out_dir:"D:\\output"})`；
4. 用 `weike_progress` 轮询，完成后告诉用户成片路径。

## 安全说明

- 此 Server 只连接本机 `127.0.0.1` 的 worker，不往外发数据。
- API key 始终留在用户本机，不经过本 Server 或任何第三方。
- 工作台的 `X-Worker-Token` 从本地握手文件读取；找不到 worker 时会给出明确报错。
