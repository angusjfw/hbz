# Model notes

Two cloud models are wired into pi, one per role. The rest of the Ollama Cloud
catalog was checked and left out; the table below records why, so the next
refresh starts from evidence instead of names.

Prices are USD per million tokens, list/on-peak (off-peak, outside 12:00–18:00
UTC weekdays, is roughly half). Checked 2026-12-19.

## Active

| Model | Role | In / Cached / Out | Context | Agentic coding (TB / FC) |
|---|---|---|---|---|
| `deepseek-v4.1-flash:1214` | default | 0.30 / 0.006 / 1.20 | 1M, vision | 53.0% / 28.4% |
| `kimi-k3.1-pro` | hard problems | 2.00 / 0.20 / 10.00 | 1M, vision | 68.2% / 25.5% |

TB is Terminal-Bench 4.1, FC is FrontierCode-AA 2.0 — both agentic-coding
evaluations, so they matter more here than the general Intelligence Index.
Numbers are Artificial Analysis runs.

Flash is the workhorse: it beats every cheaper cloud model with published
benchmark data (35.4% or lower on TB) and costs far less per completed task
(about $1 on AA's index, against $3.68 for K3.1 Pro and $5.08 for GLM-5.4).
Kimi K3.1 Pro is the only model that clearly does better at agentic coding
(68.2% vs 53.0%), and it pays for that with ~7x the token price and roughly
34 tok/s output against 230. Use it for a hard problem, not as a default.

Pin the dated flash build. The bare `:cloud` alias still serves an older,
much weaker one: flash `:1214` scores 53.0% on TB against 32.3% for `:1017`,
at the same price. The pin is visible in the response's `model` field.

## Checked and dropped

| Model | In / Cached / Out | TB | Why not |
|---|---|---|---|
| `deepseek-v4-pro:0813` | 1.32 / 0.044 / 3.96 | 14.1% | Older line than 4.1 Flash despite the name; 4x the price for a third of the TB score. |
| `ergo` | 1.10 / 0.033 / 3.30 | 49.0% | Fast (339 tok/s) but below flash on TB and 3.7x the price. |
| `glm-5.4` | 1.40 / 0.26 / 4.40 | 46.5% | Same story: slower, pricier, lower TB. |
| `mimo-v2.6-pro` | 0.435 / 0.0036 / 0.87 | 35.4% | Cheaper than flash but 18 points behind on TB. |
| `minimax-m3.1-flash` | 0.15 / 0.015 / 0.60 | 25.8% | Budget, but too weak for agent work. |
| `mistral-large-4` | 0.70 / 0.07 / 2.10 | 24.7% | Same. |
| `mimo-v2.6-flash` | 0.14 / 0.0028 / 0.28 | 23.7% | Same. |
| `inkling-2-small` | 0.30 / 0.03 / 1.00 | 13.6% | Same. |
| `kimi-k2.7-code` | 0.95 / 0.19 / 4.00 | — | Superseded by K3.1 Pro on the same line. |
| `minimax-m3` | 0.60 / 0.12 / 2.40 | — | Never used; M3.1 Flash is cheaper and newer. |

Newer cloud models without a public evaluation yet (`hy4`, `beam`, `clef-2`,
`nemotron-3-super/ultra`) were not adopted on the strength of name and price
alone.

Local GGUF models (`ornith-agent`, `gpt-oss-agent`, see `pi/ollama/`) stay
configured as an offline fallback but are outside the Ctrl+P cycle. At 32K
context they are not useful for repo-scale work on a network that is up.

## Re-checking

```bash
KEY=$(jq -r .ollama.key ~/.pi/agent/auth.json)
curl -s -H "Authorization: Bearer $KEY" https://ollama.com/api/tags   # what exists
curl -s https://ollama.com/pricing                                     # prices
```

Benchmark numbers come from <https://artificialanalysis.ai/models>; compare the
specific dated tag, not the family. OpenRouter is still authenticated but has
been out of the model cycle since its credit ran low — the automode extension
only uses it as a fallback when Ollama is down.
