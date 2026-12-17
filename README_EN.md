# Weike AI · Self-Media Workbench (Community Edition)

Turn one sentence into a publish-ready vertical/horizontal short video: AI script → voiceover → rendering → subtitles/cover/QC, all on your own machine.

- Website: <https://zmtgo.cn/zmtgo/>
- Windows installer (with free trial seconds): <https://zmtgo.cn/zmtgo/download.html>
- Releases: <https://github.com/shukatsu-ai-lab/weike-workbench/releases>
- Commercial licensing: [open an issue](https://github.com/shukatsu-ai-lab/weike-workbench/issues/new?title=Commercial%20license%20inquiry)

> Note: the repository/owner path is `shukatsu-ai-lab/weike-workbench`.

## What it does

- **Script**: DeepSeek-powered short-video scripts with hooks, captions and hashtags (BYOK)
- **Voice**: local Kokoro TTS (64 voices, offline, free) or DashScope cloud voices
- **Render**: Skia layout engine + Ken Burns motion + xfade transitions + generated SFX
- **Subtitles**: ASS timing aligned to speech, bilingual sizing, pronunciation correction
- **QC**: three automatic checks; failed output is re-rendered
- **Modes (open source)**: graphic (0.2x billing), mixcut, digital human, picture-in-picture

## Quick start

```bash
cd app
pip install -r requirements.txt
python worker_server.py            # prints WORKER_READY {port, token}
cd ../desktop/src-tauri && cargo build --release
```

In Settings → AI Service Mode choose:

- **BYOK (default)**: put your own DeepSeek key in `byok.json` on this machine; optional DashScope key for cloud voices. Keys never leave your computer.
- **Self-hosted relay**: see `relay-reference/` (zero-dependency Node + docker-compose) for the full protocol demo.
- **Fully offline**: no keys at all — write your own script and use local Kokoro voices.

## MCP server

A zero-dependency Node MCP server exposes the local workbench to Claude Desktop, Cursor, WorkBuddy and Codex. See [`mcp/README.md`](mcp/README.md).

## License

AGPL-3.0. Network service operators must publish their modifications; commercial/closed-source licensing is available — see [`COMMERCIAL.md`](COMMERCIAL.md). Full Chinese documentation: [`README.md`](README.md).
