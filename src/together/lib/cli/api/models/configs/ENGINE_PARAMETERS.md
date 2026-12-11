# Engine parameters

`tg models configs edit <cr_id>` makes a new config from one of our certified configs with the engine parameters you set. It's in preview, open to accounts it's been enabled for.

```bash
tg models configs edit cr_xxxxxxxxxxxx                                   # edit in $VISUAL or $EDITOR
tg models configs edit cr_xxxxxxxxxxxx --set sglang.mem_fraction_static=0.9 --set smg.policy=round_robin
```

## How it works

- The new config is the certified config with your parameters applied. Deploy it like any other: `tg endpoints deploy ... --config <new cr_id>`.
- The parameters you save are the whole set. A parameter you remove goes back to the certified config's value. `--set` keeps the config's other parameters.
- Editing a config you already derived makes a new revision of it. Editing one of our certified configs, or a config shared with you, makes a new config in your project.
- A derived config isn't certified. We don't test it, and its endpoints aren't covered by our start-failure alerting.
- Saving the file unchanged, or quitting without saving, cancels. If the server refuses a value, the editor reopens with the reason at the top.

## The editor format

One section per engine, one `name: value` line per parameter:

```yaml
sglang:
  mem_fraction_static: 0.9
  enable_mixed_chunk: true
smg:
  policy: round_robin
```

- `sglang` and `vllm` parameters apply to the engine the config runs. Setting one for the other engine is refused.
- `smg` parameters apply to the SMG Gateway, for configs served behind it.
- A JSON value, such as `pooler_config`, can be written as is: `pooler_config: {"pooling_type": "MEAN"}`. With `--set`, quote it for your shell: `--set 'vllm.pooler_config={"pooling_type": "MEAN"}'`.
- A text value can't contain line breaks or `$`, or start with `-`.
- A boolean is turned on with `true`. Turning off a boolean the certified config turns on isn't supported: leave it out.
- You can't change a value the platform sets for you (shown as `$(...)` in the config).

## SGLang

| Parameter | Values | What it does |
|---|---|---|
| `mem_fraction_static` | 0.5 to 0.95 | Fraction of GPU memory for model weights and the KV cache pool. |
| `context_length` | integer, at most the certified config's | Maximum context length. |
| `chunked_prefill_size` | -1 to 1048576 | Maximum tokens per prefill chunk; -1 turns chunked prefill off. |
| `schedule_policy` | `lpm`, `random`, `fcfs`, `dfs-weight` | Order in which waiting requests are scheduled. |
| `enable_mixed_chunk` | `true` | Mix prefill and decode in one batch when chunked prefill is on. |

## vLLM

| Parameter | Values | What it does |
|---|---|---|
| `gpu_memory_utilization` | 0.5 to 0.95 | Fraction of GPU memory the engine may use. |
| `max_model_len` | integer, at most the certified config's | Maximum context length. |
| `max_num_seqs` | 1 to 4096 | Maximum sequences in one batch. |
| `enable_chunked_prefill` | `true` | Split long prefills into chunks batched with decodes. |
| `enable_prefix_caching` | `true` | Reuse the KV cache of shared prompt prefixes. |
| `pooler_config` | JSON object, up to 1024 bytes | Pooling for embedding and classification models, e.g. `{"pooling_type": "MEAN", "normalize": true}`. |

## SMG Gateway

| Parameter | Values | What it does |
|---|---|---|
| `policy` | `cache_aware`, `power_of_two`, `round_robin`, `random`, `least_load`, `prefix_hash` | How the gateway picks a worker for each request. |
| `request_timeout_secs` | 60 to 7200 | Seconds the gateway waits for a request to finish. |
| `tool_call_parser` | `cohere`, `deepseek`, `deepseek31`, `deepseek32`, `deepseek_v4`, `gemma4`, `glm45_moe`, `json`, `kimi_k3`, `llama`, `minimax_m2`, `minimax_m3`, `muse_glimmer`, `muse_spark`, `nemotron`, `onyx`, `passthrough`, `pythonic`, `qwen`, `qwen3_coder`, `qwen_coder`, `qwen_xml`, `sarashina`, `step3` | Parser for tool calls in the model's output. |
| `reasoning_parser` | `base`, `cohere_cmd`, `deepseek_r1`, `deepseek_v31`, `deepseek_v4`, `deepseek_v41`, `gemma4`, `glm45`, `hy_v4`, `inkling`, `kimi`, `kimi_k25`, `kimi_k3`, `kimi_thinking`, `minimax`, `minimax_m3`, `muse_glimmer`, `muse_spark`, `nano_v3`, `none`, `onyx`, `passthrough`, `qwen3`, `qwen3_thinking`, `step3`, `step3p5` | Parser for reasoning content in the model's output. |
