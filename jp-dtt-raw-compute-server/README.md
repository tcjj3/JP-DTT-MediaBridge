# JP-DTT Raw Compute Worker — MediaBridge v0.2.0-alpha24

这是上传的 `JP-DTT-GPU-Worker-v0.1.3f` 的传输层迁移版。模型逻辑继续使用原始
`worker.py`：

- faster-whisper `large-v3-turbo`
- CUDA `float16`
- 当前已验证的 14B GGUF
- 原有 llama-cpp-python / llama-cli 选择逻辑
- 原有常驻 llama-cli、`/clear`、唯一 BEGIN/END 标记分帧
- 原有提示词、译文校验、错误文本拒绝和 single-turn fallback

参考脚本只用于最小 Raw Socket HTTP 写法，不属于运行组件，也不作为翻译后端。

## r5 译文假名误判与自动修正

旧版只要译文中的平假名／片假名比例超过 16%，就认为整句没有翻译。该规则会误伤
包含日文拟声词、标题或专名的正常中文字幕。r5 改为联合判断：

- 假名绝对数量；
- 汉字数量；
- 候选译文与日文源文的相似度；
- 候选假名与源文假名的重合度。

整句日文照抄和明显未翻译的长片段仍会被拒绝；短日文引语及必要专名可以保留。
若候选确实仍以日文为主，Worker 会在已经加载的常驻 14B 进程内执行一次明确的
简体中文修正，不再重启后用同一提示重复生成两次。只有常驻修正仍失败时，才进入
原有 single-turn validated fallback。

## r4 常驻 llama-cli 分帧修复

部分 llama.cpp Windows 交互版本会在 stdout 输出 `/clear` 帮助、提示符和
`Chat history cleared.`，并且 14B 模型偶尔只在结束标记中漏掉请求 ID 的一两个字符。
译文本身仍然正确，旧解析器却会因 BEGIN/END ID 不完全一致而拒绝结果。

现在采用：

- 精确的当前请求起始标记：`[[JP_DTT_BEGIN:<id>]]`；
- 更容易稳定生成的固定结束标记：`[[JP_DTT_END]]`；
- 向后兼容旧式 `[[JP_DTT_END:<id>]]`，且只在已经找到当前请求的精确 BEGIN 后
  才接受被模型轻微改写的 END ID；
- `/clear` 完成确认和 stdout 噪声排空。

这不会放宽不同请求之间的匹配：请求隔离仍由精确 BEGIN ID、串行翻译锁和每轮
stdout 清空共同保证。

## Compute Token 配置

公开版本不再提供可直接使用的共享默认 Token。Worker 与 WebBridge 必须显式配置相同的 ASCII Token：

```text
JP_DTT_COMPUTE_TOKEN=<your-long-random-token>
```

历史包中的 `jp-dtt-local-raw-http-v1` 与 `replace-with-a-long-random-token` 仅作为迁移识别值保留，当前版本会拒绝使用它们启动。Worker 日志只打印 Token 指纹，不打印完整 Token。

## 启动与命令行监听参数

```bat
start-worker.bat --bind-host 192.168.19.1 --port 5233 ^
  --allowed-clients 127.0.0.1,192.168.19.128
```

完整参数：

```text
--bind-host IP          Raw HTTP 监听地址，也可写 --host
--port PORT             Raw HTTP 监听端口
--allowed-clients LIST  逗号分隔的来源 IP 白名单
--token TOKEN           覆盖请求 Token，仅允许 ASCII
--shared-folder         手动启用旧 Shared Folder fallback
```

使用自定义 Token：

```bat
start-worker.bat --bind-host 192.168.19.1 --port 5233 ^
  --allowed-clients 127.0.0.1,192.168.19.128 ^
  --token MY-PRIVATE-ASCII-TOKEN
```

VM 端必须同时使用：

```text
--compute-token MY-PRIVATE-ASCII-TOKEN
```

## API 与传输

- `GET /health`
- `GET /v1/status`
- `POST /v1/asr`
- `POST /v1/translate`
- `POST /v1/asr-translate`

`/v1/asr` 直接接收 16 kHz、mono、s16le PCM。日文提示词和热词通过 UTF-8
Base64 ASCII header 传输。所有实时数据只在内存中处理。

## 调度

- priority 0：final ASR
- priority 10：partial ASR
- priority 20：实时翻译
- priority 50：历史补译

ASR 与翻译使用独立工作线程，慢翻译不会占用 ASR worker。过期 partial 按
`client_id/session_id/cue_id/revision` 淘汰。


## alpha24-r1 Windows persistent llama-cli / routed-network hotfix

For hosts where all local traffic returns through a router/NAT and the apparent
source IP is not stable, the Raw HTTP worker now accepts CIDR entries and an
explicit token-only mode:

```bat
start-worker.bat --bind-host 0.0.0.0 --allow-any-client
```

`--allow-any-client` does **not** disable authentication; the `X-JP-DTT-Token`
is still required.  Use a custom `--token`/`JP_DTT_COMPUTE_TOKEN` if the bound
port can be reached by machines you do not trust.

The persistent Windows `llama-cli --simple-io` launcher now uses binary pipes
with explicit UTF-8 encoding/decoding.  If Windows rejects `CREATE_NO_WINDOW`
with `EINVAL`, it retries the same persistent process without that flag before
falling back to single-turn translation.

## alpha24-r2 Windows persistent translation note

When `JP_DTT_TRANSLATOR_BACKEND=auto`, the Worker now prefers `llama-server` for an external
persistent GGUF model after `llama-cpp-python`. If `JP_DTT_LLAMA_SERVER` is unset, it looks for
`llama-server.exe` beside `JP_DTT_LLAMA_CLI`. This avoids Windows interactive-stdin pipe issues
seen with long-lived `llama-cli --simple-io` processes while keeping CLI fallbacks available.
## alpha24-r3 routed llama-server transport hotfix

The managed llama-server no longer hard-codes `127.0.0.1` as both the listen and
client address.  Three settings are independent:

- `JP_DTT_LLAMA_SERVER_BIND_HOST`: address passed to `llama-server --host`.
- `JP_DTT_LLAMA_SERVER_CONNECT_HOST`: address used by the Worker for `/health` and
  `/v1/chat/completions`.
- `JP_DTT_LLAMA_SERVER_BASE_URL`: highest-priority URL for an already-running or
  externally proxied llama-server.

Equivalent one-shot command-line overrides are available:

```bat
start-worker.bat --bind-host 0.0.0.0 --allow-any-client ^
  --llama-server-bind-host 0.0.0.0 ^
  --llama-server-connect-host 192.168.19.128
```

Replace the connect host with the address that is actually reachable from the
Worker host.  This is specifically intended for hosts where loopback/self-interface
traffic is unreliable and requests must traverse a router/NAT/proxy path.

Auto-managed llama-server instances are launched with `--api-key`; unless
`JP_DTT_LLAMA_SERVER_API_KEY` is explicitly set, the Worker compute token is reused.
The Worker sends the matching Bearer token for health and translation requests.



## alpha24-r4 shared-VRAM auto-fit hotfix

Windows validation of r3 reached `llama-server`, but the managed server inherited
`JP_DTT_LLAMA_GPU_LAYERS=-1` from the old example configuration and attempted a
full-GPU Qwen3-14B load beside the already resident Whisper model.  The CUDA
allocator then failed before `/health` could come up.

r4 changes the external llama.cpp memory policy:

- `JP_DTT_LLAMA_GPU_LAYERS=auto` is the recommended default.
- Legacy `-1` is migrated to auto-fit for `llama-server`/`llama-cli`, so an existing
  r3 `.env` does not keep forcing full GPU offload.
- `JP_DTT_LLAMA_GPU_LAYERS=all` explicitly requests full GPU offload.
- Numeric layer counts remain supported for manual tuning.
- When supported by the installed llama.cpp build, Worker passes `--fit on` plus
  `--fit-target` (default 2048 MiB) so Whisper retains VRAM headroom.
- Managed `llama-server` uses one parallel slot by default because Worker already
  serializes translation requests.

Expected startup log:

```text
[worker] llama-server memory-policy gpu_layers=auto-fit fit_target=2048MiB ctx=8192 parallel=1
[worker] llama-server bind=... connect=http://... auth=token
[worker] llama-server translator ready (persistent HTTP at http://...)
```

If full offload is desired deliberately, set:

```text
JP_DTT_LLAMA_GPU_LAYERS=all
```
