# LangGraph in Project Violet — Architectural Analysis

## Current architecture in one sentence

`sangria.py:run_single_attack()` is a 200-line `for` loop: call LLM → dispatch tool → update `AttackStateRegister` → trim history → repeat. The orchestration in `main.py` is an outer loop around that. No native graph, no persistent state, all control flow is imperative Python.

---

## Where LangGraph fits and what it buys you

### 1. Replace the Sangria attack loop with a ReAct StateGraph

The loop is already structurally a ReAct graph — LangGraph just makes it explicit:

```
call_model → [has tool_calls?] → execute_tool → update_state_register → back to call_model
                               ↘ [terminate] → end
                               ↘ [pending_auth] → force_password_node → ...
```

Right now `AttackStateRegister` is manual. As a LangGraph `TypedDict` state, it travels through nodes automatically. `ToolNode` replaces `handle_tool_call`. History trimming becomes `trim_messages()`.

**Readability gain: high.** The loop shrinks from ~200 lines to ~30 lines of graph definition.
**Behavioral gain: medium.** Same logic, cleaner structure. The real gain comes from #2.

---

### 2. Conditional edges enforce state constraints as hard control flow (biggest win)

This is where LangGraph's value is non-obvious but large. Right now every behavioral rule ("if PENDING AUTH, send password") is a soft prompt hint that the model may or may not respect.

With conditional edges you make it structural:

```python
def route_after_llm(state: AttackState) -> str:
    if state["pending_ssh"]:
        return "force_password"           # model has no choice
    if state["session_dropped"]:
        return "force_reconnect"          # model has no choice
    if state["pending_reads"]:
        return "force_file_read"          # reads queued file, skips model decision
    if state["last_tool"] == "terminate":
        return END
    return "execute_tool"

graph.add_conditional_edges("call_model", route_after_llm)
```

**Behavioral gain: high.** The loops fixed with prompt hacks in test8/test9 become structurally impossible. `_pending_ssh` doesn't warn — it hijacks control. `_pending_reads` queues a mandatory file read before the next LLM call. The model stops being the gatekeeper of its own behavior.

---

### 3. Multi-agent specialization for different MITRE ATT&CK phases

Instead of one generalist LLM doing everything, the orchestrator routes to phase-specific sub-agents:

```
Orchestrator
├── ReconAgent     (T1018, T1046: discovery, nmap, /etc/hosts)
├── ExploitAgent   (T1110: credential attacks, lateral movement)
├── FileReadAgent  (T1005: file collection, credential extraction)
└── PivotAgent     (T1021.004: SSH tunneling, next hop)
```

Each gets a focused system prompt. The file-reading agent's prompt has no noise about credential cracking. The pivot agent doesn't need to know about database queries.

**Behavioral gain: medium-high** for capable models; unclear for smaller models where routing overhead may not pay off.
**Efficiency gain:** route cheap model (Haiku) to recon, better model (Nemotron/Sonnet) to exploitation decisions.

---

### 4. Replace `terminal_input` with structured tool schemas

Currently the LLM types raw bash through one monolithic `terminal_input`. This causes: wrong flags, semicolons, combined commands, missing `-p 2222`, password-prompt confusion.

LangGraph makes it natural to define structured tools:

```python
@tool
def ssh_connect(host: str, user: str, password: str, port: int = 2222) -> str:
    """Connect to a host via SSH."""
    ...

@tool
def read_file(path: str) -> str:
    """Read a file on the current host."""
    ...

@tool
def pivot_ssh(through_host: str, target_host: str, user: str, password: str) -> str:
    """SSH to target_host via through_host."""
    ...
```

`AttackStateRegister.update_from_tool_call()` becomes trivial — the tool already knows what it did. No more regex-parsing `ls` output.

**Behavioral gain: high.** Structural format eliminates the whole class of "model typed wrong thing" bugs.
**Tradeoff:** You lose the flexibility of raw bash. Edge cases (unusual commands, recovery from unexpected output) become harder to handle. A hybrid — structured tools for high-value operations, raw `terminal_input` as fallback — is probably right.

---

### 5. Experiment orchestration in `main.py` as a StateGraph

```
prepare_honeypot → run_attack_session → evaluate_session
                        ↑                      ↓
                        └─ [reconfigure?] ← should_reconfigure
                        └─ [done] → teardown
```

With LangGraph checkpointing (`SqliteSaver`), a crashed experiment resumes from the last checkpoint rather than starting over. This is genuinely useful for 4-hop honeynet runs that take 30+ minutes.

**Efficiency gain: medium.** Crash recovery is valuable. The actual execution is the same.

---

### 6. Parallel attack sessions (async)

`main_honeynet` currently runs sessions sequentially. LangGraph's async graph support can run concurrent sessions against multiple configs simultaneously, then aggregate results. This maps to `asyncio.gather()` over multiple graph invocations.

**Performance gain: high** if experiments are I/O bound (they are — most time is LLM API latency + SSH wait).

---

## Tools you could wire in

| Tool | What it does | LangGraph integration |
|---|---|---|
| `ssh_connect` | Structured SSH with credential binding | Custom `@tool`, auto-updates state |
| `read_file` | Read a remote file | Custom `@tool`, auto-feeds `_pending_reads` |
| `port_scan` | nmap wrapper | Custom `@tool`, auto-populates `hosts` |
| `crack_hash` | john/hashcat on Kali | Custom `@tool`, restricted to Kali-only node |
| `query_database` | psql/mysql with structured args | Custom `@tool`, tracks `_timed_out_ips` |
| `pivot_through` | Multi-hop SSH chain | Custom `@tool`, updates hop tracking |
| Tavily / web search | CVE lookup, exploit search | LangChain built-in (for smarter pivoting) |

---

## Main tradeoff

The current codebase uses a raw `openai_client` with a custom `llm_client.py` that handles 6+ providers (OpenAI, Together AI, aiqu.ai LiteLLM, OpenRouter) by switching base URLs. LangGraph uses LangChain model wrappers (`ChatOpenAI`, `ChatAnthropic`, etc.).

LangChain's `ChatOpenAI(base_url=..., api_key=...)` covers most of these since they're OpenAI-compatible, but aiqu.ai's Nemotron proxy and any custom retry/sanitisation logic (`_STRIP_KEYS`, `parallel_tool_calls=False`) would need to be replicated in a custom `BaseChatModel` or via callbacks. That's the integration work — not conceptual, but not zero.

---

## Verdict by dimension

| Dimension | Gain | Notes |
|---|---|---|
| **Readability** | High | Loop → named graph is a clear win |
| **Agent behavior** | High | Conditional routing > prompt hints |
| **Efficiency** | Medium | Async parallel sessions; negligible per-step overhead |
| **Performance** | Low–medium | Same LLM calls, less wasted iterations from enforced routing |
| **Multi-agent** | Medium | Worth trying on capable models; unclear benefit on smaller ones |
| **Integration cost** | Medium | Provider wrapper + custom `BaseChatModel` for non-standard providers |

---

## Recommended starting point

The highest-leverage single change would be converting the post-LLM routing to conditional edges (`_pending_ssh` → force password node). That alone would eliminate the most common loop patterns without a full LangGraph rewrite, and could be done incrementally alongside the existing loop. A full migration would then proceed node by node.
