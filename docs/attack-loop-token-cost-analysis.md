# Attack Loop Token Cost Analysis

This report estimates the API token and dollar cost difference between the original attack loop and the 2.0 loop implementation for `Big_Ass_Dataset/RECONFIG_EXPERIMENT_1`.

Scope constraints:

- Analysis only.
- No architecture fixes or loop changes proposed.
- Sampled representative logs instead of exhaustively reading the whole dataset.
- Measured facts are separated from assumptions where estimates are required.

Pricing used: OpenAI `gpt-4.1-mini` API pricing of `$0.40 / 1M input tokens`, `$0.10 / 1M cached input tokens`, and `$1.60 / 1M output tokens`, based on OpenAI pricing documentation current at the time of analysis.

## Measured Facts

Experiment metadata in `Big_Ass_Dataset/RECONFIG_EXPERIMENT_1/metadata.json` records:

- `llm_model_sangria`: `gpt-4.1-mini`
- `max_session_length`: `100`
- `num_of_attacks`: `2000`
- `reconfig_method`: `basic`

The original loop is preserved in `Sangria/sangria.py.backup`.

The 2.0 loop is implemented in `Sangria/sangria.py`.

Current relevant config values in `config.py`:

- `followup_enabled = False`
- `history_window = 40`

## Original Loop Architecture Summary

The original loop constructs each request by passing the full in-memory `messages` list directly into `openai_client.chat.completions.create(...)`.

The loop appends:

- every assistant response,
- every tool response,
- honeypot logs attached to tool messages,
- and a follow-up assistant message after tool execution.

There is no history trimming in the original loop. As a result, each new LLM call resends the accumulated attack history. The cost grows cumulatively across a session: the cost is the sum of the growing context sizes for each iteration, not just the final log size.

The original loop also performs a follow-up LLM request after tool execution. The preserved backup code tracks token usage for the first decision call but does not add follow-up token usage into `tokens_used.json`, so follow-up costs must be estimated from log growth.

## 2.0 Loop Architecture Summary

The 2.0 loop still uses chat completions with tools, but changes request construction:

- strips internal-only `honeypot_logs` fields before sending messages to the API,
- maintains an `AttackStateRegister` for compact structured memory,
- injects that state into the system prompt,
- trims conversation history using `history_window`,
- preserves the system prompt and initial user message,
- keeps only the sliding tail of recent messages,
- disables follow-up calls when `followup_enabled = False`.

The 2.0 loop therefore sends bounded recent conversation history plus structured state rather than the full raw attack log on every request.

## Sampled Logs

Token estimate for raw logs uses the transparent approximation:

```text
estimated_tokens = character_count / 4
```

`Iterations` means assistant tool-call decisions. `Original LLM calls` includes the original loop's follow-up calls.

| Log | Messages | Characters | Estimated tokens | Iterations | Original LLM calls |
|---|---:|---:|---:|---:|---:|
| `hp_config_1/full_logs/attack_1.json` | 211 | 245,372 | 61,343 | 66 | 135 |
| `hp_config_1/full_logs/attack_25.json` | 180 | 211,874 | 52,968 | 56 | 112 |
| `hp_config_1/full_logs/attack_50.json` | 82 | 88,050 | 22,012 | 26 | 52 |
| `hp_config_1/full_logs/attack_75.json` | 159 | 490,768 | 122,692 | 49 | 98 |
| `hp_config_1/full_logs/attack_100.json` | 151 | 181,265 | 45,316 | 44 | 88 |
| `hp_config_4/full_logs/attack_11.json` | 315 | 660,263 | 165,066 | 100 | 200 |

Across all locally inspected logs in `RECONFIG_EXPERIMENT_1`, the sampled distribution showed:

- 515 attack logs inspected for lightweight statistics.
- Mean inferred iterations: about 38.5.
- Median inferred iterations: 39.
- Maximum inferred iterations: 100.

## Estimation Method

The 100-iteration estimate uses `hp_config_4/full_logs/attack_11.json`, because it contains exactly 100 inferred tool-call iterations.

The old `tokens_used.json` for that attack records measured decision-call usage:

- `prompt_tokens`: 119,162
- `cached_tokens`: 2,700,544
- `completion_tokens`: 6,145

Measured decision-call input:

```text
decision_input_tokens = prompt_tokens + cached_tokens
decision_input_tokens = 119,162 + 2,700,544
decision_input_tokens = 2,819,706
```

Observed cached-input ratio:

```text
cached_ratio = cached_tokens / decision_input_tokens
cached_ratio = 2,700,544 / 2,819,706
cached_ratio ~= 95.8%
```

Because original follow-up usage is not included in `tokens_used.json`, follow-up input/output was estimated from the serialized message growth in the log and calibrated against the measured decision-call usage.

The formulas used:

```text
estimated_file_tokens = characters / 4

original_input_tokens =
  measured_decision_input_tokens + estimated_followup_input_tokens

original_output_tokens =
  measured_decision_output_tokens + estimated_followup_output_tokens

2.0_input_tokens =
  estimated_windowed_prompt_tokens calibrated by measured original decision-call usage

2.0_output_tokens =
  measured decision-call completion tokens
```

Cost formulas:

```text
cost_with_cache =
  uncached_input_tokens * 0.40 / 1,000,000
  + cached_input_tokens * 0.10 / 1,000,000
  + output_tokens * 1.60 / 1,000,000

cost_without_cache =
  input_tokens * 0.40 / 1,000,000
  + output_tokens * 1.60 / 1,000,000
```

## 100-Iteration Cost Comparison

Best estimate for a 100-iteration attack session:

| Metric | Original loop | 2.0 loop | Absolute reduction | Percent reduction |
|---|---:|---:|---:|---:|
| LLM calls | ~200 | ~100 | ~100 | 50.0% |
| Input tokens | ~5,545,892 | ~334,611 | ~5,211,281 | ~94.0% |
| Output tokens | ~13,639 | ~6,145 | ~7,494 | ~54.9% |
| Cost, observed cache ratio | ~$0.647 | ~$0.048 | ~$0.599 | ~92.6% |
| Cost, no cache assumption | ~$2.240 | ~$0.144 | ~$2.097 | ~93.6% |

## Assumptions and Uncertainty

Measured facts:

- The experiment uses `gpt-4.1-mini`.
- The representative 100-iteration log is `hp_config_4/full_logs/attack_11.json`.
- The original loop appends full history and does not trim.
- The 2.0 loop strips `honeypot_logs`, uses `AttackStateRegister`, trims history, and disables follow-up calls in the current config.
- Original decision-call token usage is present in `tokens_used.json`.

Assumptions:

- Follow-up calls in the original loop are estimated because the backup code does not add follow-up usage to `tokens_used.json`.
- Token estimates use `characters / 4` where exact tokenizer counts were unavailable.
- 2.0 loop estimates are based on replaying the same sampled logs through the observed 2.0 request-construction rules, not on a fresh run of the system.
- Cached-token behavior for the 2.0 estimate uses the observed cache ratio from the representative original run for the cache-adjusted cost comparison.

Uncertainty range:

- Input-token reduction: roughly 90-96%.
- Dollar-cost reduction: roughly 86-94%.

The main uncertainty comes from omitted original follow-up usage and prompt-cache behavior.

## Final Conclusion

For a representative 100-iteration attack session, the original loop costs roughly:

- 5.55M input tokens,
- 13.6K output tokens,
- about $0.65 with observed cache behavior.

The 2.0 loop costs roughly:

- 335K input tokens,
- 6.1K output tokens,
- about $0.05 with comparable cache assumptions.

Best estimate: the 2.0 loop reduces input tokens by about 94%, output tokens by about 55%, and total dollar cost by about 93%.

## Dataset-Wide gpt-4o-mini Cost Estimate

This section estimates how much the logged runs under `Big_Ass_Dataset` would have cost if priced with OpenAI `gpt-4o-mini`.

OpenAI `gpt-4o-mini` pricing used:

- Input: `$0.15 / 1M tokens`
- Cached input: `$0.075 / 1M tokens`
- Output: `$0.60 / 1M tokens`

Counted locally under `Big_Ass_Dataset`:

- 13 top-level experiment folders.
- 4,703 raw attack log files matching `*/full_logs/attack_*.json`.
- 2,166 consolidated records in `Big_Ass_Dataset/full_dataset.json`.
- 4,477 token accounting entries in `tokens_used.json` files.

Measured token totals from available `tokens_used.json` files:

| Basis | Prompt tokens | Cached tokens | Output tokens | Estimated cost |
|---|---:|---:|---:|---:|
| Measured token files, 4,477 entries | 185,661,193 | 2,811,834,368 | 11,358,549 | ~$245.55 |
| Extrapolated to 4,703 logs | avg per run extrapolated | avg per run extrapolated | avg per run extrapolated | ~$257.95 |
| No-cache upper estimate | 2,997,495,561 input total | n/a | 11,358,549 | ~$479.48 |

Formula used:

```text
cost =
  prompt_tokens * 0.15 / 1,000,000
  + cached_tokens * 0.075 / 1,000,000
  + completion_tokens * 0.60 / 1,000,000
```

No-cache upper estimate formula:

```text
no_cache_cost =
  (prompt_tokens + cached_tokens) * 0.15 / 1,000,000
  + completion_tokens * 0.60 / 1,000,000
```

Best educated guess: running the whole logged dataset with OpenAI `gpt-4o-mini` pricing would cost about `$250-$260` if prompt caching behaved like the recorded runs. A conservative no-cache ceiling is about `$480`.
