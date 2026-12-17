#!/usr/bin/env node
'use strict';
/**
 * Weike Workbench MCP Server (zero dependencies)
 * ------------------------------------------------
 * Exposes the local Weike AI workbench worker to MCP clients
 * (Claude Desktop / Cursor / WorkBuddy / Codex / any MCP client).
 *
 * The worker (app/worker_server.py) listens on 127.0.0.1 with a random port
 * and a token. This server discovers it from WK_WORKER_READY_FILE (or the
 * newest %TEMP%/wk_worker_ready_*.json), or from WK_WORKER_URL +
 * WK_WORKER_TOKEN environment variables.
 */

const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const readline = require('readline');

const SERVER_INFO = { name: 'weike-workbench', version: '0.1.0' };

// ---------- worker discovery ----------
function discover() {
  if (process.env.WK_WORKER_URL && process.env.WK_WORKER_TOKEN) {
    return { base: process.env.WK_WORKER_URL.replace(/\/$/, ''), token: process.env.WK_WORKER_TOKEN };
  }
  const candidates = [];
  if (process.env.WK_WORKER_READY_FILE) candidates.push(process.env.WK_WORKER_READY_FILE);
  try {
    for (const name of fs.readdirSync(os.tmpdir())) {
      if (/^wk_worker_ready_.*\.json$/.test(name)) candidates.push(path.join(os.tmpdir(), name));
    }
  } catch (_) { /* ignore unreadable temp dir */ }

  const withTime = candidates
    .map(f => { try { return { f, m: fs.statSync(f).mtimeMs }; } catch (_) { return null; } })
    .filter(Boolean)
    .sort((a, b) => b.m - a.m);

  for (const { f } of withTime) {
    try {
      const info = JSON.parse(fs.readFileSync(f, 'utf8'));
      if (info.port && info.token) {
        return { base: `http://127.0.0.1:${info.port}`, token: info.token };
      }
    } catch (_) { /* try next */ }
  }
  throw new Error(
    'Cannot find a running Weike worker. Start the workbench first (python app/worker_server.py), ' +
    'or set WK_WORKER_URL and WK_WORKER_TOKEN.'
  );
}

function request(method, endpoint, body) {
  const { base, token } = discover();
  const url = new URL(endpoint, base + '/');
  const payload = body === undefined ? null : JSON.stringify(body);
  const headers = { 'X-Worker-Token': token, 'Accept': 'application/json' };
  if (payload !== null) {
    headers['Content-Type'] = 'application/json';
    headers['Content-Length'] = Buffer.byteLength(payload);
  }
  return new Promise((resolve, reject) => {
    const req = http.request({
      hostname: url.hostname,
      port: url.port || 80,
      path: url.pathname + url.search,
      method,
      headers,
      timeout: 120000
    }, res => {
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        try { resolve(JSON.parse(text)); }
        catch (_) { resolve({ ok: res.statusCode === 200, raw: text }); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('worker request timed out')));
    req.on('error', reject);
    if (payload !== null) req.write(payload);
    req.end();
  });
}

// ---------- MCP tools ----------
const TOOLS = [
  {
    name: 'weike_health',
    description: 'Check the local Weike workbench: ffmpeg/ffprobe/kokoro availability and activation state.',
    inputSchema: { type: 'object', properties: {} }
  },
  {
    name: 'weike_state',
    description: 'Read workbench state: machine code, balance (seconds) and service mode.',
    inputSchema: { type: 'object', properties: {} }
  },
  {
    name: 'weike_pricing',
    description: 'Read the current billing rules (per-second rates, packages).',
    inputSchema: { type: 'object', properties: {} }
  },
  {
    name: 'weike_voices',
    description: 'List available preset and cloned voices.',
    inputSchema: { type: 'object', properties: {} }
  },
  {
    name: 'weike_script',
    description: 'Generate a short-video script (title, cover title, caption, hashtags, scenes) from a topic. Requires DeepSeek BYOK key or hosted mode.',
    inputSchema: {
      type: 'object',
      properties: {
        topic: { type: 'string', description: 'The topic, e.g. 新手怎么挑空气炸锅' },
        sentences: { type: 'integer', description: 'Approximate number of spoken sentences' },
        video_type: { type: 'string', description: '知识口播 / 带货种草 / 门店日常 / 促销播报 / 动态PPT ...' },
        duration_key: { type: 'string', enum: ['15秒', '30秒', '60秒', '90秒'] },
        variants: { type: 'integer', description: 'How many script variants' },
        persona: { type: 'string', description: 'Account persona / tone constraints' }
      },
      required: ['topic']
    }
  },
  {
    name: 'weike_generate',
    description: 'Start a local rendering job. Pass the full job params (scenes are required). Returns a job_id; poll with weike_progress.',
    inputSchema: {
      type: 'object',
      properties: {
        mode: { type: 'string', description: 'graphic / mixcut / digital_human / pip' },
        scenes: { type: 'array', items: { type: 'object' }, description: 'Script scenes from weike_script or your own: [{text, layout}]' },
        title: { type: 'string' },
        caption: { type: 'string' },
        hashtags: { type: 'string' },
        cover_title: { type: 'string' },
        video_type: { type: 'string' },
        duration_key: { type: 'string', enum: ['15秒', '30秒', '60秒', '90秒'] },
        voice_key: { type: 'string', description: 'Preset voice name' },
        out_dir: { type: 'string', description: 'Output directory (absolute path)' },
        style_id: { type: 'string' },
        aspect: { type: 'string', enum: ['portrait', 'landscape'] },
        subtitle_lang: { type: 'string', description: 'zh / zh-en' }
      },
      required: ['scenes']
    },
    required: ['scenes']
  },
  {
    name: 'weike_progress',
    description: 'Poll the current rendering job: stage, percentage, result path or error.',
    inputSchema: { type: 'object', properties: {} }
  }
];

async function callTool(name, args) {
  switch (name) {
    case 'weike_health': return request('GET', '/api/health');
    case 'weike_state': return request('GET', '/api/state');
    case 'weike_pricing': return request('GET', '/api/pricing');
    case 'weike_voices': return request('GET', '/api/voices');
    case 'weike_script': return request('POST', '/api/script', args || {});
    case 'weike_generate': return request('POST', '/api/generate', { params: args || {} });
    case 'weike_progress': return request('GET', '/api/progress');
    default: throw new Error(`Unknown tool: ${name}`);
  }
}

// ---------- JSON-RPC over stdio ----------
function send(obj) { process.stdout.write(JSON.stringify(obj) + '\n'); }

function ok(id, result) { send({ jsonrpc: '2.0', id, result }); }
function fail(id, code, message) { send({ jsonrpc: '2.0', id, error: { code, message } }); }

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', async line => {
  if (!line.trim()) return;
  let msg;
  try { msg = JSON.parse(line); }
  catch (_) { return fail(null, -32700, 'Parse error'); }

  const id = msg.id;
  const method = msg.method;
  if (method && method.startsWith('notifications/')) return;

  try {
    if (method === 'initialize') {
      return ok(id, {
        protocolVersion: '2024-11-05',
        capabilities: { tools: { listChanged: false } },
        serverInfo: SERVER_INFO
      });
    }
    if (method === 'ping') return ok(id, {});
    if (method === 'tools/list') return ok(id, { tools: TOOLS });
    if (method === 'tools/call') {
      const { name, arguments: args } = msg.params || {};
      try {
        const data = await callTool(name, args);
        const text = typeof data === 'string' ? data : JSON.stringify(data, null, 2);
        return ok(id, { content: [{ type: 'text', text }], isError: data && data.ok === false });
      } catch (e) {
        return ok(id, {
          content: [{ type: 'text', text: `Weike worker error: ${e && e.message ? e.message : String(e)}` }],
          isError: true
        });
      }
    }
    return fail(id, -32601, `Method not found: ${method}`);
  } catch (e) {
    return fail(id, -32603, e && e.message ? e.message : String(e));
  }
});

process.on('SIGINT', () => process.exit(0));
process.on('SIGTERM', () => process.exit(0));
