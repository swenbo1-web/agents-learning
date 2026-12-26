# agents-learning

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-swenbo1-web-agents-learning-bfce4daf/badge.svg)](https://www.tensorblock.co/mcp/servers/github-swenbo1-web-agents-learning-bfce4daf)

[中文](https://github.com/swenbo1-web/agents-learning/blob/main/README.md) | English

[![Offline plugin checks](https://github.com/swenbo1-web/agents-learning/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/swenbo1-web/agents-learning/actions/workflows/ci.yml)

> **End Coding Agent Amnesia. Solve a bug once, remember it across Codex, Antigravity & DSH—with surgical, conclusion-first retrieval instead of context bloat.**

**You are paying frontier-model token prices for an engineer that wakes up with amnesia every single session.**

Yesterday's two-hour debugging breakthrough becomes today's fresh investigation. Hard-won constraints become hard to find after compaction. Switch from Codex to Antigravity or DSH, and the project needs explaining again. A memory layer that simply replays raw transcripts can **increase token use and let stale noise compete with the current task.**

**`agents-learning` is the local-first Governed Memory Engine built for serious AI software engineering.** It turns real debugging wins, architectural constraints, tool outcomes, and file evolution into **traceable, self-correcting, on-demand engineering assets**—giving **Codex, Antigravity, and DSH (DeepSeek Harness)** one shared, compounding project brain.

| Capability (Design Comparison, Not a Competitor Ranking) | Agent Without Project Memory | Raw Transcript Replay Only | **agents-learning (Core Capability Combination)** |
|---|---|---|---|
| **Retrieval & Attention Protection** | Project background needs finding again | Conclusions must be selected from raw records | **`Conclusion + Necessary Conditions → Body → Evidence` progressive reads leave context for the current problem** |
| **Automatic Tool-Error Follow-up** | Relies on current reasoning or manual lookup | Replay alone does not react to failures | **✅ Records a failure and performs bounded experience lookup at a subsequent supported event** |
| **Compaction Recovery** | Relies on host summaries and current material | Replay alone does not recheck task/source eligibility | **✅ Rechecks the current task and knowledge sources after compaction to restore applicable context** |
| **Wrong / Stale Memory Corrections** | Relies on current material and manual feedback | Replay alone does not track source changes or revocation | **✅ Counterexamples, revocation and source checks stop later excerpts for invalid knowledge; supported events notify affected conversations** |
| **Evidence Grading & Stage Publishing** | Requires a separate knowledge process | Replay alone does not separate validation and publication rights | **✅ `reported` vs. `tool_success` grading, budgeted stage curation and publication within your selected scope** |
| **Legacy Import & 3-Host Shared Brain** | Experience needs a separate sharing mechanism | Replay alone does not provide three-host project governance | **✅ Same-machine project memory across Codex, Antigravity and DSH, native panels/WebUI and frozen-batch history import** |

> **A simple cold-start task scored 97.5/100**, matching the historical no-plugin and earlier-version samples. [See the compaction, token usage and timing results](#a-real-sample-equal-quality-selective-memory)

[Install for Codex](#install-in-codex-desktop-and-cli) · [Install for Antigravity](#install-in-antigravity-native-plugin) · [Install for DSH](#install-in-dsh-deepseek-harness) · [Start using it](#use-it-in-your-project) · [Core capabilities](#core-capabilities) · [84-second demo](#84-second-demo) · [Architecture](#complete-architecture)

Python **3.10+** · Authoritative Local SQLite · Zero extra model API keys required by default · [MIT](LICENSE)

**Latest stable release: [v1.4.40](https://github.com/swenbo1-web/agents-learning/releases/tag/v1.4.40), with three-host source, a Python wheel and SHA-256 checksums.** Codex, Antigravity and local export workflows support this release; direct DSH GitHub installation and initialization require1.4.43 or later on `main`. Existing users: see [compatibility and shared-database upgrades](#current-version-and-compatibility), and update/reload shared-database hosts together.

## A real sample: equal quality, selective memory

This benchmark used a short coding task to observe everyday integration overhead. It had two dependent stages and one explicit compaction, with an empty knowledge store and the administrator disabled. All three samples used the same task inputs, grading rubric and **GPT-6.1-Sol / High**. Version 1.4.40 used work history captured during the run.

| Condition | Quality score | Checks passed | Observed elapsed time | Host-reported cumulative tokens |
|---|---:|---:|---:|---:|
| No plugin, October 27 historical sample | 97.5/100 | 73/74 | 15m 25.8s | 1,160,435 |
| agents-learning 1.4.34, October 27 historical sample | 97.5/100 | 73/74 | 19m 01.3s | 1,190,744 |
| **agents-learning 1.4.40, October 28 new sample** | **97.5/100** | **73/74** | **11m 02.2s** | **1,169,926** |

Version 1.4.40 used **0.82%** more reported tokens than the historical no-plugin sample and **1.75%** fewer than the historical earlier-version sample. The historical samples used a different CLI version. The table records the elapsed time for each run.

Memory input and local execution costs in this run also have inspectable observations:

| Metric | 1.4.40 Live Result | Mechanism Observation |
|---|---|---|
| **Total plugin context submissions** | **1,086 characters** total across 4 submissions (including session binding & task metadata) | **Bounded automatic input volume**: these are not four knowledge cards; model attention share was not measured |
| **Actual work-history cards injected** | **1 card**; **0** exact card repeats | **No exact card repeats in this run**: this does not establish zero semantic repetition or irrelevant material |
| **On-demand record expansion** | **1** `work_memory_read` call | **Conclusion-first**: the Agent pulled full details only once during the stage handoff, skipping blind exploration |
| **Early-check survival (post-compaction)** | **46/47** after Stage 1 and **46/47** after compaction + Stage 2 (**0 checks lost**) | **Earlier passing checks remained intact**: scores alone do not establish how memory was adopted |
| **Cumulative local Hook/MCP timing** | ~**3.50 seconds** | **Local execution timing**: excludes model reading and attention effects; not end-to-end additional latency |
| **Administrator generation-model calls** | **0 calls** | **No administrator model call in this run**: default capture/retrieval make no extra generation call; injected input still uses tokens |

Large, long-running projects accumulate more constraints, debugging experience and cross-host history, creating more opportunities for reuse. Measure long-term net benefit with [real-task paired evaluation](#real-task-paired-evaluation).

<details>
<summary>Expand: rigorous methodology, accounting rules & sample scope</summary>

- Runs took place locally on October 27–28, 2026 (one sample per condition). Only 1.4.40 was executed this round, using identical stage prompts, frozen task inputs, grading rubric, model, effort level, and account checks as the historical samples. The new CLI was `0.165.0-alpha.1.2` vs. historical `0.164.0-alpha.11.1`; because A/B were historical references rather than a same-environment single-variable multi-run trial, observed elapsed time reflects this run's performance and is not a blanket guarantee of a fixed speedup percentage across every task.
- The 97.5/100 score follows a fixed rubric (all three runs shared the same single non-critical multi-file rollback exception-type assertion failure; offline diagnostics confirmed intact rollback state).
- Tokens reflect host-reported cumulative input and output, including repeated input and cached input as a subset. Standalone compaction usage could not be allocated separately and remains unknown; orchestration/review usage is excluded. The 1,086 figure counts characters, not tokens; local Hook/MCP timing excludes model reading/attention effects and may overlap tool execution. Multi-host integration is validated separately via host health checks.

</details>

## Built for projects that outlast a chat

### 1. Instant Cross-Session Continuity—Right After You Finish a Task
No waiting for manual curation or approval queues. Public requests, analysis notes, tool outcomes, and modified file links become **searchable work history immediately**. Open a new chat or move to the next phase, and your Agent can instantly query prior constraints, failed attempts, and deliveries—complete with provenance labels like `reported` so it never confuses an unverified note with a battle-tested fix.

### 2. Conclusion-First, Progressive Retrieval: Leave More Context for the Hard Problem
Stop stuffing thousands of words of raw logs into every prompt. Retrieval filters strictly around the **active business problem** and prioritizes **conclusions paired with their exact applicability boundaries**. When full details won't fit, it injects a tiny read index so the Agent can expand content and evidence on demand. Persistent sessions track exposed cards to eliminate repeats, while compaction recovery actively re-verifies task and source eligibility.

| Injection Guardrail | How It Works | Pain Point Eliminated |
|---|---|---|
| **Product and edition matching** | Checks the product, operation and edition. When the title repeats a feature from the scope, it also checks for a matching issue. Specify an edition to resolve conflicting versions, or request the history. | Helps keep missing-barcode fixes out of requests to adjust print margins |
| **Stage-aware recall** | When you name one numbered stage and a concrete objective, direct matches take priority. Earlier reported project facts matching only the shared scope can supply at most one fallback index. | A Stage 7 calibration task can reuse a Stage 5 drift measurement without replaying unrelated delivery reports. |
| **Main task and edit boundaries** | All three hosts search the full registered goal first. For “Optimize K2 queue scheduling. Do not modify K7.”, spare space can hold one extra fact title and its evidence grade if the main topic lacks coverage. The title must match both K2 and queue scheduling. | Cross-module constraints, warnings and handoff notes keep priority. Use `knowledge_read` to check the original conditions or search directly for ambiguous cases. |
| **Conclusions Bound to Prerequisites** | Delivers the conclusion *together* with its conditions, limits, and corrections; falls back to a compact read index if budget is tight | Eliminates dangerous half-truths where a fix is shown without its required precondition |
| **Strict 2,400-Character Budget** | Caps automatic context injection at 2,400 characters by default (configurable), delegating deep reads to on-demand MCP tools | Protects your context window from runaway memory bloat |
| **Exposure tracking and compaction** | Rechecks revision and source after compaction. Antigravity can resend conditions and evidence for a fresh model input while omitting repeated match terms. | Keeps a dismissed issue from resurfacing on “continue” while allowing an explicit return to it |
| **Stage-aware recovery** | With a clear task stage, compaction recovery and temporary Antigravity inputs prioritize open work. Progress-only reports at least two stages behind become fallback indexes. A mixed report yields to a confirmed preceding-stage delivery only for the same chat, worktree and subject. | Initial task previews and recovery keep detected qualifications intact or prompt a full read when space is tight. Replaced reports share at most one index per stage. Each original remains available. |
| **Evidence-Graded Risk Circuit Breakers** | Immediately halts automatic excerpts for disputed or invalidated entries; downgrades risky sources to labeled read indexes | Prevents obsolete or broken advice from being injected as marching orders |

> 💡 **Zero Extra LLM Tax**: Every relevance filter, full-text query, budget trim, and deduplication check runs **locally in the runtime, with SQLite retrieval**—without another generative-model call for these default operations.

### 3. Circuit Breakers and Corrections for Wrong or Obsolete Knowledge
Refactored a module or proved an old workaround wrong? Knowledge is tracked with conditions, source references and revision history; file-linked records can recheck observed file state. Subsequent supported events recheck source changes, counterexamples, disputes and revocation: **invalid knowledge stops receiving later automatic excerpts**, some source risks become labeled read indexes, and affected conversations receive event-driven, budgeted change notices.

### 4. Stage-Based AI Curation & Tiered Auto-Publication
Want long-term knowledge distilled without micromanaging every note? Enable the optional Administrator to review work every **1–20 completed tasks or stages** within a strict project token budget. The Administrator extracts structured candidates while **Tiered Publication** automatically publishes verified operational fixes and sourced project facts within your chosen scope—surfacing only genuine conflicts or evidence gaps for your review.

### 5. Drop Into a 3-Year-Old Legacy Repo and Absorb Its History in Batches
Joining a mature codebase mid-flight? Explicitly select project docs, core source files, architecture notes, and past chat logs to freeze and ingest as a **bounded historical batch**. Every source version, token budget, and coverage receipt is tracked—with built-in deduplication, pause/resume, and incremental delta reviews so your Agent rapidly acquires years of institutional memory ([see Historical Ingestion](#absorb-history-from-an-existing-project)).

### 6. One Shared Brain Across Codex, Antigravity & DSH
Architect in **Codex** in the morning, refine UI in **Antigravity** after lunch, and run targeted fixes in **DSH** at night. On the same machine, **all three hosts share one authoritative project memory store** while keeping session states, administrator switches, and model routing cleanly isolated per host—even preserving your project knowledge across account switches.

### 7. Native In-Host Consoles & Local WebUI—Zero Black Boxes
Forget memorizing obscure CLI flags. Open the native control panel directly from the Codex side panel, Antigravity Extensions menu, or DSH's **📖 Memory** composer button to check connection health, token ledgers, and review queues—without even sending a chat message. Launch the bilingual (`127.0.0.1`) WebUI to search records, inspect raw evidence, batch-approve candidates, and run **zero-LLM post-upgrade knowledge health checks**.

## Start here

Wire up your primary AI coding host in minutes, reload, and open a new chat in your project:

| Your Host | Installation Guide | Native Visual Entry Point |
|---|---|---|
| **Codex** | [Install and connect the project](#install-in-codex-desktop-and-cli) | Supported desktop builds: side-panel new tab → More tools… → **Agent Learning** (plus local console & skill entry points) |
| **Antigravity** | [Install the project core and App UI bridge](#install-in-antigravity-native-plugin) | With the App UI component enabled: Extensions → **Agent Learning** |
| **DSH** | [Install into the profile you actually use](#install-in-dsh-deepseek-harness) | The **📖 Memory** button at the bottom-left of the chat composer in bound projects |

**Code as you normally would.** Verify wiring anytime via **Check connection** or `$learning-debug`. Browse captured memory in the visual UI; when you are ready for automated distillation, open Administrator settings to pick your model, stage cadence, token budget, and tiered publication scope. Bringing in an existing repo? Run `$learning-history`. [Full usage guide](#use-it-in-your-project)

> ⚡ **Start Free Locally, Scale When Ready**: Default work capture and full-text retrieval run 100% locally with **zero generative-model calls**. Administrators, AI summaries, and history workers never auto-start on install, and native host panels open directly without spending a single chat turn.

## Core capabilities

| Capability | What It Delivers |
|---|---|
| **Full-Trace Work & File Memory** | Captures public requests, analysis, tool outcomes, and file associations; segments long replies with complete/partial/truncated tracking for cross-session lookup |
| **Silent Capture & Error Follow-Up** | Collects tool results via host events and automatically triggers bounded experience lookups when a tool fails—stopping blind retry loops |
| **Three-Tier Reference Architecture** | Instant work-history search, evidence-backed formal knowledge, and optional unpublished candidate indexes; historical batches carry independent authorization |
| **Hybrid Search & 3-Step Progressive Reads** | Fast local FTS + optional semantic matching; filters by problem, environment rules, and source health along a `Conclusion/Index → Body → Evidence` read path |
| **Smart Context Scheduling & Deduplication** | Default 2,400-char bounded injection, persistent exposure deduplication, source-change rechecks, and dedicated compaction handoff recovery |
| **Native 3-Host Panels & Local WebUI** | Native controls in Codex, Antigravity & DSH + shared `127.0.0.1` WebUI (offline English/中文 switcher) for provenance inspection, budgets, and batch approval |
| **Historical Ingestion & Delta Reviews** | Freezes selected docs, code, and chats into auditable batches with content deduplication, resume support, incremental file-delta reviews, and coverage receipts |
| **Stage Administrator & Tiered Publication** | Packs reviews every 1–20 delivered stages within project token budgets; auto-publishes verified fixes and sourced facts within your authorized scope |
| **Counterexample Circuit Breakers & Health Checks** | Handles disputes, revisions, replacements, and revocations; post-upgrade health checks scan for missing fields, exact duplicates, and source risks with zero LLM calls |
| **Scope Guardrails & Paired Evaluation** | Optional execution-scope protection plus built-in paired task evaluation to measure quality, latency, token usage, and memory ROI |
| **3-Host Shared Store & Lossless Upgrades** | Shared local project memory with strict session isolation and account continuity; per-host upgrades preserve settings with optional GitHub update notices |

> 📌 **Transparent Cost & Safe Defaults**: Default capture and full-text retrieval execute locally without extra generative-model calls (injected text consumes normal host input tokens within the configurable 2,400-character default budget). Administrators, AI summaries, semantic embeddings, background workers, remote services, and update checks are **disabled by default**. Your first confirmed UI enablement defaults to high-efficiency Stage Review + Tiered Publication while preserving any prior settings. Measure real-world ROI anytime via [real-task paired evaluation](#real-task-paired-evaluation).

## Visual control and the knowledge button

You can inspect and control project memory visually without memorizing CLI flags:

| Visual Entry | Host & Location | What You Can Control Directly |
|---|---|---|
| **Composer “📖 Memory / 知识库” Button** | **DSH (DeepSeek Harness)**: automatically shown at the bottom-left of the chat input bar **only** in bound/installed projects (hidden in other projects) | View the project, knowledge, observations and queue; open administrator settings for stage frequency and token budgets, or use count presets for legacy case review; open approval, read-only browsing or explicit history archival |
| **Codex direct console and card** | **Codex**: run `codex-connect`, then open **Agent Learning** from the conversation side panel's new-tab menu on MCP Apps hosts, or launch the project console from a terminal. `$learning-panel` remains a compatibility entry | The menu name is discovered globally; actionable controls require the current project's verified installation and connection. Open, debug and reconnect without sending chat messages. Settings and history archival still require confirmation |
| **Conversation side panel** | **Antigravity App 2.22+ with UI Extension support**: register and enable the global UI bridge below, then open **⋮ → Extensions → Agent Learning** | Sidecar buttons check the connection and provide the same controls; only explicitly registered project installations can connect. Unregistered or ambiguous workspaces and expired sessions have no actionable content |
| **Local Visual WebUI Control Center** | **Shared across Codex, Antigravity and DSH** (loopback `127.0.0.1` only, offline English / 简体中文 switcher) | View the project name/path, knowledge, candidates, events and administrator; set stage frequency, daily project tokens, estimated batch input and output reservations; inspect coverage, batch approve/reject/defer, or keep legacy count presets |

**Actionable controls and knowledge require a matching project installation; existing knowledge records are not installation evidence.** The Codex menu name may be globally visible. `codex-connect` wires the host's read-only entrypoint descriptor separately from the current project's tool connection; unconnected projects show setup guidance without other projects' knowledge or controls. Antigravity keeps the core in each project and registers only explicit installation locations in its global UI bridge. Account changes, uninstall and installation replacement invalidate old panels. Ordinary five-minute expiry offers a direct Reconnect button without replaying previous mutations.

Codex side-panel and project Actions launches run the UI locally, without a model turn, automatic chat messages or model-context updates; direct UI results stay in UI metadata. Skill launches still use a model tool call. Project controls grant no task execution permissions and show the Hook binding as unknown unless verified. Enabling the administrator uses platform allowance. **Codex, Antigravity and DSH share a project's token ledger; stage frequency, models and enable switches remain project/host scoped.** Enabling Codex does not enable another host. Use the stage/token fields in detailed settings for stage review; count presets apply to legacy case review. Refresh shows saved settings, and changes require confirmation. Existing `ALP_HOME` safeguards still limit new calls. **History buttons only archive default project sources: they make no model calls and neither generate nor publish knowledge.** Detailed approval uses the shared local WebUI.

The panels passed isolated regressions, fixed-runtime checks and Edge checks with simulated host bridges. Real Codex App Server checks also cover host-catalog discovery, routing to two projects and cross-project rejection without model turns. Verify menus and rendering against the current host version and installation wiring; configuration checks do not replace visual confirmation. Reload connections after upgrading and reopen old pages.

### 1. Composer “📖 Memory” Button & Quick Control Popover (DSH)

![DSH Composer Memory Button and Quick Control Popover](assets/ui-knowledge-button-en.png)

### Review subjects, tiered publication and disputed knowledge (1.1.13)

Open **Review & settings → Administrator settings** from any host control panel:

1. **Review subjects and publication** shows current, recent, upcoming and locally deferred cases, with sources, purpose, evidence, candidate summaries, applicability, limitations and publication blockers. Checking a candidate's publication conditions is read only and makes no model call.
2. **Choose the publication scope.** The first confirmed visual enable recommends tiered publication: eligible verified operation solutions and sourced project facts can publish, with facts explicitly labeled as unverified references. Settings are project/host scoped. Existing off choices and legacy policies remain unchanged; pending candidates are not retroactively published.
3. **Archive first, review separately.** Each history card separates archived cases, primary reviews, candidates and publications. Confirm a finite review of that frozen batch: defaults are 5 calls and 180 seconds, adjustable up to 20 calls and 600 seconds. This does not scan new sources or automatically resume. Under the tiered policy, explicitly permit sourced-reference publication for this one batch together with its call/time budget; without that permission, candidates still await approval. Closing the page does not cancel an approved bounded worker; progress and request receipts remain available.
4. **Defer bare failures locally.** Daily cases containing only failed tools and no recovery or public explanation wait for more evidence without a model call. Relevant new evidence makes them eligible for reconsideration. Explicit per-case review remains available.

Tiered publication holds reported assignments and decisions with explicit signs of pending approval for human review, including authorized history batches. Previously published entries remain readable. Automatic previews flag the decision without repeating the claim, and `quality-report` lists `pending_decision` for review. This wording check cannot establish whether a project owner has approved the decision.

These cards show public records and observable evidence, not internal model reasoning. Reported statements, tool success, candidates and formal publication remain distinct; tool success is not business correctness or user acceptance.


#### Tiered publication and wrong-knowledge handling

| Content | Automatic handling | Evidence boundary |
|---|---|---|
| Verified operation solutions | Publish with current healthy success evidence, complete input and no unresolved regression; existing lineage checks still govern updates | `tool_success` is not domain correctness or user acceptance |
| Sourced project facts | Publish as references after administrator extraction | `reported`, labeled **Sourced reference · not verified**, with scope, limitations and provenance |
| Explicit historical reviews | Permit reference publication for the **one frozen batch** confirmed by the user | Source identity and content hash remain traceable; no automatic scanning, continuation or claims about the current implementation |
| Disputes, stale sources, revoked entries or incomplete provenance | Keep candidates and blockers for comparison | Never silently restore knowledge, overwrite disputes or dismiss counterexamples; existing candidates retain batch approval |

When knowledge is wrong, submit its exact ID/revision and counterexample: **flag the dispute → suspend automatic injection → administrator compares evidence and proposes revision/revocation → an explicit governance entry executes it → notify conversations exposed to the old version**. Originals and revisions remain auditable; restoration is explicit. A suspicion alone does not delete knowledge. Unresolved counterexamples block related automatic publication; exact deduplication cannot bypass revocation, and different content under the same title needs review.

Publication uses the existing review call and local transaction, with durable replay receipts rather than another model call. Turning publication off or changing scope during a review retains the candidate and checks both the frozen grant and current settings. Title/provenance/revision checks cannot detect every natural-language contradiction; evidence comparison and reference caveats remain necessary. Schema/protocol stay at 19, with a nullable policy field and derived title index.

1.1.1 restores explicit continuation after an interrupted history worker expires, using frozen sources. Requests from previous account or governance epochs no longer block current actions; calls with unknown outcomes still require inspection. Multiple candidates show separate summaries, conditions, limits, evidence references and current approval/publication states. Completed results remain readable after a normal budget pause; user pauses, cancellation and account boundaries retain their access checks. Database schema and protocol remain 19.

1.1.2 separates daily work into awaiting review, reviewing, reviewed but awaiting evidence, locally deferred, awaiting approval, failed or unknown, skipped and completed stages. Historical pending counts represent text units and remain separate. All three host panels show awaiting-review cases rather than every stored `pending` row. The detailed browser filters stages, groups related reports and pages through their members. Grouping retains project, host, task scope, error text and provenance, normalizing only named transport fields. It does not establish a shared root cause or reuse approval or verification. Grouping scans at most the first 2,000 filtered cases with an explicit limit notice; the individual view still pages through all daily records.

Automatic selection prioritizes knowledge feedback, recovery observations and successful tool evidence, then public explanations, while preserving executor backoff. An awaiting-evidence case is not automatically reviewed again merely because the model changed when its evidence, actual comparison dependencies and explicit review context are unchanged. Explicit case review remains available; new evidence, source health or relevant knowledge changes trigger reconsideration. Historical batches retain separate consent. Changes to review instructions, packet format, input limits or provider still invalidate review reuse; legacy receipts keep exact matching without guessing their former policy. Schema and protocol remain 19; existing cases and user budgets are preserved.

1.1.3 opens candidate and knowledge details in the current viewport, with independently scrolling content, paged evidence and persistent close/review controls. Closing restores the list position while keeping filters, pagination and other selections. Single-item decisions show their receipt in the same reader; batch results use a separate receipt dialog. “View last decision result” reopens the latest receipt without jumping to the page bottom. Escape closes an idle reader; loading or submission prevents accidental dismissal. Unknown results retain the same request and receipt-recovery rules. The shared interface serves all three hosts without extra model calls or changes to approval authority.

### History continuation and incremental sources (1.1.4)

- Repeated history actions first return the project's unfinished main review without rescanning, restarting it or calling a model. Continue that batch explicitly with a bounded review budget; account, pause and unknown-call checks still apply.
- Main review, missing evidence and candidate approval have separate counts. Waiting evidence or approval does not block future delta work. Explicitly defer an unfinished main review in the history card, with a reason, to retain it while selecting another batch.
- After the main review ends or is deferred, only new or changed file versions become primary review units. Unchanged sources selected in the same scan may provide bounded related context. Delta reuse is file based; semantic merging and paragraph-level decision inheritance are not implemented.
- `history-prepare --mode remaining --confirm` reuses the original roots and limits, prioritizing files omitted by total-byte, file-count or chunk budgets. Unsupported formats, single-file ceilings and entry-enumeration limits still need an explicit scope or limit change.
- Administrator settings and paged history progress load independently. An unavailable history query does not hide settings or display invented zero counts. Existing read budgets remain enforced.

Advanced CLI: `history-prepare --mode incremental --confirm`, `history-defer <job_id> --reason "Review old sources later" --confirm`, or explicitly requested `--mode full`. Use the installed `--home`, explicit `--workspace` and matching `--host`. Schema and internal protocol stay at 19; historical publication still requires approval. Update installations to 1.1.4 and reopen existing pages.


### 2. Local Visual Knowledge Browser, Candidate Review & Frequency Presets (All Hosts)

![Local Visual Knowledge Browser, Candidate Review and Administrator Frequency Presets](assets/ui-knowledge-browser-en.png)

This screenshot illustrates compatible count presets. The 1.2.0 stage/token controls are described below and shown in the current administrator page.

### Open the visual knowledge base

Invoke `$learning-browser` (or click **Open Visual Knowledge Browser (Read-Only)** in the DSH **📖 Memory** button popover) for the local read-only knowledge base. Search published knowledge and inspect sources, conditions, limitations and revisions using the installed project's data directory. [Terminal entry and reference](#knowledge-browser)

### Visual knowledge review (main)

Invoke `$learning-review` (or click **Open Review & Advanced Fine-Tuning** in the DSH **📖 Memory** button popover) for approval or administrator settings. **Opening the page approves nothing and starts no model.** Publication and Save and enable require separate confirmation. New users configure stage frequency and token budgets; existing case-review users can retain Light, Balanced, Active and Minimal count presets. Both languages retain original knowledge and evidence text. [Administrator settings](#optional-administrator-executor)

### Completed-stage review and token budgets (1.2.2)

Open **Administrator settings → Stage review and token budget** from any host:

1. Select stage review and review **every 1–20 completed tasks/stages**. An explicit Agent task transition from `active` to `delivered` arms the stage; a supported stop event seals its visible records. Replies, reconnects, duplicate stops and child-agent stops do not independently count. Delivery is an Agent statement, separate from user acceptance.
2. Set **daily project tokens, estimated input per batch and output reservations**. The first confirmed visual enable for an unconfigured project defaults to stage mode: every 1 stage, 1,000,000 tokens/day, 40,000 estimated input and 4,000 reserved output per batch. Administrators still require explicit enablement. Existing configurations retain `legacy` case review until changed in settings.
3. Compatible model/executor groups combine stages within the same project/host. Each case retains its sources, decisions, candidates and publication checks. Different model groups can wait separately even when the total stage count reaches the threshold. Large stages may need multiple batches and retain uncovered progress. Ready increments continue within the authorized token and runner budgets; missing evidence or limits pause further work. A stage scans at most 2,000 public sources; excess records remain searchable and require smaller stages or explicitly selected history ingestion. **A stage trigger guarantees neither exactly one model call nor full coverage.** Explicit immediate organization can process material below the frequency threshold or continue partial coverage.
4. Business evidence, actual comparison dependencies and valid receipts support deduplication before model calls. Duplicate records are not independent validation; one case cannot borrow another case's success. Failures and unknown outcomes retain records and usage until an explicit bounded retry is allowed after reconciliation.

Version 1.2.2 separates logical stage source windows from execution-permission fences, preserving multiple requests and public replies within a stage. Explicit enablement, task revisions, resumption and account boundaries remain separate. A current initiating request made before task registration becomes a reported context reference to its original event, without rewriting source ownership or borrowing tool evidence. Existing paid review receipts and usage are retained, never automatically replayed.

Recent batches show submitted cases, visible evidence, execution attempts, candidates and automatic publications separately, together with batch elapsed time, recorded call-processing time and host-reported tokens. Call time includes startup and local checks and is not a per-knowledge duration. One batch can review several cases and each case can yield several candidates; large stages remain divided by input and runtime budgets. Statistics read existing receipts without extra model calls.

Version 1.2.1 advances through unready material in bounded pages so missing evidence on an earlier page cannot block reviewable later records. New supporting evidence wakes partially covered stages; a full scan with no newly reviewable material pauses instead of producing endless empty batches. Members already covered by the main review but still awaiting evidence remain eligible to wake when their actual evidence changes; unchanged evidence does not incur repeat spending.

| Usage field | Meaning |
|---|---|
| Estimated input | A conservative local estimate of visible material and host overhead, used for batch planning and admission; not actual billing |
| Unsettled reservations | Input/output allowance reserved atomically before submission; retained for active, partial or unknown usage |
| Reported actual usage | Provider-reported input/output tokens, accumulated idempotently; cached input is not counted twice and missing usage is not zero |

Codex, Antigravity, DSH and historical review share the project's daily token ledger in the same data directory. Enablement, stage frequency and model choices remain project/host scoped. Existing global call, token and concurrency safeguards still apply. Estimates and output reservations are not hard provider billing caps; actual use can exceed them and remains visible. Historical archival and review require independent per-batch consent and do not enter stage counts or automatically continue.

Legacy case review retains Minimal 5/day, Light 15/day, Balanced 100/day and Active 300/day. Their batch timeouts are **150/180/300/600 seconds**, with runner limits of 180/300/600/1200 seconds. Stage mode uses its stage/token settings rather than these count presets.

The 1.2.0 candidate source completed 2,004 offline checks with no failures or errors and seven skips. Subsequent final patches passed 211 targeted checks on Python 3.10 and 96 on Python 3.14. Isolated exports, MCP tools/UI resources, simulated Hooks and shared web resources passed for all three hosts. No real model calls or production knowledge writes were used; real review latency, token use and knowledge benefit still require task comparisons.

## How it works

1. **Retrieve.** Register the task goal. At supported events, the plugin supplies relevant knowledge cards and small working-history indices; read details by revision and section as needed.
2. **Work and observe.** The Agent completes the task while Hooks build observations for file changes, failures, verification and public work notes. Ordinary reads help file associations without a model call per read. Errors queue follow-up retrieval.
3. **Organize when enabled.** An administrator receives a bounded evidence packet and proposes knowledge candidates or governance changes.
4. **Publish and reuse.** A trusted operator or explicitly enabled publication policy admits eligible knowledge. Later tasks retrieve its conditions, evidence and current revision.

Knowledge is reference material; it does not grant execution permission. Tool completion, observed success and user acceptance remain separate.

| Path | User action | Automatic work |
|---|---|---|
| Record and reuse working history | Install and connect, then work in a supported host | Visible records become searchable without waiting for an administrator or publication approval |
| Organize reusable knowledge | Confirm administrator enablement and publication scope once | Finite project-budgeted batches; eligible tiered publication, with disputes or missing evidence retained for follow-up |
| Absorb an existing project | Explicitly archive, then confirm this review's budget and reference-publication permission | Review only the frozen batch, without rescanning or automatic continuation; retain per-item receipts |

Knowledge admitted to local SQLite is immediately retrievable. Optional daily releases and remote synchronization archive or distribute it; they are not required for same-device reuse. Administrator runs are bounded, not an always-on service. Waiting for quota, evidence or confirmation is distinct from a failure.

**1.1.14 simplification:** unchanged missing-evidence cases do not trigger another model call merely because publication is enabled, disabled or broadened. Signed older receipts remain usable without resetting real locks. Evidence, comparison context, instructions, input budgets and provider changes still trigger reconsideration. Summary sources with incomplete task binding use conversation scope instead of inheriting the current task title; request ownership and original source identity remain distinct.

## 84-second demo

The Chinese version uses Xiaoxiao neural narration with revised spoken copy and matching captions.

[![Isolated demo: export, capture tool results, publish knowledge and retrieve in a fresh session](assets/demo-preview-en.gif)](https://github.com/swenbo1-web/agents-learning/releases/download/v0.13.0/agents-learning-demo-en.mp4)

[English video (MP4)](https://github.com/swenbo1-web/agents-learning/releases/download/v0.13.0/agents-learning-demo-en.mp4) · [中文视频](https://github.com/swenbo1-web/agents-learning/releases/download/v0.13.0/agents-learning-demo-zh.mp4) · [English captions (SRT)](https://github.com/swenbo1-web/agents-learning/releases/download/v0.13.0/agents-learning-demo-en.srt)

The demo replays selected fields from an actual local export, SQLite tool failure and recovery, fresh-session retrieval, and read-only browser captures. Hook events run through an isolated dispatcher; administrator review uses a deterministic candidate fixture followed by explicit trusted publication. Codex setup is shown as installation-guide steps. Knowledge retains its conditions, sources and revision.

## Before installing

You need **Git**, **Python 3.10+**, and your chosen host with native plugin support. This default source installation requires no `pip install` or model API key. Obtain the `main` source once:

**Use an independently installed Python, not a host cache or temporary runtime.** Installation checks Python 3.10+, sqlite3/FTS5 and SSL, and rejects known disposable paths by default. Select an absolute interpreter path with `install --python PATH`. `--allow-volatile-python` explicitly accepts removal risk. See [interpreter diagnostics and repair](#interpreter-diagnostics-and-repair-115) for broken installations.

```powershell
git clone --branch main --depth 1 https://github.com/swenbo1-web/agents-learning.git
cd agents-learning
```

Already cloned it? Use that directory, check its version and skip `git clone`. Run the commands below from the repository, installing each host into its own export directory. These are **Windows PowerShell** examples; [macOS / Linux commands](#macos--linux) are below. To pin the stable distribution, replace `main` with `v1.4.40`; all three host instructions are supported.

**All three hosts share one codebase and project knowledge database.** Keep the same `ALP_HOME`, configuration and project path, but install separate `--host codex|antigravity|dsh` entry points into separate directories. Three host integrations do not require three knowledge databases.

The [v1.4.40 stable release](https://github.com/swenbo1-web/agents-learning/releases/tag/v1.4.40) includes three-host source, a wheel and checksums. **Export the plugin before installing it:** export binds interpreter and runtime paths to this machine. For an existing shared database, [update all its runtimes together](#shared-knowledge-upgrades-and-administrators).

## Install in Codex (desktop and CLI)

On Windows, Hooks recognize Git worktrees under a `CODEX_HOME/worktrees` junction after checking both Git links and project installation. When tasks change, ordinary edits that cannot be checked solely because they belong to another checkout can wait until the file is relevant again. Local file availability and source risks remain separate checks.

If the next prompt arrives without the previous delivery's Stop, diagnostics flag the missing receipt without borrowing another reply. The first explicit `model_unavailable` response pauses that executor for 15 minutes within the project and host. The second pauses it for one hour. A third consecutive rejection stops new dispatches on that route and shows `model_change_required`. This also covers older failure counters of three or more ending in model rejection. Select an available review model in administrator settings or refresh the session binding after switching accounts. When routing by source model, other available models can still review their own cases. The plugin does not switch models automatically or authorize retries of failed calls.

“Continue optimizing” keeps the last useful topic. “Optimize independently in this chat” supplies no subject, so retrieval waits for a specific goal. After a new task is registered, Codex and DSH can look up that goal once before the next eligible tool. Antigravity requires a matching user step for that handoff. Explicit files, faults, history requests and manual searches retain their own checks.

Use a [Codex CLI](https://learn.chatgpt.com/docs/cli) with `codex plugin` commands, under the same operating-system user and `CODEX_HOME` as your desktop app.

These steps use the **default knowledge directory**. If you use `ALP_HOME` or `ALP_CONFIG`, first complete the [custom-directory wiring](#custom-knowledge-directory-in-codex). Setting variables only in the installation terminal does not ensure that Hooks and MCP tools use the same database.

```powershell
$learningProject = "D:\Projects\my-project"
$learningPlugin = Join-Path $env:USERPROFILE "agent-learning-plugins/codex"
python -B scripts/learning.py --workspace "$learningProject" install "$learningPlugin" --host codex --hook-mode observe
codex plugin marketplace add "$learningPlugin"
codex plugin add agent-learning@agent-learning-local
python -B scripts/learning.py --workspace "$learningProject" codex-connect --installation "$learningPlugin"
```

**Restart Codex → enable Agent Learning and review/trust its Hooks → start a new project conversation.** [Official CLI plugin commands](https://learn.chatgpt.com/docs/cli/reference#codex-plugin)

Replace `$learningProject` with your existing project's absolute path. `codex-connect` updates the relevant MCP fields in the project's `.codex/config.toml` and `CODEX_HOME/config.toml`, preserves unrelated configuration, and backs up originals under `CODEX_HOME/agent-learning-backups/`. It does not change Hook trust or enable an administrator. For existing exports, follow the [guarded upgrade steps](#update-an-existing-installation) before running `codex-connect` again. Use a separate export and connection for each project.

### Codex: click to open without a skill message

**Native side panel:** after updating, connecting and reloading MCP, open the conversation side panel's new-tab menu → **More tools… → Agent Learning** on supported desktop hosts (some versions show the entry directly). The global connection advertises an entrypoint; actual calls use the current thread's verified project connection. It never guesses the latest conversation. When the five-minute connection expires, click Reconnect in the panel.

**Connect once per project.** Upgrade the installation, run `codex-connect` as shown above and reload the connections. When the host starts MCP in the thread's working directory, Git worktrees with verified registration in both directions share the primary project's installation, knowledge and side panel. New worktrees need no separate setup. By default the command neither enumerates other worktrees nor creates a branch `.codex/config.toml`. File checks use the current checkout. Tasks and sessions stay scoped to the conversation. Independent nested repositories need their own installation.

**Optional cleanup of older worktree connections.** Run the first command from this repository. Check `redundant_configs` and `preserved_configs` and run the second command only after confirming the former are generated connections.

```powershell
python -B scripts/learning.py --workspace "$learningProject" codex-connect --installation "$learningPlugin" --consolidate-worktrees --check
python -B scripts/learning.py --workspace "$learningProject" codex-connect --installation "$learningPlugin" --consolidate-worktrees
```

Consolidation backs up matching files under `CODEX_HOME/agent-learning-backups/` before removing them. It requires a verified installation and an exact match for the entire generated file. It preserves custom, disabled and differently scoped worktree configurations. Invalid registrations are skipped with status `partial`. Reload affected connections afterward. Automatic approval preferences stay in the primary checkout. Tool restrictions, a mismatched runtime or data path, or a worktree's own Agent Learning connector prevent inheritance. Use `--all-worktrees` only for older hosts that require individual connections.

A previously separate session switches at its next user prompt once its task is closed and operations have stopped. Earlier records stay intact.

**Read-only connection check:** if the entry is absent, check configuration first. Correct wiring does not establish that the desktop has rendered it.

```powershell
python -B scripts/learning.py --workspace "$learningProject" codex-connect --installation "$learningPlugin" --check
```

**Direct terminal launch:** when the desktop has no menu, run the fixed runtime in the project terminal without a chat message or model call:

```powershell
$learningReceipt = Get-Content (Join-Path $learningPlugin "runtime-release.json") -Raw | ConvertFrom-Json
& $learningReceipt.python -B (Join-Path $learningReceipt.runtime_directory "scripts/learning.py") --workspace "$learningProject" codex-panel --installation "$learningPlugin"
```

**Optional Actions:** register only if your host provides local Environment / Actions support:

```powershell
python -B scripts/learning.py --workspace "$learningProject" codex-action --installation "$learningPlugin"
```

Registration creates only `.codex/environments/agent-learning.toml` and its managed manifest, preserving existing environments, Setup and Actions. It does not select an environment automatically or add a top-bar button to hosts that lack this feature. Where supported, select this environment or add the returned `manual_command` to an existing environment. [Official Actions guide](https://learn.chatgpt.com/docs/environments/local-environment)

For custom data locations, register under the same `ALP_HOME` and `ALP_CONFIG`, or explicitly supply `--home` and `codex-action --config`, matching Hooks and MCP; registration pins those paths. **Repeat registration after a core update.** Add `--remove` to unregister without deleting knowledge or existing environment configuration.

The Actions console listens only on `127.0.0.1`; a private access code goes directly to the browser and is not printed into chat. Closing its integrated terminal stops the page server. Opening, refreshing and inspecting settings make no generative-model call; enabling the administrator still requires user confirmation. Native side-panel visibility depends on desktop support. CLI users can run the returned command or use the existing skills.

## Install in Antigravity (native plugin)

Replace `D:\Projects\my-project` with your **existing project's absolute path**:

```powershell
$learningProject = "D:\Projects\my-project"
$learningPlugin = Join-Path $learningProject ".agents/plugins/agent-learning"
python -B scripts/learning.py --workspace "$learningProject" install "$learningPlugin" --host antigravity --hook-mode observe
```

**Reload the project in an Antigravity surface supporting native plugins → enable the core components → start a new conversation.** This installs Hooks, MCP and skills; **it does not automatically add an App button**. App users must complete the next section. IDE core installation does not require the independent `agy` CLI. [Official plugin guide](https://antigravity.google/docs/plugins/)

**For automatic administration, also install the [official `agy` CLI](https://antigravity.google/docs/getting-started?tab=cli).** On Windows, the default command also checks `%LOCALAPPDATA%\agy\bin\agy.exe` without waiting for a new terminal's PATH. The official CLI manages login; the plugin does not copy credentials. Check launcher/protocol status in administrator settings before enabling review. A successful help check does not verify model authentication.

### Antigravity App: add the visual panel

The following settings entry describes **Antigravity App 2.23**; other versions need Sidecar/UI Extension support. The App discovers Sidecars from **global directories**. Run `install-ui` separately **and explicitly enable the component**; the core installation alone does not add a button. For an existing core, add `--upgrade` to the installation command above first; old cores without bridge support cannot be registered. Then run:

```powershell
$learningUI = Join-Path $env:USERPROFILE ".gemini/config/plugins/agent-learning-ui"
python -B scripts/learning.py install-ui "$learningUI" --installation "$learningPlugin"
```

**Enable `agent-learning-ui/control` in App customizations, reload, then open ⋮ → Extensions → Agent Learning.** Sidecars start disabled; this command changes no host settings and enables no administrator. If configuring manually, set `sidecars.agent-learning-ui/control.enabled` to `true`, preserving existing settings. [Official discovery and activation guide](https://antigravity.google/docs/sidecars/)

The host must be able to run `node` and mount its `sidecar_sdk` for the Sidecar. The App may provide its own Node shim; a separate Node.js installation is not universally required. If the component cannot start, check the host's executable entry and SDK mounting instead of copying another runtime into the project.

The UI bridge starts no model, scans no projects and opens no knowledge database on startup. It connects to a fixed project runtime only when the current workspace exactly matches a registered installation. Workspace, project identity and access checks enforce isolation; the installation directory alone does not. **Check connection** inspects installation, directories, versions and administrator budgets. A working UI pipe does not verify the current conversation's Hook/MCP connections; use `learning-debug` for those checks.

For an existing bridge, use `install-ui "$learningUI" --installation "$learningPlugin" --upgrade` to add a project or refresh its fingerprint after a core update; multiple `--installation` arguments are supported. Add `--remove` to unregister without uninstalling the project core or deleting knowledge. Staging and old backups stay outside plugin discovery, under `config/agent-learning-ui-installations/`, avoiding duplicate loading. Unsupported IDE/CLI surfaces use the browser skills.

If Windows locks the UI directory, the installer verifies a backup, replaces changed files and updates the manifest last. If a file is also locked, close the sidecar before retrying. If you see `UI rollback incomplete`, keep both the backup at the reported path and the current directory until you have compared them.

<details>
<summary>Using Antigravity CLI instead?</summary>

After exporting, run:

```powershell
agy plugin install "$learningPlugin"
```

Restart the CLI and use the same bound project. The CLI copies the plugin into its own directory; after upgrades, repeat `agy plugin install` and restart. Do not install the repository root directly: its entries are templates, and export renders this machine's paths.

</details>

## Install in DSH (DeepSeek Harness)

Requires Bundle-capable DSH, **pnpm**, Git and an independent **Python 3.10+**. Install from `main` (1.4.43 onward); this example uses the Web profile:

```powershell
dsh plugin --profile web add github:swenbo1-web/agents-learning
```

Reopen the same profile and run this native command once, using your project's absolute path (quote the whole path if needed):

```text
/learning-init D:\Projects\my-project
```

**Reload the plugin or restart that profile when initialization succeeds, then open the target project.** Initialization creates this machine's runtime copy and receipt using local Python; the GitHub source contains no developer-machine paths or receipts. Initialize each profile separately. Repeating the command upgrades its export and can bind another project; the local project knowledge directory remains shared. Before initialization, the package only provides setup commands and does not attach tool guards or collect events.

If Python is not on PATH, specify its executable in a terminal. The default DSH_HOME is `~/.dsh`; adjust the profile directory if you use a custom home:

```powershell
pnpm --dir "$env:USERPROFILE/.dsh/profiles/web" exec agent-learning-dsh-init --profile-directory "$env:USERPROFILE/.dsh/profiles/web" --workspace "D:\Projects\my-project" --python "C:\Python312\python.exe"
```

Initialization enables no administrator, history import or automatic publication. After a GitHub package update, `/learning-init --defer-if-active "D:\Projects\my-project"` checks activity in the already bound projects. The terminal initializer also accepts `--defer-if-active`. If the update is deferred, wait for the active turn to end and try again. Reload only after a change. For first installation use the original command above. Existing local exports can keep the workflow below. **Do not mount two Agent Learning instances.**

<details>
<summary>Local source / wheel export installation (also supported by v1.4.40)</summary>

Run from the complete source checkout, or replace the source entry with `python -m agent_learning.cli`:

```powershell
$learningProfile = "web"
$learningProject = "D:\Projects\my-project"
$learningPlugin = Join-Path $env:USERPROFILE "agent-learning-plugins/dsh"
python -B scripts/learning.py --workspace "$learningProject" install "$learningPlugin" --host dsh --hook-mode observe
dsh plugin --profile "$learningProfile" add "$learningPlugin"
```

To upgrade, update the export with matching-host `install --upgrade`, then update the plugin in that profile.

</details>

Once initialized, the target project has the composer **📖 Memory / 知识库** button, event bridge, skills and native tools. Attaching only MCP/Hooks does not load the full native integration. [DSH CLI](https://github.com/deepseek-ai/deepseek-harness/tree/main/apps/cli)

<details>
<summary>Optional DSH compatibility and delegation settings (off by default)</summary>

The standard Bundle includes all four optional host modules and loads them through its main entry. If needed, set the following **config value** on the `agent-learning` entry in your active DSH profile, then reload that plugin. This is not a new plugin entry or Python `config.json`; do not edit the exported files or pinned runtime:

```yaml
extensions:
  googleThinking: true       # Adapt legacy budget fields for the selected Google / Vertex Gemini 4 request
  messagesCompat: false      # Remove empty text blocks beside DeepSeek Messages tool calls
  netTune: false             # Per-request transport ceilings; no global dispatcher changes
  thinkingLanguage: 'off'    # Optional zh-CN guidance for identified DeepSeek routes only
  delegation:
    enabled: false
    provider: ''             # Empty means inherit; otherwise model is also required
    model: ''
    maxAgents: 2
```

All switches default to off and do not enable the administrator or call models. Prompt guidance and request patches apply only to projects explicitly bound in the installation receipt. Unknown projects or request origins pass through unchanged; unbound dynamic installations cannot use these patches. Delegation remains subject to user authorization and host tool permissions, with no fixed vendor. Wire edits require a recognized JSON POST. Transport tuning preserves proxy, TLS, explicit dispatchers and cancellation; it does not extend model-call budgets or disable SDK idle watchdogs. Unload or hot reload stops the old patches.

If older configurations mounted these modules separately, switch to the main entry's `extensions` to avoid duplicate mounting. Upgrades can adopt byte-identical or recognized previous host scripts, report them in `adopted_extra_files`, and retain a complete backup. Unknown custom scripts stop the upgrade and remain intact; compare and explicitly resolve those conflicts without deleting knowledge data.

</details>

## Check the installation

In a new target-project conversation, click the DSH **📖 Memory / 知识库** button, select **Agent Learning 调试** from the Codex input skill menu, or send:

> Use `$learning-debug` to check this project's plugin integration.

Check the expected project, host, data directory and current handle binding. If no handle is available, follow the Hook diagnostic; never guess another session.

<details>
<summary>If the skill is not visible, check manually</summary>

Send: “Use learning_status to check my project, host and knowledge data directory. Pass this turn's Hook context_handle to session_context and confirm context_bound=true. Report a missing handle or failed binding without guessing another session.”

</details>

Success means the expected project/host and `context_bound=true` for the current Hook handle. Tools appearing in the list alone do not confirm Hook integration; an empty knowledge base is normal.

The default knowledge directory is `%LOCALAPPDATA%\AgentLearning` on Windows and `~/.local/share/agent-learning` on macOS / Linux. Hosts share project knowledge on the same machine when they use the same OS user, data directory and project mapping. Antigravity binds the exported project; Codex follows project events, and DSH supports fixed or dynamic project selection. Hooks and MCP must use the same custom directory. See [shared knowledge](#shared-knowledge-upgrades-and-administrators).

## Use it in your project

In a new project conversation, use the visual button, select a skill, or send one of these requests:

| I want to… | Use |
|---|---|
| Open project quick controls | In Codex, open the conversation plugin side panel or **Actions → Agent Learning** directly; `$learning-panel` is the compatibility entry. In Antigravity App, open **Extensions → Agent Learning**; in DSH, click **📖 Memory**. Actionable controls require a matching project installation |
| Check integration, task and administrator status | Click **📖 Memory / 知识库** in DSH; select **Agent Learning 调试** in the Codex input skill menu, or say “Use `$learning-debug` to check this project” |
| Reuse project experience during a task | Describe the task; supported events retrieve and record observations, and the Agent can search further |
| Browse detailed knowledge | Click **Open Visual Knowledge Browser (Read-Only)** in the DSH **📖 Memory** button popover, or say “Use `$learning-browser` to open this project's knowledge base” |
| Review candidates | Click **Open Review & Advanced Fine-Tuning** in the DSH **📖 Memory** button popover, or say “Use `$learning-review` to open candidate approval”; inspect evidence, then approve, reject or defer in the page |
| Set up the administrator and review frequency | Open **Administrator settings** for models, every-N-completed-stage review and project token budgets; existing case review can keep Light/Balanced/Active/Minimal count presets |
| Absorb an existing project's history | Click **Absorb Project History Now** in the DSH **📖 Memory** popover, or say “Use `$learning-history` for my selected project sources; explain scope and review limits first” |

Installation makes no administrator call and starts no historical scan. Observations, candidates and publication are separate; an initially empty knowledge base is normal. [Administrator usage](#optional-administrator-executor) · [Historical ingestion](#absorb-history-from-an-existing-project)

**Conversation continuity:** Public requirements and final replies become searchable working history without publication approval. Long replies retain bounded segments. New conversations can receive a recent same-project, same-checkout handoff index without restoring old execution permissions. In Administrator settings, explicitly select **Organize conversation summaries** to review bounded windows using the shared model budget; an explicit task is no longer required. Summaries remain `model_reported` and do not publish formal knowledge. Partial output is not a completed delivery.

When a query retrieves the same preview from a public reply and its first or last segment, automatic recall uses one slot for the pair. Later segments that match only an inherited title serve as fallbacks. Distinct conclusions can still appear together. Manual search retains the original records. Only displayed cards receive exposure receipts.

**When review does not start:** Check the administrator diagnostic reason and phase: no increment, waiting for tools, unavailable CLI/model, shared budget, startup cooldown or an unknown prior call. A dispatch reservation is distinct from a started worker or model. Review currently launches the platform CLI; Antigravity's ordinary plugin works without `agy`, but its automatic administrator requires an available `agy` CLI.

## After installation

Use it for a real project task: register the goal, search existing knowledge, read applicable details, and report useful outcomes. [Manual problem workflow](#handling-a-problem-manually) explains the tools.

| I want to… | Reference |
|---|---|
| Browse the knowledge base | [Knowledge browser](#knowledge-browser) |
| Review candidates in a page | [Visual knowledge review](#visual-knowledge-review-main), or invoke `$learning-review` |
| Add semantic matching | [Semantic hybrid retrieval](#semantic-hybrid-retrieval) |
| Enable an administrator | [Optional administrator executor](#optional-administrator-executor) |
| Update the plugin | [Update an existing installation](#update-an-existing-installation) |
| Absorb an existing project's documents and history | [Explicit historical ingestion](#absorb-history-from-an-existing-project) |
| Understand the design | [Complete architecture](#complete-architecture) |

## Common questions

**Why is there no knowledge yet?** Installation connects the plugin; it creates no project experience. Events and feedback need to be organized and eligible knowledge published before normal knowledge retrieval can find it.

**Does it need another model API?** Default full-text retrieval does not. Optional administrator execution or semantic embeddings need their own configuration and may consume model resources.

**Can different devices share one database?** Default SQLite storage is local. Hosts on one device can share a project and data directory; cross-device synchronization is not implemented.

**The tools appear, but there is no current handle.** Check plugin enablement, Hook trust and the bound interpreter/runtime paths, then start a fresh project conversation. See [installation troubleshooting](#installation-troubleshooting).

<details>
<summary>macOS / Linux installation commands</summary>

## macOS / Linux

Clone the source as above, use `python3` for your Python 3.10+ interpreter, and select the commands for your host. Install each host separately if using more than one; custom paths require matching Hook and MCP settings.

Antigravity: replace this with an existing project path, then reload it in the IDE.

```sh
learning_project="/absolute/path/to/my-project"
python3 -B scripts/learning.py --workspace "$learning_project" install "$learning_project/.agents/plugins/agent-learning" --host antigravity --hook-mode observe
```

Codex: run these only when installing the Codex profile.

```sh
learning_plugin="$HOME/agent-learning-plugins/codex"
python3 -B scripts/learning.py install "$learning_plugin" --host codex --hook-mode observe
codex plugin marketplace add "$learning_plugin"
codex plugin add agent-learning@agent-learning-local
```

DSH (v1.4.40 and later source):

```sh
learning_profile="web" # Change to the DSH profile you use.
learning_project="/absolute/path/to/my-project"
learning_plugin="$HOME/agent-learning-plugins/dsh"
python3 -B scripts/learning.py --workspace "$learning_project" install "$learning_plugin" --host dsh --hook-mode observe
dsh plugin --profile "$learning_profile" add "$learning_plugin"
```

Then restart/reload the host, review its Hook trust settings and use the [installation check](#check-the-installation). Antigravity CLI users additionally install the exported directory with `agy plugin install`.

</details>

## How the project took shape

This project grew from practical questions about AI collaboration on long-running projects. How can experience survive a new conversation or context compaction? How can different Agents reuse it? How can repeated tool errors require less repeated investigation? And how can outdated or incorrect knowledge be corrected in time?

We initially planned a structured knowledge base: an Agent would look up previous experience before analyzing a problem against the current requirements and environment. As the design developed, we found that retrieval, collection, organization and maintenance also needed clear processes. Otherwise, steps would still be missed and recording experience would add work to the current task.

Drawing on engineering retrospectives, knowledge management and event-driven automation, we developed an architecture with explicit responsibilities: **the worker Agent focuses on its task, the plugin assists with retrieval and recording, the administrator organizes evidence, and checked knowledge becomes available for later work.**

Continuous learning here works through accumulated and reused project knowledge. The plugin records observable messages, tool events and outcomes, supplemented by short domain feedback. These records do not contain a model's internal thinking.

## The problems we address

| Project problem | Approach |
|---|---|
| Experience stays in a single conversation | Store project facts, operational experience and solutions in a separate local knowledge base for retrieval across conversations |
| Similar errors require repeated investigation | Retrieve relevant knowledge at task start, context restoration and supported events after tool failures, providing bounded summaries for the current task |
| Recording experience interrupts current work | Hooks collect tool events and results; short feedback supplements domain issues without requiring a retrospective document for each operation |
| Historical solutions are applied incorrectly | Keep applicable conditions, limitations, sources and revisions, with source change notices, revocation and counterexample review |
| Organization and context consumption keep growing | Review increments, bound retrieval, paginate on demand, and manage call count, concurrency and reported usage separately |
| Automation exceeds the current task scope | With execution protection enabled, check task identity, state and explicit execution authorization for integrated calls; knowledge remains reference material |

The goal is to reduce repeated work and irrelevant context so Agents can use existing experience more effectively. Knowledge exposure, declared adoption and tool observations are recorded separately; user acceptance requires independent confirmation. Task evaluation accepts usage and costs reported by an external runner. Small-sample live checks help assess quality and overhead; net benefit in long, complex projects still needs continued controlled evaluation. No fixed savings ratio or percentage improvement in quality is promised.

## Where it fits

The plugin suits projects that require long-term maintenance, frequent tool use and work handed between conversations or Agents, including software development, troubleshooting, testing, data processing and experimental workflows. Project context, domain experience and tool operation knowledge can be maintained together; each domain still needs its own evidence and acceptance methods.

The v1.4.40 stable release provides **Codex, Antigravity and DSH** profiles using rules, skills, MCP, Hooks and the same runtime core. Check event capabilities and acceptance for each host separately. Antigravity differences are documented below; other Agent environments still require their own adapters.

Storage is local by default, and knowledge is managed by project. Installation does not enable administrator execution, background scheduling, automatic publication or remote services. The first confirmed visual administrator enable recommends tiered publication; existing project settings remain unchanged.

## Complete architecture

### Overall workflow

```mermaid
flowchart TD
    User["Current user task"] --> Entry["Plugin entry: check project, session and host epoch"]
    Entry --> Task["Current task contract and subagent assignment"]
    Task --> Retrieve["Local full-text / optional semantic retrieval, summaries and restoration"]
    Knowledge[("Published knowledge: content, conditions, revisions and sources")] --> Retrieve
    Pending[("Unpublished candidates: opt-in, separate historical-batch permission")] --> CheckRef["Check relevance, sources, environment, disputes and derivation"]
    CheckRef -->|"Small index; versioned details on demand"| Retrieve
    Retrieve --> Worker["Worker Agent analyzes and executes the task"]
    Worker --> Guard["Integrated PreToolUse: execution rules and state checks"]
    Guard -->|"Allowed or observation mode"| Result["Tool events and actual outcomes"]
    Guard -->|"Denied"| Capture
    Result --> Capture["Collection, redaction, idempotency and conflict detection"]
    Capture --> Cases[("Cases, problem increments and evidence")]
    Capture --> Work[("Working observations and file associations")]
    Work --> Retrieve
    Work -.-> Summary["Separately enabled incremental work summaries"]
    Summary -.-> Work
    Worker --> Feedback["Short domain feedback or user corrections"]
    Feedback --> Cases
    Capture --> Fault["Pending failure follow-up retrieval"]
    Fault --> Retrieve
    Worker --> Delivery["Explicit delivery: active → delivered, sealed by a stop event"]
    Cases --> Stage["Stage mode: N compatible stages, deduplication and token planning"]
    Delivery --> Stage
    Stage --> Packet["Bounded review packet and existing knowledge comparison"]
    Cases -.->|"Legacy case review"| Packet
    Packet --> Admin["Administrator review when enabled"]
    Admin --> Saved["Retain bounded public response and original usage"]
    Saved --> Accept["Validate frozen material and current policy"]
    Accept --> Candidate["Knowledge candidates or governance proposals"]
    Candidate --> Pending
    Accept -->|"Local acceptance failed"| Recheck["Explicit local revalidation of eligible daily/stage replies"]
    Recheck -->|"Separate lease; no model call"| Accept
    Accept -->|"Historical acceptance failed"| HistoryRecheck["One frozen reply: operator confirms boundaries and publication scope"]
    HistoryRecheck -->|"Short lease; retain usage; do not resume the batch"| Accept
    Candidate --> Publish["Trusted entry: evidence, identity and revision checks"]
    Publish --> Knowledge
    Knowledge --> Governance["Counterexamples, maturity, revocation and batch governance"]
    Governance --> Knowledge
    Governance --> CheckRef
    Schedule["Optional: bounded scheduling, budgets and receipts"] -.-> Packet
    Schedule -.-> Publish
    Retrieve --> Exposure["Exposure and declared adoption records"]
    Worker --> Exposure
    Knowledge --> Browser["Local read-only knowledge browser"]
    Evaluation["Frozen inputs: no-memory / with-memory paired runs"] --> Report["Acceptance, elapsed time and full-workflow usage report"]
```

The main task, knowledge retrieval and experience organization proceed independently. Task delivery does not wait for background organization. Tool failures first register follow-up retrieval, which runs at the next supported prompt, restoration or tool pre-event. Administrator model calls, automatic publication and knowledge batches are configured separately; nodes in the diagram do not imply that everything is enabled by default.

**State reconciliation:** Original model attempts and usage form the accounting record; local acceptance receipts separately show whether knowledge was accepted. Repeated events and source restatements add no independent validation. Disabling work history disables only its optional index, not candidate provenance or publication checks. Both manual and automatic publication check revocation and counterexamples; restoration uses its explicit governance entry. Bounded stage scans rotate so older evidence-incomplete stages cannot permanently hide later stages with new evidence.

**Rechecking older references.** Automatic context and knowledge search previews show a neutral lookup when a recorded file changes or cannot be checked, source evidence needs review, or the reference explicitly applies to a particular experiment or stage. Reading by ID preserves the original evidence and scope. New working summaries omit the host's thread-reference metadata. The three hosts share one paged health baseline per project, followed by incremental checks on publication, revision, revocation and saved evidence changes. Structural consistency, file metadata, tool success and acceptance each establish different facts.

### Roles and responsibilities

| Participant | Responsibilities | Permissions and handoff |
|---|---|---|
| User / trusted local operator | Define tasks, set execution rules, enable optional capabilities, publish and govern knowledge | Use explicit entry points for each operation; the user reviews host Hook trust |
| Worker Agent | Analyze and deliver the task, query knowledge and work history, provide necessary feedback and adoption declarations | 11 MCP tools; bound to the current session/assignment; references cannot add execution permission |
| Plugin runtime | Check identity and versions, retrieve, collect, persist and check integrated execution boundaries | Uses deterministic program rules and accesses observable events and results only |
| Administrator Agent / executor | Propose candidates and governance suggestions; optionally organize work summaries | 16 administrator MCP tools, with no publication/revocation tools; automatic calls are off by default |
| Optional scheduler | Advance persistent review, knowledge batch and state distribution work | Stage frequency, tokens, time and global safeguards; legacy count limits remain compatible; participates only when enabled |

Rules and skills provide collaboration conventions. Runtime and Hooks with execution protection enabled check task state, authorized actions and resource scope for integrated calls. Protection covers plugin entry points; arbitrary local Shell and database access still depend on host and operating system permissions.

### Deployment and storage

```mermaid
flowchart LR
    Source["Development source / Python wheel"] --> Export["install: export a local plugin directory"]
    Export --> Host["Host loads skills, MCP and Hooks"]
    Export --> Fixed["Fixed runtime copy with a content manifest"]
    Host --> Fixed
    Fixed --> Runtime["Shared Runtime"]
    CLI["Explicit CLI operations"] --> Runtime
    Runtime --> DB[("Separate ALP_HOME: authoritative SQLite records")]
    DB --> FTS["Full-text index of active knowledge"]
    DB -.-> Vectors["Explicit refresh: optional local vector index"]
    Vectors -.-> Embedding["Configured local embedding model"]
    DB --> Browser["Local read-only browser"]
    DB -.-> Remote["Optional derived distribution target"]
```

Development source, exported plugins, fixed runtime copies and live databases are maintained separately. Exported Hooks and MCP point to the same fixed copy; its manifest records version, protocol and file digests. SQLite stores events, tasks, working observations, published knowledge and receipts. Compatible runtimes that share SQLite can reuse their own initialization receipts. Structural or index-version changes trigger a fresh check. Knowledge and work indices are maintained separately, remote copies are derived capabilities, and Runtime uses local reference material.

The same project and data directory can retain knowledge across login accounts. After an account change is confirmed, a host adapter or operator sends a boundary notification to invalidate old connections, handles and administrator writebacks. Desktop account change notifications still require explicit wiring.

### Eight modules and source mapping

| Module | Responsibilities and boundaries | Key source / resources |
|---|---|---|
| 1. Plugin integration and protocol | Unify CLI, MCP, Hook and skill entry points; export and upgrade fixed runtimes, diagnose and explicitly repair interpreter bindings, check versions, contents and role permissions | [install.py](agent_learning/install.py), [install_update.py](agent_learning/install_update.py), [installation_health.py](agent_learning/installation_health.py), [installation_repair.py](agent_learning/installation_repair.py), [software_updates.py](agent_learning/software_updates.py), [release.py](agent_learning/release.py), [mcp.py](agent_learning/mcp.py), [cli.py](agent_learning/cli.py), [hooks](hooks/hooks.json), [skills](skills/) |
| 2. Task and execution control | Store task contracts and versions, bind parent/child Agents, check trusted authorization, state, actions and balance; knowledge cannot issue authorization | [task_control.py](agent_learning/task_control.py), [execution.py](agent_learning/execution.py), [assignments.py](agent_learning/assignments.py) |
| 3. Knowledge storage and indexing | SQLite stores authoritative knowledge, revisions and sources; full-text and optional vectors are rebuildable derived indexes | [knowledge_store.py](agent_learning/knowledge_store.py), [knowledge_index.py](agent_learning/knowledge_index.py), [semantic_retrieval.py](agent_learning/semantic_retrieval.py) |
| 4. Retrieval and context management | Search published knowledge and work indices separately; share context budgets, page details, track exposure, notify changes, restore and follow up failures | [knowledge_context.py](agent_learning/knowledge_context.py), [context_storage.py](agent_learning/context_storage.py), [knowledge_output.py](agent_learning/knowledge_output.py), [work_memory.py](agent_learning/work_memory.py), [knowledge_browser.py](agent_learning/knowledge_browser.py) |
| 5. Event, evidence and case collection | Record observable events, project working observations and file relations; explicitly selected historical jobs retain versioned sources and isolated cases | [event_capture.py](agent_learning/event_capture.py), [work_memory.py](agent_learning/work_memory.py), [work_files.py](agent_learning/work_files.py), [case_store.py](agent_learning/case_store.py), [history_sources.py](agent_learning/history_sources.py), [history_import.py](agent_learning/history_import.py), [runtime.py](agent_learning/runtime.py) |
| 6. Administrator knowledge governance | Bounded review packets, model routing, calls and receipts; optional work summaries reuse executors and budgets separately from candidates and governance | [review_packet.py](agent_learning/review_packet.py), [admin.py](agent_learning/admin.py), [work_summaries.py](agent_learning/work_summaries.py), [admin_routing.py](agent_learning/admin_routing.py), [admin_providers.py](agent_learning/admin_providers.py), [admin_queue.py](agent_learning/admin_queue.py), [admin_lifecycle.py](agent_learning/admin_lifecycle.py), [admin_decisions.py](agent_learning/admin_decisions.py), [admin_governance.py](agent_learning/admin_governance.py) |
| 7. Knowledge publication and version governance | Publish, update, revoke, restore and promote through trusted entry points; save batch manifests, safe rollback and optional distribution state | [knowledge_lifecycle.py](agent_learning/knowledge_lifecycle.py), [publication_state.py](agent_learning/publication_state.py), [knowledge_releases.py](agent_learning/knowledge_releases.py), [knowledge_sync.py](agent_learning/knowledge_sync.py), [hindsight.py](agent_learning/hindsight.py) |
| 8. Background scheduling, budgets and effect evaluation | Persistent work, call budgets, exposure/adoption observations and independent paired task evaluation | [scheduler.py](agent_learning/scheduler.py), [admin_usage.py](agent_learning/admin_usage.py), [learning_evaluation.py](agent_learning/learning_evaluation.py), [task_evaluation.py](agent_learning/task_evaluation.py) |

[runtime.py](agent_learning/runtime.py) combines the eight modules, unifying project, session, account boundaries and database transactions. The modules share versions and data contracts within the same runtime.

[host_sessions.py](agent_learning/host_sessions.py) defines host session boundaries, [antigravity.py](agent_learning/antigravity.py) and [dsh.py](agent_learning/dsh.py) adapt native events, and [host_resources/antigravity](host_resources/antigravity/) and [host_resources/dsh](host_resources/dsh/) hold the native profiles. All three exports use the same knowledge, retrieval and governance core.

### How each module works

**1. Plugin integration and protocol.** CLI provides explicit local operations, MCP exposes tools by role, Hooks receive host events and skills describe the workflow. Initial `install` validates resources and exports atomically; `--upgrade` validates the old installation and retains a backup before switching directories. Fixed runtime entry points check content identity. Optional background version checks only read GitHub Release metadata and do not participate in knowledge review or execution authorization. MCP connections bind to a session through a trusted handle, and arguments cannot elevate a role.

**2. Task and execution control.** The current task stores goal, scope and status. Contract revision, state write version and execution epoch distinguish changes. A child Agent's assignment freezes the parent task snapshot at dispatch. Execution protection checks explicit authorization, actions, paths, budget and validity; after a task change or pause, old permission cannot authorize a new operation.

**3. Knowledge storage and indexing.** SQLite stores published content, revisions, evidence sources and action receipts. Categories cover project, domain, operation and mixed problems; kinds distinguish facts, specific solutions and reusable methods. The full-text index projects active knowledge only. Content and sources are read from the same database snapshot.

**4. Retrieval and context management.** Queries use the current question and explicit task filters; bounded recall checks matches and source state. The default shared budget is 2400 characters: up to three published knowledge cards have priority, while up to three working-history indices use at most 600 of the remaining characters. Incomplete conditions produce `read_required`; identifier cards retain file-change warnings. MCP search and read check recorded size/mtime metadata in the same checkout, which is not content verification. Knowledge sections and working summaries/evidence have separate revision-bound pages, and exposure ledgers track changes. After actual compaction, a safe query keeps its most relevant work match first. With multiple work slots, reserve at most one for a strictly scoped same-task handoff, then fill ordinary records. A single slot favors the match; without a match, try the handoff. Unsafe queries attempt only handoffs. At most 20 handoff candidates receive identity and final health checks; old exposure alone never restores text, and exhausted total budgets may omit the handoff.

Automatic-context coverage is separate from exposure audits. Only complete automatic cards register reusable fingerprints. Within a trusted context and one channel, unchanged sources, exact material, conditions, evidence level, publication tier and file state can suppress repeats. Cross-channel coverage uses only the complete same-source fact rule described in 1.4.16. Progress-only `write_version` updates do not invalidate coverage. Compaction and task/host/checkout boundary changes require fresh checks. Source-risk notices remain independent. This bounded, disposable cache replaces neither execution checks nor audit records.

**5. Event, evidence and case collection.** Tool events, public delivery notes and feedback create problem increments. Valuable visible events also become working observations with file associations; ordinary reads only assist those associations. Duplicate callbacks are deduplicated, conflicts retained, and late callbacks follow original boundaries. Recovery associations require explicit complete script/test targets; a shared runner, script basename or partial word overlap cannot establish the relationship. Tool success, completion and statements remain separate from user acceptance. Deterministic indexing makes no model calls.

**6. Administrator knowledge governance.** Stage mode counts actual deliveries, freezing bounded batches by frequency and executor semantics. Each case independently compares knowledge/candidates and retains evidence, conditions, limitations and decisions; legacy case review remains available. Reuse checks valid receipts and changed material, distinguishing missing evidence from uncovered sources. Publication checks user policy and provenance per case, preserving verified-operation and sourced-reference evidence levels. Domain conclusions, patterns, counterexample dispositions and other governance retain their trusted entry points.

**7. Knowledge publication and version governance.** Publication checks the candidate's basis, identity, sources and target revision; identical requests return receipts idempotently. Published knowledge supports updates, revocation, explicit restoration, counterexample handling and maturity promotion. Knowledge batches save deterministic entry manifests and differences. Batch rollback cannot overwrite newer content or revive revoked knowledge.

**8. Background scheduling, budgets and effect evaluation.** Bounded `tick`/`run` advances persistent work and supported events wake short-lived runners. Stage review dynamically reserves tokens for actual requests across the project's hosts, retaining global and concurrency safeguards; legacy review retains count limits. Batches share a runner deadline and unknown usage stays reserved. Effects distinguish exposure, declared adoption and actual results. Unattended all-day wakeups still need host or external runtime support.

### Data contracts throughout the workflow

| Data | Core contents | Why it is retained |
|---|---|---|
| Project and session identity | Project scope, `context_handle`, Agent identity, `host_epoch` | Establish query/write ownership and invalidate old connections after account changes |
| Task and assignment | `task_id`, `revision`, `write_version`, `execution_epoch`, goal and scope | Distinguish contract, state and execution changes so old task writebacks cannot enter a new task |
| Events and operations | Event references, tool call identifiers, input digests, results, task snapshots and conflict state | Support traceable evidence, idempotent callbacks and source health checks |
| Working observations and file relations | `memory_id`, revision, source version, checkout, relative path, relation and visible coverage | Find unpublished work while keeping file hints, summaries and execution ownership separate |
| Problems and cases | Problem ID/revision, event references, domain feedback and potential recovery links | Organize scattered observations into reviewable problem increments |
| Candidates and knowledge | Title, content, category, kind, applicability, limitations, evidence level and metadata | Make retrieval and adoption conditional, with sources available for rechecking |
| Revisions and governance state | Knowledge ID/revision, active state, maturity, source version, action and batch receipts | Distinguish content changes, source changes, publication state and historical operations |
| Budgets and effect records | Call reservations, known/unknown usage, exposure method and adoption declarations | Control incremental organization usage and retain the evidence boundaries of effect observations |

Candidate metadata may include `tool`, `tool_version`, `error_code`, `environment` and `verification`; unknown values remain unknown. Published knowledge active state, content revision, evidence level and maturity are maintained separately; none may be inferred from another.

### How automation reduces missed steps

This table describes the Codex event chain. Antigravity uses a separate adapter; see [host differences](#host-differences-and-evidence).

| Trigger | Plugin action | Boundary |
|---|---|---|
| `SessionStart` / `UserPromptSubmit` | Bind identity, retrieve relevant knowledge, restore tasks and notices | Insufficient matches are not injected; short continuations may reuse an unchanged query plan |
| `SubagentStart` | Create an independent identity and assignment, then query knowledge for that task | Requires a reliable Agent ID; independent MCP connection lifecycle depends on host wiring |
| `PreToolUse` | Check covered rules, send invalidation/failure follow-ups and small indices for explicit file targets | Observation mode is the default; file references grant no permissions and arbitrary shell targets are not guessed |
| `PostToolUse` | Save results/source state, build observations and file associations, queue failure retrieval | Completion is separate from problem resolution; indexing calls no model by default |
| MCP queries and feedback | Record knowledge actually returned to a bound session; supplement problems and adoption declarations | Unbound queries do not guess a session; exposure does not mean the model read it |
| Background wakeups at `Stop` / `SessionStart` | Advance incremental review, batches and distribution when configuration permits | Bounded execution; unchanged work is skipped; wakeup with no running host is not guaranteed |
| Knowledge revision, revocation or source changes | Save version changes and notify exposed sessions through later supported events | Complete notices that do not fit wait for later delivery; internal model content cannot be deleted |

These mechanisms make retrieval and event recording less dependent on the Agent remembering every step. Domain judgment still requires the Agent to consider current requirements, environment and evidence, and publication checks cannot prove arbitrary natural language conclusions correct.

## Installation and maintenance reference

The short installation steps above use observation mode and the default local data directory. This section covers project bindings, host differences, custom paths and explicit maintenance operations.

### Antigravity bindings and loading

Initial export requires an explicit existing workspace. MCP and Hooks bind the workspace and data directory by absolute path. Export may create the home container and its `runtime-releases` directory to install code. It creates no SQLite database or configuration file, reads or writes no existing knowledge database/configuration, and changes no host configuration.

The native export contains root `plugin.json`, `mcp_config.json`, `hooks.json`, rules and worker/admin skills. Codex has its own manifest and entries. Receipts record `target_host`; upgrades cannot replace one host profile with another.

Antigravity IDE / 2.0 can load project `.agents/plugins/` or global `~/.gemini/config/plugins/` directories. Prefer project loading: the plugin is bound to one workspace, and loading that export into other workspaces is rejected. Antigravity CLI copies installed exports into `~/.gemini/antigravity-cli/plugins/`; upgrading the export alone does not update that copy. [Official plugin guide](https://antigravity.google/docs/plugins/)

Every Antigravity stateful MCP request must explicitly supply the current Hook handle. An MCP process can serve several chats; an omitted handle does not inherit another chat. Supply the handle on queries to register knowledge exposure too. Without it, only project queries are available. Observe mode omits PreToolUse, so correct handle use and rules still establish correspondence for MCP writes; enforce adds a native pre-tool origin check.

<a id="3-host-differences-and-evidence"></a>

### Host differences and evidence

| Workflow | Codex | Current Antigravity adapter |
|---|---|---|
| Automatic context | Supported user prompt, session and restoration events | PreInvocation using registered goals, recent queries and actual errors |
| Current user prompt | Supported Hook prompt | Native public fields or verified public user fields from the Hook-supplied transcriptPath and matching invocation; use task_update when unavailable |
| Public responses | Actual public output supplied by the host | Matched PostInvocation may save a bounded response as partial working history; it does not establish task delivery |
| Context delivery | Track previous injections and avoid repeated text | Render bounded ephemeralMessage each invocation, with compact lookup indexes for recently repeated routine history |
| Tool observations | Classify actual responses | Nonempty PostToolUse.error is failure; empty means call_completed only |
| Execution checks | Connected rules and trusted approvals | Observe omits PreToolUse; enforce returns ask on passing checks and deny on rejection |
| Stop | Registered delivery and public output | Records loop stopping; fullyIdle does not prove user acceptance |
| Compaction, children, login | Supported events and explicit entry points | No invented equivalent events; ambiguous numbering needs trusted reset |
| Administrator | Optional Codex CLI review executor and separate admin tools | Requires independent agy CLI, not App/IDE/agentapi; complete automatic stage review remains unverified in a live host; off by default |

The adapter follows the [official Hooks contract](https://antigravity.google/docs/hooks). A Hook-supplied `transcriptPath` permits bounded recovery of recognized public fields only for the verified current invocation and conversation directory. It does not scan account history, artifacts, tool payloads, internal reasoning or old Stop records. Without final outputs, exit codes or asynchronous outcomes, it does not generate tool_success evidence or satisfy publication policies requiring that level. Feedback retains its reported status. In observe mode, a Post without a verified Pre remains unassociated with a task; errors can still trigger bounded followup searches. Repeated ephemeral summaries still use model context. Caching avoids repeated retrieval; it is not evidence of net token savings.

Invocation completion, searchable public responses, stage delivery and administrator review are checked separately. Recent project capture observations may concern different invocations and cannot be combined to claim complete coverage of one turn.

Within the same verified user step, Antigravity prioritizes lookup for new tool failures from that step. A new user input gets priority for its own topic. An eligible historical tool failure with a healthy source and no file association appears once per verified user step. Changes to the source, task contract, execution epoch or user step trigger a fresh check. Full cards and indices keep the evidence truncation marker. Routine repeated history and failures without a verified user boundary may be shortened to an index with an ID and revision. After 180 seconds the full form is eligible again. Source risks, file notices, published knowledge and candidate references keep their separate delivery paths.

When the host export wraps a request in fixed tags and a timestamp, Antigravity verifies the complete request, user step and transcript branch. Later callbacks can reuse the verified request archive within the same boundary, and a new callback can verify again after a temporary read failure. Sealing requires valid terminal evidence for the exact delivery. The panel distinguishes host execution errors, missing public text and missing matching stage receipts.

Multi-workspace callbacks must mount the bound project. Tool resources verify attribution; uncertain callbacks stay unassociated, and enforce rejects them. Native tool argument mappings are distinct from Codex. For example, run_command is command execution and cannot bypass read-only protection through a rule labeling it as a read.

Without a reliable new-user-prompt boundary, Hooks cannot automatically establish that a new requirement replaces the previous task. Workers must update the goal/scope when requirements change. Enforcement checks the registered contract and trusted approval; it does not establish authorization for every native user prompt. Native installations ignore an inherited ALP_CONTEXT_HANDLE and require the current Hook handle on each stateful request.

<a id="4-explicit-enforcement-reset-and-account-change"></a>

### Explicit Antigravity enforcement, reset and account change

From a trusted terminal, update the export to enable enforcement:

```powershell
$learningProject = "D:\Projects\my-project"
$learningPlugin = Join-Path $learningProject ".agents/plugins/agent-learning"
python -B scripts/learning.py install "$learningPlugin" --host antigravity --upgrade --hook-mode enforce
```

The adapter never returns automatic allow or permissionOverrides. The existing trusted execution-approve entry must still authorize the current task with native tool names and argument fields. ask follows the host's approval settings. Host Deny composition, timeout, killed processes and malformed responses have not been accepted in a live host; universal hard rejection on failure is not established.

For native approvals, put the global `--host antigravity` option **before** the `execution-approve` subcommand. Use the real task ID and write version from the current task receipt; `1` below is only an example:

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host antigravity execution-approve --conversation "native-conversation-id" --expected-task-id "ACTUAL_TASK_ID" --expected-write-version 1 --rules "D:\Policies\antigravity-rules.json"
```

Pass the raw native `conversationId`, not the database's prefixed identity. The CLI adds the Antigravity host namespace. Rule tool names and argument fields must match the actual native call; Codex rule examples are not interchangeable.

The sidecar can open even if workspace Hooks have not loaded. When a chat has no recorded binding, check the workspace plugin, folder trust and Hook loading. Recent project capture may belong to another chat. Native workspace inputs accept absolute paths and encoded local file URIs. Remote file authorities are rejected. Dispatcher errors on stderr use fixed event and reason codes without conversation text or local paths.

When step counters regress, an ambiguous conversation cannot receive a new handle or reuse a pending error query. Check Hook loading first. Then open a new chat or reset the specific idle conversation from a trusted terminal. A reset cannot load an inactive plugin. For a custom knowledge directory, include the original `--home` before the subcommand.

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" antigravity-session-reset --conversation "native-conversation-id"
# After a confirmed real login account change
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host antigravity account-changed --notification-id "stable-id-for-this-notification"
```

Reset pauses the task and invalidates old handles and execution approvals. A later Hook binds again; explicitly resume and reapprove the task. Reset is CLI-only, not a worker MCP tool. Unknown late events cannot strengthen evidence. Account notifications require a trusted source; the plugin reads no login credentials and does not automatically detect Antigravity account changes.

<a id="5-shared-knowledge-upgrades-and-administrators"></a>

### Shared knowledge, upgrades and administrators

0.14.1 corrects native event identity: model names are diagnostic only, actual input changes trigger conflict detection, and recorded event bodies remain redacted. If a conversation already has 0.14.0 receipts, use the `antigravity-session-reset` entry above after upgrading, then resume the task and renew execution approval. Old hashes cannot reliably recover actual inputs, so old events are not automatically replayed. Knowledge and source records remain available.

The same ALP_HOME/--home and project mapping share knowledge, candidates, sources and governance queues. Conversation identities are namespaced by host. Changing one host's account preserves the other host's worker sessions, while shared governance calls are fenced and unknown usage stays reserved for reconciliation.

Default installations can share the same default directory. For a custom directory, export Antigravity or DSH with explicit `--home PATH` and follow the [Codex wiring](#custom-knowledge-directory-in-codex) for both its host and MCP process. Browser, administrator and trusted CLI commands must use that directory too. If using `ALP_CONFIG`, all relevant processes must select the same configuration file. Exports currently bind the default host instance; other instance identities are available only through trusted Runtime commands.

Review cases manually through a separate administrator interface, or configure a CLI knowledge reviewer for the corresponding host; DSH supports v1.4.40 or later. An admin skill is guidance; the default native MCP role remains worker. See [administrator setup](#optional-administrator-executor). Automatic review, scheduling, publication and remote services remain disabled by default. Local SQLite sharing is on one device; sharing across devices needs separate synchronization.

Current source v1.4.106 uses schema **27**, internal publication protocol **25**, and formal/work/semantic indexes **7/3/1**. Routine deferral, terminal capture and phase backlogs are checked separately. Manual historical queries, guides, risk notices and strict task handoffs remain available. Partial public responses are not complete phase delivery. Update and reload shared-database hosts together. Installation enables no administrator, history or publication policy. Real-task acceptance is separate.

Upgrade Antigravity or DSH with its matching `--host` and `--upgrade`. Omitted workspace/home bindings are preserved; explicit changes update both MCP and Hooks. Update a custom Codex MCP entry's runtime paths as described below. Old exports and runtime copies are retained, and external knowledge/configuration is untouched. Reload or reinstall host caches and review changed entries. Hosts can share one fixed runtime release but update their own export directories.

Stop the runtimes that share the database and back it up, then update and reload all connected hosts. Event correction requires schema 26 or later. Tool input deduplication requires schema 27.

Correcting an evidence record also removes dependent feedback from review input, automatic publication, retrieval, and shared archive text. The local correction receipt and explicitly independent feedback remain available. Equivalent receipts for the same tool operation cannot restore corrected evidence. DSH's taskless error lookup requires a current, traceable source. If a reviewer has already received the material, a later correction still prevents decisions based on stale evidence from being committed.

### Custom knowledge directory in Codex

<details>
<summary>Expand if using a custom ALP_HOME or ALP_CONFIG</summary>

**Codex exports currently do not bind `--home` or automatically forward `ALP_HOME` / `ALP_CONFIG` to MCP.** Default-directory installations need no configuration below. Custom directories require both Hooks and the tool process to use the same path. [Official Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp)

1. Set `ALP_HOME` in the environment that launches Codex. Windows PowerShell example, replacing the path:

   ```powershell
   $learningHome = "D:\AgentLearning"
   [Environment]::SetEnvironmentVariable("ALP_HOME", $learningHome, "User")
   $env:ALP_HOME = $learningHome
   ```

   On macOS / Linux, set the same variable in the environment that launches the host. An `export` in one terminal does not change a running desktop process. Configure `ALP_CONFIG` the same way if using a separate configuration file.

2. After export, connect the project installation using the same knowledge directory:

   ```powershell
   python -B scripts/learning.py --home "$learningHome" --workspace "$learningProject" codex-connect --installation "$learningPlugin"
   ```

   This passes matching `ALP_HOME` / `ALP_CONFIG` values to both MCP process environments without globally binding one project's panel. For a custom Codex configuration directory, add `--codex-home PATH`. Inline configurations that cannot be safely merged and unrelated servers using the same name are preserved and reported as errors. Keep knowledge outside source, exports and fixed runtime copies.

3. Fully quit and restart Codex, open a new project conversation, and run the [connection check](#check-the-installation). After upgrades, update interpreter/script paths from the new receipt and reload; retain the knowledge directory.

</details>

### Installation contract and MCP entry

`install` validates resources, copies them into a temporary directory and publishes the export atomically. Both MCP and Hooks point to the same fixed runtime copy, rather than another copy in the export directory or host cache. The release manifest records the version, protocol and digest of each file; entry points check that their contents agree. This is neither a digital signature nor operating system permission isolation. Export does not change Codex configuration; the `codex plugin` commands above register and install it.

By default, fixed runtime copies reside in `%LOCALAPPDATA%\AgentLearning\runtime-releases` on Windows or `~/.local/share/agent-learning/runtime-releases` on POSIX. Retain that directory and its interpreter. Moving the export source does not affect generated runtime entry points. Set the runtime directory with `install --runtime-store PATH` or `ALP_RUNTIME_STORE`; a temporary `ALP_HOME` does not change it.

For Antigravity, the default knowledge home can contain its direct reserved `runtime-releases` directory. This is a narrow path exception: arbitrary overlaps with runtime storage, the source or export remain rejected. Export preserves the external knowledge database and configuration. A validated fixed release can be exported again using its existing runtime store or an external `--runtime-store PATH`; the destination must still stay outside the source and fixed release.

To make covered tool calls fail closed even when configuration is damaged, explicitly export with `install PATH --hook-mode enforce`. This writes the protection mode into the trusted entry point. `--hook-mode observe` fixes observation mode; when omitted, the current effective configuration is used. Changing an entry command requires the host to review Hook trust again.

The source `.mcp.json` is a template; installation renders actual absolute paths into the exported copy. Native Codex catalog loading and installation commands have been checked locally with isolated configuration, without changing the current user's plugin configuration.

The standard wheel includes export resources and supports `python -m agent_learning.cli`. The runtime, CLI and MCP use UTF-8; Chinese requests do not need ASCII escaping to work around system encoding.

### Upgrade Codex with conversations in progress

**Prepare the new export during ongoing work. Switch when all projects are idle.** Starting with 1.4.103, a project already wired with `codex-connect` can retain its old installation while new processes use a sibling export. Check the version loaded by each connection with `learning_status`. Shared Hooks require separate review. Codex may skip events while changed Hooks await trust.

Use the existing project, knowledge directory, interpreter and Hook mode. This example uses observe mode and an external project installation.

```powershell
$project = "D:\Projects\my-project"
$homePath = "D:\AgentLearning"
$old = Join-Path $env:USERPROFILE "agent-learning-plugins/codex-my-project"
$new = "$old-next"  # Choose an unused sibling directory
$receipt = Get-Content -LiteralPath (Join-Path $old "runtime-release.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$py = $receipt.python
$baseArgs = @("-B", "scripts/learning.py", "--workspace", $project, "--home", $homePath)
& $py @baseArgs install $new --host codex --hook-mode observe --runtime-store (Split-Path $receipt.runtime_directory -Parent)
if ($LASTEXITCODE) { return }
$linkArgs = @("codex-connect", "--installation", $new, "--rolling-from", $old)
# Keep the next line when linked worktrees still use an inherited 1.4.101 or 1.4.102 connection
$linkArgs += "--keep-project-launcher"
& $py @baseArgs @linkArgs --check
if ($LASTEXITCODE) { return }
& $py @baseArgs @linkArgs
if ($LASTEXITCODE) { return }
```

Omit `--keep-project-launcher` to switch new primary connections immediately. Keeping it preserves the primary's command while the updated global launcher can serve registered worktrees. Pass the original `--config` for a custom `ALP_CONFIG`. Verify each existing project.

When a rollout or its final step would change files, both preview and apply check the last 30 minutes of activity across projects using the default Codex instance in this knowledge directory. A `deferred` result (exit 3) preserves the current configuration and the staged export. Retry from `$linkArgs` in a separate terminal once conversations finish. The conversation that requested the upgrade counts too. Use `--offline-rollout` only for confirmed offline setups with no database or no Codex session history. Active sessions, database locks and incompatible schemas still block the switch.

Use `--defer-if-active` below when updating the separate marketplace export. **Immediately before refreshing the shared plugin cache, run the following check and proceed only on `quiet`.**

```powershell
& $py @baseArgs codex-upgrade-check
if ($LASTEXITCODE) { return }
```

Run this check even if no wiring changes were needed. It only observes the selected knowledge directory. It cannot intercept an external refresh or detect missing events or work started after the check. Keep the projects idle through Hook review and reconnection. No tools are replayed or missing receipts synthesized.

Both installations must match the project, interpreter, runtime store, storage paths and Hook mode. Their protocols and database formats must be compatible. Each process runs its own verified code. Failed wiring attempts restore files where possible and preserve concurrent edits and backups.

Once the project is idle and old processes have exited, run `& $py @baseArgs codex-connect --installation $new --rolling-from $old --finish-rollout` and reload the project connection. This retires the overlap registration and leaves the old export and shared runtimes intact. Keep both exports in place during the transition. No administrator is started or Hook trust granted.

### Update an existing installation

**If other conversations may still be working, use a guarded upgrade.** Run the new release from a separate terminal. Substitute the existing export and knowledge directories. For DSH and Antigravity use the corresponding export with `--host dsh` or `--host antigravity`.

```powershell
$learningPlugin = Join-Path $env:USERPROFILE "agent-learning-plugins/codex"
$learningHome = "D:\AgentLearning"  # Replace with your existing directory containing runtime.sqlite3
python -B scripts/learning.py --home "$learningHome" install "$learningPlugin" --host codex --upgrade --defer-if-active
if ($LASTEXITCODE -ne 0) { return }
```

- `deferred` (exit code 3) leaves the old export in place. Recent unfinished activity, a busy database or incomplete registration can prevent the switch. Wait for the turn to finish or check the data directory before rerunning. No automatic retry or host refresh is scheduled. The new fixed runtime may already be staged.
- `updated` means the export has changed. Refresh the Codex plugin cache, review changed Hooks when prompted and reconnect. In DSH reload the installed bundle. In Antigravity refresh an existing sidebar registration with `install-ui --upgrade` and reopen the host. An `unchanged` export needs no switch.
- The check reads local event status from the last 30 minutes. It covers the default host instance in the selected database for the shared Codex cache and unbound DSH bundles. Bound DSH and Antigravity exports check their original projects. A child finishing cannot close a parent turn. Antigravity must report a native Stop with `fullyIdle=true`. Missing events, long silent work or new turns after the check may escape detection. The check cannot restore missed events or grant Hook trust.

When the host is idle, you can also upgrade offline without checking activity.

```powershell
$learningPlugin = Join-Path $env:USERPROFILE "agent-learning-plugins/codex"
python -B scripts/learning.py install "$learningPlugin" --host codex --upgrade
# Optional: use release_id from the old directory's runtime-release.json
python -B scripts/learning.py install "$learningPlugin" --host codex --upgrade --expected-release-id OLD_RELEASE_ID
```

The upgrader checks the old plugin identity, fixed runtime, MCP/Hook paths and managed file digests before preparing the new export. Omitted `--runtime-store` and `--hook-mode` inherit their old values. Modified managed files, conflicting extra files, source/fixed runtime targets, links or a knowledge database such as `runtime.sqlite3` inside the export cause rejection. Ordinary upgrades leave the database unopened. The optional check uses an absolute `--home`, the existing binding or `ALP_HOME` and cannot change the data binding. Neither flow writes to the database or user configuration. Extra personal files and empty directories are retained without becoming managed plugin files.

A real update returns `backup_directory` and both release identities. The complete old export is retained on the same volume outside plugin discovery under `agent-learning-installations/<installation-identity>/backups/`, along with the old fixed runtime. Identical content and bindings return `unchanged` without another backup. A target lock and snapshots detect concurrent changes; switch failures attempt restoration. Directory switching has a brief gap. A hard process exit can leave a lock or backup; inspect the receipt, target and `.alp-install-*.lock` before manual recovery. The installer does not steal locks or delete backups automatically. Downgrades are rejected.

Preview legacy backups before explicitly relocating the exact current selection:

```powershell
python -B scripts/learning.py installation-backups --installation "$learningPlugin" --limit 128
python -B scripts/learning.py relocate-installation-backups --installation "$learningPlugin" --limit 128 --plan-id "plan_id from the preview" --confirm
```

The full read-only preview checks release identity, workspace/home bindings, managed content and extras. Changed, unknown or actively referenced entries stay in place. Relocation preserves all contents and attempts rollback on failure; it changes neither knowledge nor the active installation or host configuration. `--keep` recommends recoverable releases within the visible page; **it never deletes files**. Large inventories require new previews for each batch. DSH uses the same CLI maintenance commands. The UI inventory does not hash releases or authorize relocation.


Restart Codex after updating the local source directory and review changed Hook definitions. Existing MCP processes can retain the old runtime, so verify the active plugin after reloading. Refresh Antigravity's registered UI bridge with `install-ui --upgrade` and update the active DSH profile's export as applicable. Use a schema-27-compatible runtime for every host before reconnecting to the upgraded database. Administrators, historical review and publication follow their existing settings. [Official local plugin update guidance](https://developers.openai.com/plugins/build/plugins)

### Interpreter diagnostics and repair (1.1.5)

Exports pin an absolute Python path. Removing a virtual environment or clearing a host cache can prevent MCP, Hooks and panels from starting; a missing interpreter cannot display its own diagnostic page. Run the updated source with a **working independent Python**:

```powershell
python -B scripts/learning.py installation-check --installation "$learningPlugin"
python -B scripts/learning.py repair-python --installation "$learningPlugin" --python "ABSOLUTE_PYTHON_PATH" --confirm
```

The check verifies installation identity, interpreter availability, version and required standard libraries. `repair_needed` exits 1. It neither opens knowledge nor calls a model. `healthy` does not verify desktop rendering or current-session Hooks. Disposable-path detection cannot identify every possible cache.

Repair supports all three hosts and retains the exact frozen release, workspace/home bindings, Hook mode, DSH workspace list and personal extras. It atomically replaces only the export's interpreter launch files, retains a full backup and leaves knowledge, configuration and fixed runtimes untouched. Modified managed files, identity mismatches or concurrent changes stop repair. Repeating it is idempotent. **A regular `install --upgrade` keeps the original interpreter, even when this installer is invoked from a host cache.** If the original is missing or in a known disposable location, explicitly select a replacement with `--python PATH`.

For a project-bound Codex export, explicitly refresh its verified connection and any previously registered Action:

```powershell
python -B scripts/learning.py --workspace "$learningProject" codex-connect --installation "$learningPlugin" --repair-python
python -B scripts/learning.py --workspace "$learningProject" codex-action --installation "$learningPlugin"
```

The repair option accepts only verified old Agent Learning Python connections, not other programs or another project's panel. Use the existing project-bound export when reconnecting a global source; do not add an unintended project. Antigravity UI bridges need `install-ui --upgrade` to refresh receipt fingerprints; copied CLI installations must be reinstalled. Refresh the actual DSH profile installation as appropriate. Reload the host and review changed Hook paths when prompted. None of these operations enables administrator review, historical absorption or publishing. Current database schema and internal protocol are 21; update every runtime sharing the database.

### Automatic GitHub version checks

Release checks read public metadata and keep their cache separate from the knowledge database. These commands do not initialize Runtime:

```powershell
python -B scripts/learning.py update-check --force
python -B scripts/learning.py update-status
```

These commands use the default data directory from the quick install. If you configured a custom directory, pass the same `--home PATH` to both commands.

`update-status` only reads the cache: no network request or database creation. Manual `update-check` works with automatic checks disabled. `--force` skips the normal interval while respecting server rate limits. Failures return `state=error` or `rate_limited`, which does not establish that the installation is current. A successfully printed state JSON exits 0; invalid configuration or local I/O errors exit 1.

To opt in, add this section to your configuration:

```json
"software_updates": {
  "enabled": true,
  "repository": "swenbo1-web/agents-learning",
  "channel": "stable",
  "interval_seconds": 86400,
  "timeout_seconds": 3
}
```

Codex root `SessionStart(startup/resume)` events dispatch a separate short process; later startup/resume or fresh user-prompt events read cached notices. Antigravity fresh `PreInvocation` events check local intervals and notification state and dispatch bounded background checks. Compaction, clear and subagent events do not dispatch them. Conversations share network caches and locks; checks default to a daily interval. Knowledge injection does not wait for network requests. Failures back off, responses are bounded and ETag/304 is supported. The timeout controls sockets and response reads, not a strict process deadline for operating system DNS.

Notices include bounded release titles and notes and ask whether to update. Delivery is deduplicated by version and channel: Codex uses `systemMessage`; Antigravity supplies an `ephemeralMessage` for the agent to relay. The latter is model context, not a native user popup. Delivery does not prove reading or approval. Results from an initial background check appear at a later supported event; the plugin does not notify while the host is closed.

```powershell
python -B scripts/learning.py update-notice
python -B scripts/learning.py update-choice snooze --snooze-seconds 86400
python -B scripts/learning.py update-choice ignore --version 0.16.0
python -B scripts/learning.py update-choice reset
```

Use an actual cached new version; `0.16.0` is only an example. Snooze/ignore decisions are shared across hosts for that exact version. These commands do not install code, start historical ingestion or initialize the knowledge database. Automatic checks remain disabled by default; users who never enabled them cannot be remotely forced to receive notices.

The `prerelease` channel includes previews; `stable` excludes them. Only eligible semantic versions in the latest 20 Releases are compared. Commits, ordinary tags and unpublished development versions are not updates; `ahead` means the local version exceeds the published version found. Checks use the official GitHub API without reading login tokens, downloading/executing code or replacing an installation. Apply new code with the explicit upgrade command above. [GitHub Release API](https://docs.github.com/en/rest/releases/releases)

### MCP tools and roles

You can also start a standalone stdio MCP service:

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" serve --role worker
python scripts/learning.py --workspace "D:\Projects\my-project" serve --role admin
```

| Role | MCP tools |
|---|---|
| Worker Agent (11 tools) | `candidate_reference_read`, `candidate_reference_feedback`, `knowledge_search`, `knowledge_read`, `work_memory_search`, `work_memory_read`, `session_context`, `task_update`, `case_feedback`, `knowledge_use`, `learning_status` |
| Administrator (16 tools) | The tools above, plus `problem_list`, `review_packet`, `submit_candidate`, `review_list`, `propose_governance` |

MCP exposes no publication or revocation tools. The startup entry point determines the role; tool arguments cannot elevate it. Skills are available in [learning-worker](skills/learning-worker/SKILL.md) and [learning-admin](skills/learning-admin/SKILL.md).

These restrictions apply to this service's entry points. Arbitrary Shell access or direct database access under the same operating system account is outside the MCP role isolation guarantee and requires host permissions and account isolation.

### Session identity and context restoration

After a mid-turn Codex reload, an identified parent `PreToolUse` can relay an existing handle once per task boundary if the task is inactive or the parent calls `session_context` without a handle. The project, conversation and current account epoch must match. Check the task and write version before writing. If there is no valid binding, wait for the next user prompt. Recovery cannot resume a task or give a child the parent's handle.

Two related work reports from different conversations retrieved together may share one index card when both are reported statements with no risk warnings. Each keeps its visible title, conclusion, ID, revision and separate exposure receipt. Grouping does not imply agreement or raise the evidence level.

The connection binding below applies to Codex. Antigravity requests must explicitly carry the current handle on every stateful call, as described above.

`SessionStart` and `UserPromptSubmit` inject `context_handle=...`. The worker Agent initially calls `session_context(context_handle=...)` or passes the handle to `task_update` or `case_feedback`. The current MCP connection then remains bound to that handle, and `conversation_id` may be omitted. Other conversations or handles are rejected. Identity and business updates are rechecked in the same transaction; a failed update cannot leave an incorrect project binding.

After context compaction, use `session_context` to restore the task, revision, write_version, status and execution readiness without summarizing the history again. Without a trusted handle, only project knowledge and project status may be queried; the service does not guess the most recent conversation or register an arbitrary one. A trusted local operator may register an explicit identity with `session-bind --conversation ID`, then start a bound service with `serve --context-handle HANDLE`. Manual CLI `task` and `feedback` remain explicit local operation entry points.

When `SubagentStart` provides a reliable `agent_id`, the subagent receives an independent handle, knowledge exposure state and fixed assignment. The assignment binds the parent task ID, revision, state version and execution turn at dispatch. If the parent task changes, old feedback still belongs to the original task, and the old assignment cannot use a new authorization. `session_context` returns both the dispatched task and the current parent task; it cannot overwrite the parent task. A subagent without a reliable ID or an assignment from before an upgrade is not assigned by inference and must be dispatched again with a new identity. If the host makes parent and child Agents share an already bound MCP connection, the child needs its own bound connection. The host's parent/child MCP connection lifecycle has not yet been accepted through live validation.

### Switching Codex / ChatGPT login accounts

The same project and data directory continue to share published knowledge and historical evidence; separate databases are not created per login account. An account change notification advances the local `host_epoch`, invalidating old connections, handles and administrator writebacks. New connections bind through the next Hook or explicit `session-bind`. Task history and daily call counts are not reset. Old calls with unknown results are not automatically retried, and commands that have already run are not treated as a reason to execute them again.

A trusted host adapter or operator calls this after confirming the change:

```powershell
python scripts/learning.py account-changed --notification-id "unique-login-event-id"
```

A unique notification ID provides deduplication; without one, each call represents a new boundary. All notification sources must use the same `ALP_HOME` or `--home`. This entry point does not read, save or change login tokens, and does not log in, log out or reset usage limits.

**Desktop account changes are not currently subscribed to automatically.** The official app-server exposes `account/updated` and login completion notifications, but a plugin cannot assume it is connected to the desktop application's internal notification channel. An adapter should emit boundary notifications from the login lifecycle it actually controls. Comparing only `authMode` or a subscription plan cannot identify an A → B switch using the same authentication mode; the implementation does not rely on the modification time of `auth.json`. See the [official app-server account API](https://learn.chatgpt.com/docs/app-server).

### Installation troubleshooting

| Symptom | Check |
|---|---|
| No `python`, `codex` or `agy` command | Check PATH and the required host version; Antigravity IDE loading does not require `agy` |
| Plugin absent in Codex desktop | Check the OS user, `CODEX_HOME`, registered source and selected source; restart |
| Knowledge tools present but no current handle | Check plugin enablement and Hook trust, then verify in a new project conversation |
| Missing knowledge or failed binding with a custom directory | Match `ALP_HOME` and any `ALP_CONFIG` for Hooks and MCP; complete the [Codex wiring](#custom-knowledge-directory-in-codex), restart and open a new conversation |
| DSH export is not recognized | Use the `main` source; the v1.0.0 distribution contains only Codex and Antigravity |
| MCP or Hook entry cannot start | Check that the export receipt's interpreter and `runtime_directory` still exist |
| Existing export directory is rejected | Use the explicit upgrade command; exports for different hosts cannot overwrite each other |
| Old runtime after an update | Reinstall copied Antigravity CLI plugins, reload/restart the host and review changed Hooks |

The installer binds the actual Python interpreter and fixed runtime by absolute path. Keep both after export. On PowerShell, if Python is not on PATH, replace `python` with `& "C:\your-python-directory\python.exe"`.

### Package entry and source-only trial

As an alternative to the source script, install the current source as a Python package and export through its package entry. Choose one method:

```powershell
python -B -m pip install .
python -B -m agent_learning.cli install "$learningPlugin" --host codex --hook-mode observe
```

For Antigravity, retain the explicit `--workspace` and select `--host antigravity`. Do not install an export made on another machine; export with that machine's own interpreter and paths.

### Quick try from source

Use the current source obtained in the installation steps above and run these commands from the repository to inspect local status and the browser. `--workspace .` is only a source-repository demonstration; use your own project path for actual integration.

```sh
python -B scripts/learning.py --help
python -B scripts/learning.py --home build/local/demo-data --workspace . status
python -B scripts/learning.py --home build/local/demo-data --workspace . browser --open
```

The first `status` registers the project and creates a separate database with an empty knowledge base. The browser reads existing projects only. All three hosts can use v1.4.40 source or wheel; follow your host's installation steps above. See [work history](#working-observations-file-context-and-progressive-reading), [hybrid retrieval](#semantic-hybrid-retrieval), [the knowledge browser](#knowledge-browser), [paired task evaluation](#real-task-paired-evaluation) or [the complete architecture](#complete-architecture).

## Working observations, file context and progressive reading

**State the main objective first and give edit limits separately.** For example, “Optimize K2 queue scheduling. Do not modify K7.” All hosts keep the full query for shared constraints. A clearly separated edit limit allows a spare fact title for the main topic. Comparisons and dependency investigations retain the full set of identifiers.

For supported numbered stages, the plugin can prioritize the preceding delivery from the same conversation and checkout. It checks that the latest public delivery is complete, relevant and still valid. A later user correction blocks this extra lookup. Follow the history index with `work_memory_read` to verify the source. Form questions and approval choices stay in the original record. Automatic recall can use a self-contained answer or a separate follow-up request.

When Codex resumes a delivered task without a new prompt event, registering a new active task in the parent conversation allows one lookup before a subsequent tool call. A new prompt supersedes the pending lookup. Faults take priority. The lookup uses the existing context budget and does not start an administrator review.

**Find past work before deciding whether it should become published knowledge.** Deterministic indexing is enabled by default for file modifications, tool failures, verification, public work notes and user corrections. Ordinary reads help file relations without a model call for each read. Observations, candidates and published knowledge are separate records; tool success does not establish domain correctness or user acceptance.

### Index, details, visible evidence

| Entry | Response | Boundary |
|---|---|---|
| `work_memory_search` | Title, bounded summary, ID/revision, source state and file relations | Default 3000 JSON body characters; unbound calls query project indices without guessing a conversation |
| `work_memory_read` | Paginated `summary` or `evidence` | MCP needs a verified `context_handle`; continuation keeps `expected_revision`, section and offset |
| Automatic context | Small relevant work or explicit file-target indices | Shares the knowledge budget; exposure does not establish reading, adoption or permission |

Complete invalidation notices, task boundaries and relevant published knowledge have priority. The default total remains **2400 characters**. Work indices use **at most 600 remaining characters and three items** within that total. Codex deduplicates against task, subagent assignment, context epoch and source state, and restores after compaction. Antigravity renders its ephemeral indices again in later invocations.

Automatic retrieval distinguishes disk cleanup from reducing unnecessary data in model inputs. It excludes a match on this basis only when the two purposes clearly conflict. Ambiguous or mixed requests, instructions to preserve originals and specific file identifiers retain the usual matching and source checks. Manual search remains available.

For an intact user request or correction recorded in one segment of up to 80 characters with no linked files, a work card can show the entire summary once with `read_required=false`. Reuse the displayed summary after compaction. A title-only card or a source warning retains the prompt to check details. Display grants no authority and does not count as an explicit read. Use `work_memory_read` when you need the evidence.

Within one active parent task, an unchanged question, project environment and knowledge version let the next turn reuse references from the previous published knowledge search. Each display still checks sources, revisions and revocations. Partial scans are reusable only within the current write version. Compaction triggers a fresh search. Tool failures and delegated tasks retain their own version checks.

Only fully rendered automatic work cards enter the bounded coverage cache. Progress-only updates in a trusted context do not resend exact material with unchanged sources, conditions and file state. The cache does not merge paraphrases; manual pages and existing exposure audits never backfill complete coverage. Actual compaction, task revisions, assignments, host or checkout scope changes require fresh checks, while source-risk notices remain independent. Execution/CAS/file hints retain their original `write_version`, and Antigravity ephemeral contexts do not reuse coverage across invocations.

Working-history and formal-knowledge file notices retain the last displayed file state for the checkout reading the record. Returning to a checkout compares against that checkout’s own observation. First checks, new file-state changes and source risks can still produce notices. A formal-knowledge warning about unverifiable files stays pending for its checkout until displayed. Pending risks evicted from the bounded checkout history appear in a combined recheck notice.

Switching worktrees mid-task can temporarily hide a previously observed write target. Automatic reminders about that file wait until it becomes relevant again. Explicit queries, manual reads, file loss in the active checkout and source risks keep their checks. A shorter single-file notice requires evidence that the same context already received the previous version. Metadata changes alone cannot establish a successful edit.

For an earlier task's unconfirmed write limited to another worktree, a topic match or context compaction alone does not repeat the warning in the main conversation. Naming the file brings back the scope check. Visibility from the current worktree cannot establish whether the original file was deleted. If a file check reaches its budget, the next pass continues with pending records. A scheduling error leaves file observations intact.

In a persistent context, older records that lack a checkout identity can share a warning. If previously surfaced summaries from earlier tasks have unchanged evidence and only a missing checkout identity, the main session groups passive reminders once per checkout. While that receipt is valid, task revisions and compaction do not replay the backlog. Only visible IDs get display receipts. Naming the file or reading a record directly still allows verification. File changes, corrected sources and counterexamples receive separate checks.

After repeated compactions, a fresh write target can replace an already displayed secondary index when the leading match repeats and there is no healthy task handoff. The plugin checks at most 12 recent records from the same conversation, preserves constraints and corrections, and rechecks task ownership, checkout and file state before delivery. The index labels the result as unverified and uses the existing context budget.

When a persistent session recovers only the same fully displayed source reports from the previous context, the plugin labels them as historical, keeps the content, conditions and limitations, and drops repeated match terms. If no work index or candidate competes for space, the remaining budget can include one new write target from this task. An unverifiable latest write never causes an older edit to stand in for it.

Codex Hook input normally has a 2 MiB limit. The fixed `PostToolUse` entry accepts up to 16 MiB for a single inline Base64 image from `view_image`. It replaces the image data with a SHA-256 digest before passing the event to storage. The remaining event must still fit within 2 MiB.

For single-text-block `mcp__codex_app__read_thread` receipts above 2 MiB, the fixed `PostToolUse` entry accepts up to 16 MiB. It keeps a SHA-256 digest of the text, its UTF-8 byte count, the original `isError` flag and the call metadata. The remaining event must fit within 2 MiB. Completion alone cannot verify a claim in another conversation.

Automatic work-history retrieval treats public replies and summaries from other tasks or chats as historical once they reach 30 days. Newly generated summaries also inherit the age of their supporting events. A topic match alone leaves old conclusions out. If a precise identifier or linked file matches and no newer applicable record is available, the request can return at most one pointer for verification. Current task handoffs take priority. Manual search, full reads, user constraints and published knowledge retain their own rules.

Automatic recall filters recognized one-off assignments and branch instructions from earlier tasks. Ask for prior user requirements or read the original record to inspect them. Published and pending reports that only describe test counts or a delivery milestone become verification pointers after 30 days. The cutoff uses the earlier of the revision date and the latest supporting event. Rules, corrections and verified solutions do not expire on age alone.

After compaction, a fully displayed recheck index for one write target can shorten a later metadata change notice for the same record in that persistent context. The notice keeps the change flag and the instruction to verify the file. Missing files, source risks and further compactions trigger fresh checks.

On-demand work-history reads track page completeness separately. After every page of one section has been returned within the same connection, progress-only updates can keep using a short receipt. Use `reread=true` to request presentation again. File, source, task-revision or context-boundary changes require fresh checks. Receipts do not prove model reading or backfill automatic-context coverage. The native DSH short-process tool opens a new connection for each call and currently cannot reuse these read receipts across requests.

After compaction, retrieval prioritizes matches from the current task. Even with one work slot, an unfinished step or constraint in its handoff can outrank a general topic match from another task. Specific errors, linked files, user constraints, corrections and explicit history requests keep their priority. Unsafe queries attempt only handoffs. When the current focus matches the active parent task's full registered goal, recovery also shows that goal if it fits in the remaining budget and is at most 180 characters.

Recovery checks at most 20 handoff candidates against project, checkout, conversation, agent, task revision and assignment, then rechecks completeness and source health. `task_handoff` supplies background without granting permission. Recovery requires an explicit task and adequate space. Ordinary Antigravity ephemeral invocations do not trigger it.

Trusted local CLI queries are available too. Run these from the source directory with your actual project and the returned memory ID/revision:

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" work-search "import error"
python -B scripts/learning.py --workspace "D:\Projects\my-project" work-search --file-path "src/example.py" --max-chars 3000
python -B scripts/learning.py --workspace "D:\Projects\my-project" work-read MEMORY_ID --section summary
python -B scripts/learning.py --workspace "D:\Projects\my-project" work-read MEMORY_ID --section evidence --expected-revision 1 --max-chars 6000
```

For Antigravity add `--host antigravity` before the subcommand and retain the installation's data home. Continue pages with the returned `next_offset` and actual revision. Source and file-state changes remain pending until a later context has room. Evidence is the saved, sanitized visible projection: truncated originals cannot be reconstructed, and internal model reasoning is not read.

### File identity and host timing

File identity includes project, checkout and normalized relative path. Read targets, write targets and other explicit relations are distinct. Structured tool arguments, `apply_patch` file headers and a limited set of single-file read commands are supported; arbitrary shell commands do not establish complete file coverage. Paths respect actual cwd/subdirectories, and directory links cannot expand the workspace boundary.

Codex can supply indices at `PreToolUse` when target arguments are explicit. Antigravity saves targets after fresh tool events and can inject their history in a later `PreInvocation`. These hints carry **`task_affinity=context_only`**: they constrain context retrieval without upgrading an unassigned operation into task execution evidence. Task changes, account changes and native resets invalidate old hints. Injection before the first read is not guaranteed.

Observed file stat/version clues retain uncertainty: **mtime is not a content hash**. Changes since the last exposure are reported, including returns to an earlier observed state. File changes do not directly revoke related general knowledge.

### Defaults and optional AI work summaries

Merge these defaults into your external configuration as needed. Administrators, automatic publication and background scheduling remain off:

```json
{
  "work_memory": {
    "enabled": true,
    "automatic_context": true,
    "max_context_chars": 600,
    "max_items": 3,
    "summary_enabled": false,
    "summary_strategy": "balanced",
    "summary_min_events": 2,
    "summary_max_events": 12
  }
}
```

`automatic_context=false` disables work-index injection while retaining manual queries. AI work summaries require an explicit project/host **Organize conversation summaries** setting (or `summary_enabled=true`) and an enabled [administrator executor](#optional-administrator-executor). Installation alone makes no model call. The default `summary_strategy=balanced` reuses raw public notes and ordinary requests without a new AI-summary window. Actual deltas take priority, with bounded related public context. Explicit `all_windows` retains the previous window policy. Eligible windows start with two new work records by default and contain at most twelve. An explicit task is optional; unbound tools retain their original identity. Accepted or skipped windows locally queue one next window, including a final single record. Calls still follow project limits, global safeguards and runtime limits; remaining work persists when limits are reached. Policy or account changes recheck unstarted windows without automatically retrying unknown calls. Original working records remain searchable before AI organization.

AI summaries are marked `model_reported` and describe visible attempts, results, public notes and unresolved questions. They create no knowledge candidates or governance actions. Published solutions still use the separate review/publication workflow.

### One business project with multiple source checkouts

By default only the current checkout is associated. If a business workspace and its source repositories live in different directories, a local operator can explicitly select up to **eight additional roots**. Use the installation's existing home and configuration, then copy `project_id` and `config_version` from the listing:

```powershell
python -B scripts/learning.py --home "$learningHome" --workspace "$learningProject" workspace-list
python -B scripts/learning.py --home "$learningHome" --workspace "$learningProject" workspace-link "D:\Projects\my-source" --project PROJECT_ID --expected-version CONFIG_VERSION --confirm
```

Keep the installation's `ALP_CONFIG`; add the existing global `--host` for Antigravity or DSH. Reload each host's plugin connection afterward. To unlink, obtain a fresh version with `workspace-list` and replace `workspace-link` with `workspace-unlink`. Existing connections detect changes to this project's root list, restrict themselves to the primary checkout and request a reload.

This extends **future file-metadata associations**. It does not merge another project's knowledge, import old conversations/files or grant execution permissions. Identical relative paths retain distinct checkout identities. Unlinking preserves historical observations and stops checking current files in that directory. Version checks compare size/mtime without reading contents or computing content hashes. Queue details show configured roots and reload status; recovery details show a bounded recent sample of filter counts. Passing a filter does not establish a persisted association or published knowledge.

### Rebuild indices from already saved records

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" work-rebuild --limit 100
```

This explicit, paginated operation rebuilds existing tool/public-message observations and saved administrator work-summary indices in phases. It returns `scanned`, `indexed` and `next_cursor`; pass the cursor unchanged with `--cursor` for the next page. Older event cursors remain compatible. An explicit workspace is required, and old events with unknown checkout identity are skipped. It scans no project files or unselected conversation directories, calls no models and restores no historical permissions. Materials from before installation use the separately invoked historical ingestion below.

## Absorb history from an existing project

Installation receipts offer an optional start/later entry without scanning. Explicitly invoke `$learning-history` or use the local operator CLI. Every historical command requires `--workspace`; reading and processing also require `--confirm`. Worker and administrator MCP interfaces do not expose start/approval tools.

```powershell
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-prepare --confirm
# Replace JOB_ID with the prepare receipt. Default execution archives reported cases without a model.
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-run JOB_ID --confirm
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-status --job-id JOB_ID
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-sources JOB_ID --section pending
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-cases JOB_ID --limit 20
```

For Antigravity or DSH add global `--host antigravity` or `--host dsh` and retain the installation's data home. Project documents, agent summaries, source, configuration and uncommitted text are included. Supported text is read in full and segmented; documents receive priority. Default limits are 2000 files, 2 MiB per file, 32 MiB total and 16384 chunks, shared by extra sources. Credentials, dependencies, builds, caches and plugin copies are excluded; binaries and unknown formats are reported as unparsed. Reading coverage, actual review and publication are separate states.

Select extra sources with repeatable `--conversation-file PATH` and `--artifact-dir DIR`. Standard messages JSON/JSONL and recognized public native records use versioned parsers; unknown structures stay pending. Transcript paths cannot guarantee every old conversation. Internal reasoning/thinking/analysis is excluded. Historical instructions and code are data, not execution authorization.

```powershell
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-prepare --confirm --conversation-file "D:\Exports\history.json" --artifact-dir "D:\Exports\project-artifacts"
# Only with explicit permission to use the configured and authenticated CLI reviewer:
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-run JOB_ID --confirm --allow-review --max-calls 2 --max-seconds 180
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-pause JOB_ID
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-cancel JOB_ID
python -B scripts/learning.py --workspace "D:\Projects\your-project" history-skip
```

Scanning and content deduplication make no model calls. Explicit `--allow-review` admits this bounded run without enabling everyday administrators and remains subject to global usage and concurrency budgets. Codex, Antigravity and DSH support their own CLI reviewer or manual administration. See [model selection](#optional-administrator-executor). Historical jobs have no explicit source conversation: `current` needs one unambiguous active root-model identifier for that project and host. Different models or missing observations stop the review until the user chooses `fixed` or `default`. Use `history-cases JOB_ID` to page through exact case IDs and propose candidates from existing packets. Historical candidates remain pending by default. With tiered publication enabled, `history-run --confirm --allow-review --auto-reference` permits sourced references for this run only, preserving `reported`; it does not authorize the next run.

Enabling the daily administrator, increasing shared limits or running `admin-drain` does not start historical jobs. Current `main` defaults to at most **10 calls/600 seconds** for each explicit historical run; explain that budget before starting or resuming. The `--max-calls 2 --max-seconds 180` example above explicitly selects a smaller budget and remains respected. Users can adjust it; all historical calls remain subject to project admission and global safeguards. Default `first` can use the first valid model already bound to this project, host instance and account epoch; missing observations wait without guessing.

**Historical review enhancements on `main`, absent from the original v1.0.0 distribution:** prioritize project descriptions, agent summaries and handover notes while retaining source order. Primary review includes bounded related material only from the approved archive, preserving the original evidence budget first. Each historical call may return up to **5** independent candidates with their own references, conditions and limitations; yield is not guaranteed. Legacy case review and work summaries keep their existing contracts; stage mode returns independent per-case candidates. Historical evidence stays `reported`; eligible sourced references publish automatically only with this batch's explicit permission.

Archive coverage, primary reviews, untouched units, units awaiting evidence, candidates and publication are counted separately. **Archival completion does not establish review completion or publication.** Material supplied only as a related reference does not count as reviewed, and several candidates from one primary review still count as one review. Manual candidate creation does not fabricate a completed-review receipt. None of these counts prove complete source understanding or problem resolution. Invoke `$learning-review` to inspect full candidates and evidence in the [visual console](#visual-knowledge-review-main), then choose approve-and-publish, reject or defer.

Immutable sanitized source versions, locations and receipts live in the independent data home. Unchanged material reuses archival and valid review receipts. Pausing, cancellation, exhausted budgets, restarts, ordinary continuation and a new budget day do not resume jobs automatically. Explicitly repeat `history-run JOB_ID --confirm --allow-review --max-calls N --max-seconds S` to continue remaining reviews within that run's authorized budget; unchanged material needs no new prepare, while cancelled jobs do. Cancellation does not revoke published knowledge. `history-status`/`history-jobs` report coverage, cases, candidates, calls and publication separately.

`--confirm` expresses an explicit operation choice, not independent human authentication. Unrestricted shell/database access still depends on host and OS permissions. Updating the plugin does not authorize historical reading.

## Current version and compatibility

**Current source version 1.4.106 uses schema 27, internal publication protocol 25 and formal/work/optional semantic indexes 7/3/1.** It records protocol completion, business results, capture acknowledgements, task delivery and phase eligibility separately. The upgrade preserves existing call locks, unknown usage, publication policy and completed receipts. Update and reload shared-database hosts together.

The following entries describe changes and release status at the time of each historical version:

0.16.0 adds automatic knowledge reviewers for both host CLIs, project/host enablement policies, current-model observations and immutable execution plans. Database schema advances to **14** and internal publication protocol to **14**; full-text index **4** and semantic index **1** are unchanged. Model calls and automatic publication remain off by default. Knowledge review does not establish product acceptance. Update and reload every installation sharing the database. Historical sources, published knowledge and conservative usage records remain. Updated source does not imply a new GitHub Release.

0.15.0 adds explicit project-wide historical ingestion, versioned sources and isolated jobs shared by both hosts, with manual or bounded administrator review. Cross-host release notices gain bounded notes, snooze/ignore and delivery-channel deduplication. Database schema advances to **13** and internal publication protocol to **13**; full-text index **4** and semantic index **1** are unchanged. Existing knowledge is preserved. Older runtimes cannot open schema 13; installation backups do not replace external database backups. This source update has not created a downloadable Release; checks only recognize actual GitHub Releases.

0.14.2 fixes installation path checks when the default knowledge home contains its reserved `runtime-releases` directory. Only that direct reserved-child relationship is permitted; source, export and other runtime/data overlaps remain protected. Existing knowledge databases and configuration are preserved. A validated fixed release can be re-exported using its current store or a separate external runtime store. Database schema **12**, full-text index **4**, semantic index **1** and internal publication protocol **12** are unchanged. Four protection regressions were added, bringing the suite to 915 checks. Focused and full 0.14.2 results are below; 0.14.1 results remain historical evidence.

0.14.1 fixes native event deduplication, input conflicts, session resets, fault retries and installation path validation, and stabilizes Windows browser responses to rejected requests. Database schema 12, full-text index 4 and semantic index 1 are unchanged; the internal publication protocol advances to 12. Legacy native conversation receipts require a trusted reset to rebind. This update publishes source on GitHub; downloadable releases remain at 0.13.0.

0.14.0 adds native Antigravity installation and event adaptation while sharing SQLite and knowledge governance. Schema 12 adds host instances, native trajectories, receipts and taskless fault followups. Full-text index 4 and semantic index 1 remain unchanged; the internal publication protocol advances to 11. Migration preserves legacy Codex sessions and knowledge. Older runtimes cannot open schema 12 databases. Use the existing `backup` entry before upgrading when a database backup is needed; installation backups do not back up external knowledge. There are no downloadable 0.14-series release assets yet.

0.13.0 adds explicit upgrades of existing plugin exports and optional background GitHub Release checks, disabled by default. Database schema 11, full-text index 4 and semantic index 1 remain unchanged; the internal publication protocol advances to 10. Upgrades validate historical exports using the same manifest format without executing old code or touching live data directories. Background commands use their bound script entry, preventing a same-named package in the project directory from taking precedence. This public prerelease also includes the 0.12.0 additions below.

0.12.0 added optional local semantic hybrid retrieval, a local read-only knowledge browser and paired task evaluation tools. Database schema stayed at 11 and the full-text index at 4; the optional semantic index is version 1, and the internal publication protocol advanced to 9 at that point. Vectors are derived by project, knowledge revision and model configuration and are disabled by default. Queries never build an index or download a model. Browser and file evaluation entry points do not initialize Runtime or migrate a database. There was no separate 0.12.0 release; these capabilities are included in 0.13.0.

0.11.0 fixes execution scope, tool evidence, account isolation, retrieval and administrator accounting issues identified during integration review. The database advances to schema 11, adding complete redacted business evidence digests within transactions. Digests that cannot be reconstructed from old truncated material remain unknown; events, knowledge IDs and historical receipts are preserved. The full-text index is version 4 and internal publication protocol is version 8. Do not mix old and new runtime files; older runtimes cannot open a version 11 database. Old scope authorizations without frozen path ledgers require approval again through a trusted entry point. Common credential redaction cannot guarantee removal of copies that already exist.

0.11.1 strengthens evidence boundaries when tool names are missing. An operation retains its first explicit name; later missing names remain unknown, while explicitly different names invalidate the operation and its old success sources. Legacy empty name ledgers use only complete historical events as evidence and do not guess truncated names. When an otherwise identical historical callback replay confirms an existing name conflict, one derived observation marked legacy_name_conflict is appended, preserving the original events and advancing source version. Later replays remain idempotent. Database schema, full-text index and internal publication protocol remain at the versions above.

## Project location and entry points

This repository maintains the source and Git history of the integrated eight modules. The display name is `agents-learning`, the Python package is `agent_learning`, and the plugin and CLI are named `agent-learning`.

The development repository contains source code, example configuration, skills and checks. The exported directory and fixed runtime copy generated by `install` are used for installation. The actual knowledge database resides in a separate data directory (see the defaults and overrides below); it is neither copied with the development project nor stored in this repository. Changing the development directory does not automatically switch an existing installation. Export a new runtime copy and have the host review its entry points when updating.

Keep this project's development outputs inside this repository: temporary sources, acceptance fixtures and demo data under `build/local/`, and release packages under `dist/`. Both directories are Git-ignored and excluded from historical ingestion; do not create external development copies for older versions. Installation checks must use isolated source and sibling output directories as specified in [AGENTS.md](AGENTS.md), retaining installer path protections. This convention covers plugin development outputs; users' actual knowledge databases and host installations keep their configured locations.

## Semantic hybrid retrieval

SQLite full-text search works by default without an embedding service. To find related experience expressed with different words, configure an already running local Ollama service and an installed local embedding model:

```json
{"retrieval":{"semantic":{"enabled":true,"provider":"ollama","url":"http://127.0.0.1:11434","model":"embeddinggemma"}}}
```

Merge this into the separate data directory's `config.json`, or select your configuration with `ALP_CONFIG`, retaining existing administrator and task settings. The model name must match an installed local model. The plugin uses [Ollama's `/api/embed` interface](https://docs.ollama.com/api/embed). It never installs a service, downloads a model or calls a text generation model automatically. Only HTTP loopback origins are accepted, without proxies or redirects.

```sh
python -B scripts/learning.py --workspace . semantic-status
python -B scripts/learning.py --workspace . semantic-refresh --limit 100
python -B scripts/learning.py --workspace . search "How did we investigate similar import failures?"
```

`semantic-status` reads index coverage only. `semantic-refresh` explicitly embeds active knowledge, up to 100 entries per invocation and 16 per batch by default. Repeat incremental refresh while `pending` remains. Revisions, revocation and model configuration changes prevent stale vectors from representing new knowledge. If a model is replaced under the same name, use `semantic-refresh --rebuild`, then refresh pending entries.

Queries use RRF to combine bounded lexical and cosine candidates. Match information includes `method`, `semantic_score`, `semantic_rank` and `fusion_method`. Similarity does not prove correctness. Automatic injection retains exact filters, active revision checks, source health and match thresholds. With semantic retrieval enabled, automatic results must cover exact error codes, versions, paths and C++/C# identifiers; provider fallback retains this check. Knowledge cannot issue execution permission. Existing condition and summary budgets apply.

Outages, invalid responses and index changes during a query fall back to full-text search with `retrieval` diagnostics. Transient failures cool down for at least five seconds and can retry at later supported events while notices continue. Queries never refresh the whole index. Vector scanning defaults to at most 2000 entries and 32 candidates. Small corpora are scanned in full; larger corpora use a stable interleaving of historical, lexical and recent candidates, then take the budgeted prefix. Increasing the budget retains previously selected candidates; final ranking may change. An indexed ID-range cursor avoids population-dependent rotation, full counts and deep offsets. Diagnostics include `scan_policy`, `scan_truncated` and a population lower bound rather than an invented exact total. Body/vector processing is bounded; sparse vectors, old revisions and filters can still increase metadata work. This is not full-corpus ANN retrieval: unselected knowledge may not participate in that query. Embeddings add local computation and initial latency; speed improvements require measurement.

## Knowledge browser

Skill entries: `$learning-browser` for read-only viewing; `$learning-review` for candidate approval or administrator settings. Terminal users select the actual project, data directory and host:

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" --home "D:\AgentLearning" --host codex browser --review --open --language en
```

Use `--admin-control` for settings, optionally with `--review`; choose the matching Antigravity/DSH `--host` and `--language zh-CN` for Simplified Chinese. Installed users invoke the fixed installed entry through the skill. Interface dictionaries are bundled offline. [translate.js offline mode](https://translate.zvo.cn/4076.html) can send uncovered dynamic text to translation services, so this version loads no external translation script and sends no knowledge content.

```sh
python -B scripts/learning.py --workspace . browser --open
```

Use existing `--home` / `ALP_HOME` settings and a registered workspace; `--project-id ID` selects an existing project explicitly. The default port is random; `--port N` fixes it. The command prints the local URL and temporary access code. `--open` passes the code in a URL fragment that the page immediately clears; it stays in page memory only. Keep the terminal running and use `Ctrl+C` to stop.

Search knowledge by text, category and state; inspect paginated content and conditions, revisions, revocation, source health, event timelines and administrator work. Browser queries use no embeddings, stay within the selected project and read SQLite snapshots. Content pages retain the selected revision. An empty knowledge base shows an empty view.

The server binds to `127.0.0.1` and validates the access code, Host and Origin. The default page is read-only, with no publication, revocation, task execution or administrator launch actions. It creates no projects, migrates no databases and records no model exposures. Older schemas require an explicit runtime upgrade first. This is a temporary local viewer; cross-device sharing needs a separate synchronization and service design.

On `main`, explicit `browser --review` opens [visual knowledge review](#visual-knowledge-review-main): inspect full candidate content, conditions, limitations, evidence and publication checks; then approve and publish, reject or defer one entry or a fixed selected batch. Actions recheck candidate and source versions and return per-item receipts. Repeated clicks do not republish knowledge. A model-call budget pause does not prevent explicit approval of existing historical candidates; cancellation and invalid identity retain their separate checks. Review starts no model, resumes no historical processing and grants no task execution permission.

Separate `browser --admin-control` enables administrator settings and can accompany review mode. Only the user's Save and enable permits model work; reading the page or changing limits makes no model call. Distinct access codes scope browsing, approval and administration and are not written to the database or logs. See [administrator settings](#optional-administrator-executor) for models, pending work and shared limits.

## Administrator settings loading and recovery (1.1.12)

The administrator page reads basic settings first, then loads queue statistics, review activity, failed-call recovery and archived progress independently. A section that exceeds its query budget no longer hides the settings or other sections. It offers a section retry and labels retained data with its read time. Repeated basic-settings failures back off, then pause automatic refresh after three failures; use **Reload basic settings** to resume. Read retries do not resubmit approvals, enable reviewers or replay model calls.

SQLite query protection remains in place, so a large detail section may still exceed its budget. After upgrading, close the old administrator page and reopen it from the plugin entry to load the updated page and server process.

## Page messages and automatic work records (1.1.11)

- Query limits, unavailable reads and expired page connections use the page's selected Chinese or English language, including after switching languages. Legacy English errors are supported; API status codes and original diagnostics remain available.
- Administrator status refreshes every five seconds. Idle history pages refresh every thirty seconds; active history work keeps five-second refreshes and manual refresh remains immediate. Concurrent reads of the same page are shared and stale responses cannot replace newer pages. Database query limits remain unchanged; fewer repeated reads do not guarantee that every large view stays within budget.
- When a tool completion omits its input, recorded attempts must match its operation, conversation, task, execution epoch, assignment and actor before recovering a missing test/build observation. Explicit or ambiguous inputs are not guessed. Classification records its source; the actual callback still determines the observed result.
- Automatic summary windows prefer complete available public-message segments over their duplicate parent preview. Raw observations remain searchable; missing or truncated segments retain the parent. Formal candidates and automatic publication retain their existing evidence and authorization requirements.

## Startup and retrieval boundary fixes (1.1.10)

First initialization is serialized across processes before setting WAL, with a bounded wait and safe retry. Normal read-only opens take no initialization lock. A malformed disposable receipt can be rebuilt without rebuilding authority records or changing account epochs. TOML multiline examples are not declarations; invalid or deeply nested manifests stay unknown. Version alternatives, ranges and Markdown delimiters are not mistaken for one exact version. Chinese paths, filenames and configuration keys retain their literal identities during term normalization.

## Applicability, bilingual recall and startup efficiency (1.1.9)

- Automatic context checks bounded root manifests and skips clearly incompatible project-version snapshots. Conflicting manifests, missing declarations and version ranges remain unknown. Manual access is preserved; compaction checks applicability again. This is not a complete dependency compatibility check.
- Default full-text retrieval uses a small English/Chinese technical vocabulary shared by knowledge and work-history ranking. It adds no model calls, enables no semantic service and increases no context budgets. Work history prioritizes results, user corrections and explicit constraints, with ordinary previous questions kept as a searchable fallback. It is not general translation or full semantic retrieval.
- An initialized database with matching schema and index state can open through a read-only path, avoiding repeated migration write locks. Upgrades, structural changes and the first registration of a new host still require writes. The disposable receipt grants no authority.
- Administrator usage is recorded locally from existing provider reports, without a separate model-written accounting report. Missing usage remains unknown; reservations are not confirmed charges. Full main-chat tokens can only be recorded when supplied by the host.

## Relevant work-history context (1.1.8)

Prompts remain archived, but automatic context excludes the current prompt and its public-message segments. Text-only work recall checks meaningful query coverage; weak keyword matches remain available through manual search. Explicit file associations, source-change notices and historical reads keep their existing paths. This adds no model calls and leaves work index version1 unchanged.

## Full review windows (1.1.7)

Daily scheduling, direct batches and historical reviews check that the remaining time can cover the full configured `timeout_seconds`, capped by the project `max_run_seconds`. They check again after executor preparation. Insufficient time defers the case with `batch_time_exhausted` / `insufficient_call_window`; an unstarted attempt does not consume call allowance. The finite runner stops this project and a later event can resume it. Batch, scheduler and history allowances must exceed one call timeout plus preparation time; increase the allowance or lower the configured timeout when needed. Existing unknown attempts retain their records and require explicit review before retry.

## Real-task paired evaluation

Evaluation is separate from the live knowledge database. Freeze prompts, datasets and acceptance criteria, fixing model version/parameters, environment and knowledge snapshot before comparing `no_memory` and `with_memory`. Each task requires at least two repeats with seeded alternating execution order.

The repository includes an [executable synthetic example](examples/evaluation/task-spec.synthetic.json):

```sh
python -B -c "from pathlib import Path; Path('build/local/evaluation').mkdir(parents=True, exist_ok=True)"
python -B scripts/learning.py evaluation-protocol --spec examples/evaluation/task-spec.synthetic.json --output build/local/evaluation/protocol.json
python -B scripts/learning.py evaluation-run --protocol build/local/evaluation/protocol.json --adapter examples/evaluation/adapter.synthetic.json --output build/local/evaluation/results.jsonl --timeout-seconds 30
python -B scripts/learning.py evaluation-report --protocol build/local/evaluation/protocol.json --records build/local/evaluation/results.jsonl --output build/local/evaluation/report.json
```

The example uses `python` from PATH; replace adapter `argv[0]` with your actual Python path if needed. It is marked `synthetic_template`, validates the execution chain only, and reports unknown tokens as `null`. Outputs must not already exist.

For real evaluation, provide a `real_protocol` spec and `real_adapter` configuration. `argv` is the explicit command; `argv_path_indices` identifies file arguments resolved relative to the adapter file. `knowledge_snapshot_path` must match the frozen protocol's SHA-256. `evaluation-run` launches the adapter and may incur its model costs. The plugin chooses no model and schedules no evaluations automatically. The adapter prepares the dataset, runs the same prompt and acceptance checks from stdin conditions, and returns observation JSON on stdout. Compatible external JSONL records can also be imported.

Each run receives independent workspace, `ALP_HOME`, `CODEX_HOME` and user/SDK data directories. No-memory receives no snapshot; with-memory gets a private copy. The adapter supplies actual model integration, dataset reset and disabling of other memory sources. Input isolation is not an OS sandbox. Fingerprints check declarations for consistency, not execution authenticity.

Reports include passed/failed/unknown acceptance, total task elapsed time, retrieval p50/p95 and hit observations, plus `worker`, `admin`, `retrieval` and `model_other` usage. Failed and timed-out attempts remain; a zero exit code never implies acceptance. Unknown or partial usage is not zero. Costs require one currency and `scope="all_calls"`; the adapter allocates knowledge-building overhead to administrator usage and costs. Missing pairs, conflicting conditions, synthetic records or missing acceptance/usage disable relevant full-design comparisons. Paired subsets are descriptive. Reports do not infer causation, significance or net savings.

## Local operation

Run these commands from the repository. In the examples, `python` must refer to an actual Python 3.10+ interpreter.

```bash
git clone https://github.com/swenbo1-web/agents-learning.git
cd agents-learning
python scripts/learning.py status
```

To select a project workspace:

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" status
```

The default data directory is `%LOCALAPPDATA%\AgentLearning` on Windows or `~/.local/share/agent-learning` on POSIX. Use `--home PATH` for a separate data directory and `--workspace PATH` to select the project scope.

For custom configuration, copy [config.example.json](config.example.json) and point `ALP_CONFIG` to the JSON file. For example, in PowerShell:

```powershell
Copy-Item -LiteralPath .\config.example.json -Destination .\config.local.json
$env:ALP_CONFIG = (Resolve-Path .\config.local.json).Path
python scripts/learning.py status
```

Configuration and the state database are separate. Do not put API keys in the configuration file; the optional Hindsight adapter reads its key from the configured environment variable.

## Handling a problem manually

These examples record an explicit task and problem without running the project's main workflow:

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" task --conversation demo --goal "Analyze a tool error without modifying the project"
python scripts/learning.py --workspace "D:\Projects\my-project" feedback --conversation demo --summary "The tool error has occurred again and remains unresolved" --category operation
python scripts/learning.py --workspace "D:\Projects\my-project" problems
```

Use the actual returned problem ID in `packet PROBLEM_ID`. The administrator prepares candidate JSON from that packet, then calls `propose FILE`. Candidate fields are:

| Field | Meaning |
|---|---|
| `problem_id`, `problem_revision` | Problem identifier string and integer revision used for review |
| `title`, `content` | Title and body strings |
| `category` | `operation`, `professional`, `project`, `mixed` or `unknown` |
| `applicability`, `limitations` | Strings describing applicable conditions and limitations |
| `evidence_refs` | List of actual event ID strings |
| `validation_level` | `reported` or `tool_success` |
| `metadata` (optional) | Strings for `tool`, `tool_version`, `error_code`, `environment`, `verification`; omit or leave empty when unknown |
| `knowledge_kind` (optional) | `fact`, `solution` or `pattern`; defaults to `solution` |

Use visible raw event IDs in `evidence_refs`. Acceptance of frozen administrator replies and explicit local revalidation also supports exact current-case qualifications. Direct `propose`/candidate writes still require raw IDs; this compatibility never searches for or expands sources.

`reported` means a statement has been recorded, not verified. `tool_success` requires an explicitly completed and successful `PostToolUse` event and can only support that specific tool result. Standard MCP `isError:false` is recorded as `call_completed`, which only means the protocol call completed and cannot by itself support `tool_success`. A zero exit code does not by itself establish a domain root cause, gameplay outcome or user acceptance.

A trusted operator publishes with `publish CANDIDATE_ID` and revokes with `revoke KNOWLEDGE_ID --expected-revision N`. Runtime checks evidence references, source versions and the allowed validation scope; it cannot prove that arbitrary natural language conclusions are correct. Knowledge review and product acceptance are represented separately.

By default, publication creates a new entry. Entries with the same title but different applicable conditions may coexist. Identical content, applicability, limitations, category, kind and evidence level reuse the current entry, while each source candidate, problem revision and evidence reference is persisted. Adding a source does not create a body revision. To update existing knowledge, specify `publish CANDIDATE_ID --knowledge-id KNOWLEDGE_ID --expected-revision N`. A revision mismatch or revoked entry rejects the initial update; the title alone cannot authorize an overwrite. An update identical to another active ID is rejected with a reference to the existing entry.

Each candidate has one publication receipt. A default retry, or an explicit update retried with its original target and compare-and-swap (CAS) arguments, returns the first publication result without rechecking evidence or advancing the revision. `published` in a receipt means a historical publication completed; use `read` to check current availability. An old candidate cannot roll back newer knowledge or revive revoked knowledge. Submit a new candidate to change the target. Migration only reconstructs historical receipts with an explicit matching basis. An indeterminate target remains `legacy_unresolved`, blocking automatic republication until a new candidate is reviewed.

Explicit restoration uses `restore KNOWLEDGE_ID --expected-revision N`. It only restores the latest body revision, checks that at least one complete and valid source exists now, and checks for duplicate active knowledge. `--expected-generation N` is optional. Pending counterexamples or counterexamples closed by revocation additionally require a specific `--reason` and new `--event-ref`: historical sources, the counterexample itself and observations already bound to other knowledge cannot justify restoration. Restoring the same revision reopens its original revoked counterexamples and preserves dismissed/revised ones; it does not claim the counterexamples are resolved. Restoration retains the body revision and returns maturity to candidate.

Publication, revision, source attachment, revocation, restoration and promotion save a unified lifecycle action and state version. Revocation and restoration accept `--request-id`; retries with the same arguments replay the historical result without another state change, while changing arguments under the same request ID is rejected. If omitted, a new ID is generated and returned. `knowledge-actions` lists bounded summaries; `knowledge-action REQUEST_ID` reads reasons, state and receipts. Historical publication receipts remain intact. The recorded actor category does not provide operating system identity authentication.

Use `search QUERY` to query currently published content and `read KNOWLEDGE_ID` to read an entry. Revoked knowledge is no longer returned. The current conversation receives an invalidation notice at the next prompt or covered tool pre-event. This cannot guarantee removal of previously read content from the model's internal context.

MCP `knowledge_search` accepts `filters`, and CLI `search QUERY --filters JSON` supports exact filtering by `category`, `knowledge_kind` and known metadata fields; omit unknown filters. Automatic retrieval can use explicitly specified `knowledge_filters` metadata fields in task scope; allowed tools and execution rules are not treated as retrieval filters. Automatic injection provides at most three summaries, preserving category, entry ID, applicability, evidence level and current source health. If the conditions do not fit, it falls back to an identifier card with `read_required`. Insufficient matches and conflicted, denied or missing sources are not injected automatically.

MCP `knowledge_search` returns previews with a default budget of 6000 JSON body characters. `max_chars` may be 512–20000. It does not expand full content or all evidence, and returns `match`, `summary_only`, `truncated` and `omitted_count`. Cropped applicability or limitations produce `read_required=true`. `knowledge_read` defaults to 12000 characters and accepts 1024–50000. `section=content|applicability|limitations` selects the body, applicable conditions or limitations; the default is content. The selected field is paginated using character `offset`. Subsequent pages must retain the section and pass `next_offset` and the previous page's `revision` as `expected_revision`, preventing concatenation across revisions; the response includes section_length. When the budget permits, applicability and limitations are returned in full; fields listed in fields_truncated can be read separately by section. Source summaries are bounded and omitted sources are marked. These budgets exclude the MCP protocol envelope and its `structuredContent` duplicate, and are not exact token limits. CLI and internal Runtime `search/read` retain full content and evidence interfaces.

Hooks check the output budget against complete applicability and limitations first. If they do not fit, only an identifier card with read_required is provided. Automatic retrieval starts with at most 128 full-text candidates and can refill up to four pages, or 512 full-text candidates, before choosing up to five relevant, healthy items. Optional semantic candidates retain their existing scan limit. Unhealthy records do not monopolize the first page, while genuinely missing or conflicted sources still block automatic injection. Multi-page and scan-limit information appears in recall_diagnostics. This cap does not guarantee discovery of every valid entry further down. Manual retrieval still accepts limit 1–10.

Search and read accept the current `context_handle`. Once the connection is bound, the actual returned cards or body pages are recorded. Unbound queries only read project knowledge and do not guess conversation ownership. Parent and child Agents have separate exposure ledgers. `source_version` and the actual exposure state are returned from the same snapshot, so changes after the read cannot be recorded as already notified.

Short replies such as “continue” reuse the query. If task, knowledge, source versions and budget are unchanged, the query plan is reused without another search. Scoring uses the final 8000 characters, while a separate identity check scans up to 65536 original characters. Continuations retain bounded original input and the overflow boundary; cache signatures fingerprint cropped input. Source changes invalidate automatic results, and new publications invalidate negative results. Exhausted scans are not cached as complete absence. Cards that do not fit can be delivered later. Compaction searches the current effective question rather than restoring knowledge merely because it was displayed earlier. The current set retains the latest 32 items; a separate ledger tracks historical exposure. Task or account changes reset current retrieval while preserving invalidation tracking and shared project knowledge.

Content, `sources` and `evidence` are read from the same SQLite snapshot. `source_health` may be `valid`, `conflicted`, `denied` or `missing`. `current_tool_success` means the current references still contain a trusted tool success observation; `problem_changed` separately indicates new evidence in a source problem. Historical `validation_level` is not rewritten when callbacks change. Conflicts require administrator review; storage does not automatically revoke domain conclusions.

The full-text projection contains only active knowledge. It supports C++, C#, C, R, Chinese characters and bigrams, and searches limitations. Technical identifiers retain whole tokens and components; Windows paths use normalized slashes. Scoring uses at most 128 useful tokens, preferring Chinese bigrams and suppressing common request modifiers. If the scan or 128-identifier limit cannot represent the full query identity, only manual recall remains; cropped long prose without identifiers also disables automatic injection. Exceptional queries include bounded query_diagnostics, without adding those fields to ordinary queries. FTS ranking prioritizes coverage and each token's highest field weight; ID breaks ties. match reports score, coverage, up to 12 matching terms and automatic eligibility. Scores are not probabilities. Single-character queries remain available manually without automatic injection. Ranking does not use other projects' or historical term frequencies.

The cache stores only ID/revision pairs. Each read checks active state, filters and token intersection; the returned generation, content and sources belong to the same snapshot. Each project's own generation invalidates its old cache without clearing other projects; the global cache holds at most 256 entries. Cache and counter writes happen after the read snapshot. If a derived write is locked, it may be skipped without blocking a completed query. Hook retrieval holds no write lock. Final state submission rechecks host identity, task/assignment, context version, active revision and source version.

Source states for all exposed knowledge are tracked in a versioned ledger. Problem revisions, evidence relationships, operation conflicts/denials and added sources advance affected knowledge source versions in the same transaction. Each Hook processes at most 16 revocations and 16 source changes. State advances only after a complete notification fits in the output; insufficient budget or excess items defer delivery to later events. The eight recent states are a compatibility summary only. Program output does not prove the model read it or remove old content from the model's internal context.

Actual tool failures register follow-up retrieval bound to the task contract and host version. Each task contract, Agent and host version processes at most three different error signatures. Duplicate callbacks, the plugin's own tools and failures without a verifiable task do not trigger it. Local retrieval occurs at the next continuation, restoration or tool pre-event. A normal new prompt prioritizes the current question and leaves old failures for later events. When the budget is insufficient, bounded references are cached for later delivery without another search. Late failures from an old task do not enter a new task, and child Agents use their fixed assignment. Follow-up retrieval does not call an administrator model or add execution permission.

## Storage maintenance on demand

**Correct an inaccurate capture.** Expand the event timeline in the local review interface, choose **Mark event as erroneous**, and confirm with a reason. The timeline updates related entries on the current page. A trusted local terminal can also run `event-invalidate EVENT_ID --reason "reason" --confirm` with an explicit `--workspace`. Both entry points require the current database schema. Invalidation keeps the local original and a correction receipt and rechecks affected retrieval, context and review sources. Actual failures and recoveries remain evidence. New project evidence archives preserve invalidation status and traceable links while masking affected event and derived text. Full originals remain available in the local audit and full database backups.

Older project archives still verify and restore locally. Re-export from the original project when the sharing check detects material linked to an invalidated event. Repeated text without a source link needs manual review.

Use these commands only for migration, diagnosis or manual maintenance, rather than in every task:

```powershell
python -B scripts/learning.py doctor
python -B scripts/learning.py backup "D:\Backups\agent-learning-2026-10-12.sqlite3"
python -B scripts/learning.py rebuild-index
```

These commands maintain the default data directory used in the quick install. If your installation uses a custom directory, pass that same `--home PATH`; do not choose a new directory just for maintenance.

`doctor` checks the database and publication/source/index relationships and reports anomaly counts. `backup` uses SQLite online backup and requires a new destination file. `rebuild-index` reconstructs the projection from active content and clears the cache within a write transaction. The index can be rebuilt; content, history, receipts and sources are authoritative data, and index rebuilding cannot repair missing original evidence. Before opening an old database, use its original runtime for an online backup if needed. The plugin does not automatically overwrite databases or restore backups.

**Check knowledge quality** with the same `--home` or `ALP_HOME` as your installation. These commands only read existing records. They make no model requests.

```powershell
$report = python -B scripts/learning.py quality-report --all-projects | ConvertFrom-Json
$report.page_summary | ConvertTo-Json -Depth 5
python -B scripts/learning.py --workspace "D:\Projects\your-project" quality-report
```

Inspect up to 50 registered projects per page, one snapshot per project. Pass `--after` with the returned `next_after` value to continue. Check `partial`, `unavailable`, and `truncated` before drawing conclusions. Event payload bytes do not measure reclaimable disk space.

- Check `page_summary.review_priority` for totals and each project's `review_priority.examples` for specific revisions. Review source risks, version changes and incomplete checks first. Then look at weaker evidence with reported adoption or displays across at least two tasks, and historical references that were displayed. The report checks up to 4,096 receipts per kind over 30 days for active revisions and counts each conversation, host epoch and task combination once. Display alone cannot establish adoption. Recommendations neither invoke a model nor change knowledge.
- For similarly relevant results, automatic recall favors current material and includes at most one index entry for formal knowledge limited to an earlier phase. Manual search can still return multiple entries. Conflict checks also cover work history with the same source and content. Changes to a previously displayed source or file can still prompt a fresh check.
- Short Chinese questions can also match a verified fix through a familiar description of the fault. For example, “异步发出的通知顺序不对” can find “异步通知投递乱序”. This fallback checks the product, affected object, an independent clue and current evidence of tool success. Ambiguous alternatives remain available for manual search. Matching runs locally without a model call.
- For fixes with a named product and fault, local rules check which operation is actually failing. For example, “上传合同正常，保存表单超时” reports a timeout while saving the form. The upload fix should stay out of the prompt. A recurrence or a question about a specific troubleshooting step can still qualify. Manual search remains available.
- For short Chinese reports, name the product, action and result. “清册导入完之后的顺序总是不对” can match “导入清册顺序错误” for the same product when current tool evidence supports the fix. The matcher keeps imports separate from exports and applications separate from withdrawals. Translating an error label or designing its icon does not by itself call for a fix.
- Review `formal.examples` for source changes, withdrawn evidence and unresolved counterexamples. Check `candidates.problem_examples` for changed versions and `candidates.evidence_examples` for feedback, conflicts and unresolved failures. The count in `candidates.with_findings` includes each candidate once. Use `--examples 100` to increase the default of five examples per list.
- Each project checks up to 512 active revisions and 256 work memories in ID order, source versions for all pending candidates, and citations for the 512 most recent ones. Use `--deep-work` to raise the work memory limit to 20,000 per project. The report keeps completed checks when the work memory deadline expires. Matching passages under different titles deserve comparison. A reported fact, historical scope, or missing adoption receipt alone cannot justify deletion.
- Check `page_summary.context.repeats_by_kind` and `repeat_chars_by_kind` for counts and character totals by card type. Each project's `context.repeat_examples` uses the latest 512 retained outputs in the past 30 days. Only matching items, versions and text in the same persistent context count as repeats. Identical cards may still reflect a file change.
- `context.file_updates_by_evidence` separates comparable file metadata (`verified_metadata`), missing checkout identity (`identity_missing`), verified visible metadata with unresolved legacy paths elsewhere (`identity_missing_with_metadata`), files entirely outside the current scope (`outside_workspace`), other unverified files (`unverified`) and insufficient records (`unknown`). Persistent main sessions keep display receipts for up to four recent checkouts per missing-identity warning. Switching back or reporting progress does not repeat the warning. Compaction or a revised task can restore it. An earlier task's unconfirmed write waits for a relevant file request after its first warning. A new gap after recovery, changes to other files and new source risks remain visible.
- `tool_receipts.by_status` samples the project's latest 512 retained Pre callbacks, selects those from the last 30 days and counts each operation once. `awaiting_post` is pending, `missing_post_unknown` has closed without a Post, `post_unknown` has a Post with no known outcome and `running` has reported background execution. Late callbacks update the original operation's classification. `call_completed` only confirms completion. Unknown outcomes cannot verify success. Check `truncated` for limited samples and `available=false` for an unavailable sampling index.
- Use `context.file_update_repeats_by_state` for repeated file notices. Matching visible checkout, path, size and modification time produce `same`. Different metadata produces `changed`. Older records or missing verification on either side produce `unknown`. See `file_update_repeat_chars_by_state` for character totals. Only a fingerprint is added to diagnostics. It cannot prove identical file content. Trimming a card leaves omitted paths pending. Older summaries that share the same verified change to one file in a delivery can share a notice while retaining their individual IDs. Only visible metadata counts for comparison. Unverified paths remain unknown. New changes, restorations and source risks remain eligible.
- Within a single output, up to four file-operation records can share a warning about unavailable files when the checkout, full path set, observed states and evidence level agree. Only displayed sources and paths receive receipts. Restorations and independent source risks still prompt a fresh check.
- `awaiting_stop` separates current and historical epochs. For Codex handoffs without a new user prompt, the matching parent task update, both tool receipts, version transition and complete Stop must agree. Reusing a child preserves its original assignment. A stale assignment appears on explicit session inspection.

**Did the commands in a turn succeed?** Start with `tool_receipts` in `quality-report`. The `post_unknown_by_tool` counts group uncertain Post results by Bash, apply_patch, view_image and other tools. The `intervals` section counts pending and paired callbacks separately at 60 seconds or longer, with maxima for both groups. This threshold is for reporting only. The interval includes scheduling and delivery.

A Codex [Hook](https://learn.chatgpt.com/docs/hooks) may receive only command output. Even text saying `Exit code: 0` stays `unknown`. When space permits, review packets label these Bash results `text_only_no_exit_status`. For a read-only check, run the following from the repository root with the thread's actual worktree, native thread and turn IDs and a trusted Codex binary. Keep your existing `--home` if you use a custom data directory.

```powershell
$codex = (Get-Command codex.exe -CommandType Application | Select-Object -First 1).Source
python -B scripts/learning.py --workspace "D:\Projects\your-project" codex-command-report --conversation "<thread-id>" --turn-id "<turn-id>" --codex-cli "$codex"
```

- Only this explicit diagnostic starts a local [Codex App Server](https://learn.chatgpt.com/docs/app-server). It checks root Bash operations against the default plugin instance’s session epoch, project and selected turn. It matches operation IDs from the last 2,048 conversation events against up to 512 host items. This requires `thread/items/list`. It requests items from one turn, never resumes a chat, reruns commands or calls a model, and saves no command or output text to the report or knowledge base.
- `resolved_post_unknown` counts text receipts with consistent terminal status and integer exit code. `native_terminal_without_post` separates pending and closed-without-Post operations with native terminal results. `long_intervals` lists host duration and callback interval separately in milliseconds. `later_same_command_successes` counts non-overlapping repeats with matching task version, execution epoch, directory and input. A later successful exit cannot prove a fix.
- `without_native_by_hook` groups plugin operations lacking a matching command by receipt status. For `missing_post_unknown`, check whether the host declined execution. Do not retry automatically. `unmatched_native_by_cwd` groups commands lacking a matching operation by whether their directory is inside the thread workspace, outside it, or unknown. This uses path text only and never accesses those directories. Another worktree can belong to the same project, so a different directory alone cannot establish a missed callback.
- `native_failure_examples` lists operation fingerprints, exit codes and durations for up to 10 failed commands. `disagreements` counts opposing terminal results. Check partial coverage, unmatched items or uncertain results at the source. This report never synthesizes receipts, modifies outcomes or upgrades evidence.

**When a Codex Hook reports a busy database**, check the stage first. With `runtime_unavailable` and `handle_hook/database_busy`, event persistence and policy checks could not be confirmed. Check the host's tool receipt before repeating an operation with side effects. With `event_recorded` and `context/database_busy` at `SessionStart`, `UserPromptSubmit` or `PreToolUse`, the event was saved and unverified context was withheld. Enforce mode still denies the tool call.

On all three hosts, an ordinary live callback shares one SQLite write-lock window of about 4.5 seconds. Event registration and receipts use only the time left in that window. Uncontended writes proceed immediately. Interrupt callbacks keep their shorter wait, and DSH capture replay gets 0.7 seconds. A busy timeout never reruns the tool.

For pinned Codex hooks in observe mode, `receipt_staged` means the main writer timed out and the plugin saved receipt metadata in `hook-receipts.sqlite3` under the data directory. This requires a bound conversation and a tool operation ID. The journal stores tool names, timestamps and matching digests. It excludes commands, input and result bodies, and context handles. Later callbacks for the same conversation and agent check up to eight records at a time. Task versions, installation, checkout and account boundaries must still match. The journal holds up to 512 rows per data directory. Entries expire after 24 hours and are acknowledged only after the main commit. Restored receipts have unknown outcomes. Only actual results can establish success. Enforce mode keeps its original denial policy.

Tool receipts wait up to 0.5 seconds for the journal lock. When the main writer times out during a verified root interrupt, the plugin attempts to stage it without waiting for the journal lock. `interrupt_staged` means **the pause is still unconfirmed**. A subsequent root callback can pause the original task only if the task version, turn, latest activity, installation, checkout and account boundaries still match. With a valid root turn ID, recovery and duplicate native interrupts take effect only once. If you see `Interrupt/handle_hook/database_busy`, check `session_context` before continuing.

When Codex replaces a task and the `task_update` Post callback is missing, the plugin checks the unique input, previous task version, committed replacement and subsequent tool activity in the same turn. A match yields `missing_post_unknown`. Late native results still belong to the original task. A committed task change alone cannot establish tool success.

Two sections of `quality-report` help diagnose interruptions.

- `codex_writer` shows the project's journal row count (`null` when unavailable) and cumulative slow-write counts and milliseconds in observe mode. Lock waits and in-transaction work before commit are measured separately for samples of at least 100 ms. `by_hook` lists hook types with slow samples. Older, unclassified samples remain in `lifetime`, so the groups may add up to less than the lifetime totals. `receipt_recovered` counts recovered tool receipts and `interrupt_recovered` counts recovered interrupts.
- `task_continuity` checks up to 128 tasks in conversation order. It highlights active tasks with activity in the past 30 days and at least 15 minutes of silence when the last 32 events show root activity with no subsequent Stop or Interrupt. Late results and work summaries alone cannot trigger a hint. Check the host and background tools first. If interrupted, read the latest task through `session_context` in the original conversation. When needed, use `task_update` to explicitly pause or resume with the current task ID and write version. Inspection never closes, resumes or reruns a task.

During upgrades, `release_changed` means the old hook and the current project installation passed separate checks but reference different releases. Review the updated hooks and reload the project connection. The old entry does not execute the replacement or capture this event. For `release_unverified`, check installation receipts and file integrity.

The shared tool event handler for all three hosts sanitizes input and output before acquiring the SQLite writer lock. Event storage, work history and fault summaries reuse that result only within the callback. Fault summaries mask labeled session handles before clipping. The transaction still checks the session, execution decision and operation conflicts together with the evidence write. A long write by another process can still cause a busy response.

Plain-text requests, replies and segments retain their checkout and source identities without resolving linked file roots for every segment. When Codex tool arguments specify neither a file target nor a working directory, the transaction can reuse that callback's empty file probe. Requests with paths still require a current root check. Tool receipts without arguments can recover file links from the matching operation and task.

**Recover one historical delivery** with `python -B scripts/learning.py --workspace "D:\Projects\your-project" phase-recovery-plan`. The read-only preview covers up to 32 recent waiting stages in the current epoch. Narrow it with `--conversation ID` or `--phase-id ID`. For one approved, eligible entry use `phase-recovery-apply --phase-id ID --plan-id PLAN --confirm` in the same workspace. This rechecks the proof, associates the original Stop and seals the stage. Subsequent scheduled review can consume model quota under your existing policy.

Use an absolute workspace path to inspect a registered project. Retain the installation's `--home` or `ALP_HOME` value for a custom data directory.

```powershell
$learningProject = "D:\Projects\your-project"
python -B scripts/learning.py --workspace "$learningProject" storage-status --days 7 --tool-sample 800
python -B scripts/learning.py --workspace "$learningProject" storage-cleanup-plan --retain-days 30
```

`--host` selects the workspace binding rules. The report covers the selected project's records across hosts and shows shared file sizes for the whole database. `storage-status` reports logical bytes for the project and the event payload retained from the selected time window. The duplicate-input sample counts bytes that could be reused across paired events in the same project, conversation, and operation. Use `--tool-sample 0` to skip it.

`storage-cleanup-plan` previews file diagnostic observations outside the retention period and the recent windows used by diagnostic views. Each view keeps its latest 101 observations and ties at that boundary. Events pending repair are protected. The counts and reason text bytes describe candidates. Filesystem space savings require separate verification. Both commands read an existing database. A limited query gives a `partial` report with the affected metric marked `unavailable`.

Delivery fingerprints, context output metadata and file notice records each keep the latest 256 entries per project, conversation and agent. When the per-conversation index is first installed, the plugin replaces the redundant index only if its definition matches the previous release exactly. SQLite can reuse the freed pages without shrinking the file immediately. This maintenance preserves knowledge, original events and review records.

**Archive before cleanup.** Pass the preview's `retain_days`, `cutoff`, and `diagnostics.work_file_observations.plan_id` to approve the exact batch. Cleanup verifies the compressed archive, checks the plan again, then removes that batch of diagnostic observations. `storage-cleanup-restore` recovers the batch from its original archive. Preview again before approving a subsequent batch. Archived observations retain their identity during old hook replays.

```powershell
$plan = python -B scripts/learning.py --workspace "$learningProject" storage-cleanup-plan --retain-days 30 | ConvertFrom-Json
$batch = $plan.diagnostics.work_file_observations
python -B scripts/learning.py --workspace "$learningProject" storage-cleanup-apply "D:\backups\project-diagnostics.json.gz" --retain-days $plan.retain_days --cutoff $plan.cutoff --plan-id $batch.plan_id --confirm
python -B scripts/learning.py --workspace "$learningProject" storage-cleanup-restore "D:\backups\project-diagnostics.json.gz" --confirm
```

**Shared snapshots and project evidence archives.** `backup --compressed` pins a read snapshot while other connections can continue to commit. It creates a new `.gz` or `.xz` file and returns the SHA-256 of the original database. `storage-backup-unpack` can verify that hash and recover to a new offline `.sqlite3`. `storage-project-export` exports evidence for the selected project with a project identity, row counts, original event ordering, and verification metadata. Use `storage-project-verify` for verification and `storage-project-restore` for a standalone evidence database. Restore to a new path with no SQLite sidecar files (`-wal`, `-shm`, `-journal`). Host authorization, session credentials, and runtime leases are established separately.

Compressed backups, project exports and cleanup archives default to gzip. Use a destination ending in `.xz` to select XZ. Reading and writing XZ require Python with `lzma` support. XZ can reduce archive size at the cost of slower compression. The live SQLite database keeps its original size. Use `.gz` for compatibility with earlier releases.

```powershell
python -B scripts/learning.py --workspace "$learningProject" storage-project-export "D:\backups\project-evidence.gz"
python -B scripts/learning.py storage-project-restore "D:\backups\project-evidence.gz" "D:\backups\project-evidence.sqlite3"
```

New project archives preserve candidate counterexamples with their candidate ID, reference version, linked case, and resolution state. Existing v1 archives can still be verified and restored locally. Export the original project again when you need these links.

Tool output and work records mask identifiable session handles before clipping. Export also checks handles registered to the source project and masks values shaped like full handles in old clipped excerpts. Re-export older archives from the source project before sharing when possible, since archive verification cannot identify arbitrary unlabeled text without provenance.

**Optional cloud backup.** Use a locally installed `age` and the recipient's public key with `storage-project-seal`. Store the encrypted result in private storage. For a single transfer, set `ALP_STORAGE_UPLOAD_URL` to an authorized HTTPS PUT URL, then run `storage-project-upload SOURCE DEST --recipient PUBLIC_KEY --confirm`. Sealing checks sensitive tool callbacks and identifiable session handles in archived text for redaction. Re-export older archives that still contain those fields. If the upload outcome is unknown, the encrypted local file is available for reconciliation. After retrieving it, `storage-project-unseal SOURCE DEST --identity KEY_FILE` verifies the decrypted project archive before restoration.

If published knowledge produces a counterexample, link `knowledge_id` in `case_feedback` to create a review problem. Feedback alone does not revoke knowledge.

For a genuinely new task in the same conversation, use `task --new-task` or `task_update(new_task=true)`. MCP updates to an existing task must pass `expected_task_id` and `expected_write_version`. Comparing only `expected_revision` cannot protect state updates or a reused revision in a new task, so the older single-field update is no longer accepted. Explicit local CLI operations may omit concurrency conditions, but conditions, when supplied, must be paired. Only goal or scope changes advance `revision`; each actual status, goal or execution boundary change advances `write_version`. Receipts are read in the same transaction.

Omitting `status` preserves it. Resuming paused, cancelled or delivered tasks requires explicit `resume=true` or `--resume` and does not restore expired execution permission. Parent Agent `case_feedback` passes both `expected_task_id` and `expected_task_revision` to prevent feedback from before compaction entering a new task. Child feedback uses its fixed assignment. Contract snapshots and event-time state are stored separately; later delivery does not rewrite earlier cases or make the administrator repeat prechecks on unchanged material.

Historical cases are reviewed against their own task snapshots; a later task does not authorize past execution. MCP and Hooks share project identity: repository subdirectories use the repository root, and ordinary subdirectories of registered workspaces use that workspace. Crossing into another project produces an identity conflict. Configure `project_aliases` explicitly to share knowledge across directories; different repositories are not merged automatically.

After the worker Agent marks an explicit task as `delivered`, the next `Stop` records its delivery result against that delivered `write_version`, with bounded tool results and their corresponding pre-events. Duplicate Stop events in the same delivery round do not recapture it. Resuming explicitly and delivering again appends to the existing case for that contract while preserving the first result. Old delivery rounds are migrated only when both Stop and historical state provide explicit evidence. This records reported delivery, not proof of domain conclusions or user acceptance. Set `capture_deliveries=false` to disable collection. Domain problems can still be supplemented through short `case_feedback`, without retrospective documents.

## Case collection and evidence

Tool results are checked for explicit failure before success, protocol completion or running state. A zero exit code or session ID cannot override a failure marker. If pre/post callbacks or multiple callbacks for an operation explicitly provide different inputs or tool names, the operation is marked conflicted. New evidence is retained and old success sources invalidated even if responses match. An initially missing name cannot permanently bypass name comparison; later missing names do not create a name conflict. The name ledger retains the first explicit value. Identical callbacks remain idempotent. Old records are confirmed as replay only when complete content can be compared. Full redacted input signatures and business evidence digests are stored separately; truncated historical inputs or names are not guessed. Event budgets prioritize exit codes, failure markers, error codes and conflict data, retaining the beginning and end of other logs and marking truncation.

Potential recovery requires the same identity, task and host version, plus the same explicit resource or same nonempty command. Merely sharing a working directory or running an unrelated pwd does not constitute recovery. Historical recovery records that are conflicted, denied or lack current success evidence remain recorded, but cannot hide later relevant success. Potential recovery does not mean a confirmed fix or user acceptance.

Failure cases link the operation's pre-event and result and preserve its actual command. Potential later success is restricted by task, Agent, assignment and host epoch, and compares known action targets. A repair command may differ, but explicitly different files or resources are not automatically linked. Real new evidence may be added after a case has been reviewed. `problem_events.role` distinguishes observation, attempt, failure, conflict, potential_recovery, delivery and feedback. `status` represents governance state; `resolution_status` is open or recovery_observed, and the latter does not mean repair validation passed. Problems with a deterministic summary identity are grouped; semantic clustering remains an administrator judgment.

`case_feedback` and CLI `feedback --idempotency-key KEY` support persistent receipts. Retry the same request with its original key and arguments to receive the first result without increasing event count or case version. Different arguments with the same key are rejected. Use a new key for a different actual occurrence. Omitting a key preserves older entry point compatibility but does not guarantee retry deduplication. Receipts are isolated by project, conversation, Agent and host version.

Knowledge counterexamples pass `knowledge_id`, `knowledge_revision` and `feedback_kind=counterexample`, referencing an actual revision in this project. Older requests without a revision bind to the current active revision and return it explicitly; revoked or historical revisions should be referenced explicitly. Counterexamples are linked independently to the knowledge revision and advance its source change version. `pending_counterexample_count` and `feedback_status=pending_counterexample` appear in knowledge responses and subsequent Hook notices. A reviewed case, a generated candidate, publication of other knowledge or attachment of an equivalent source does not clear a counterexample. Resolution requires trusted governance to update or revoke the exact revision, or explicitly dismiss the counterexample using additional real evidence. New evidence reopens it.

## Task scope and execution protection

Known `scope` fields are type-checked. Additional project fields may be stored but do not grant permission:

| Field | Type and meaning |
|---|---|
| `mode` | `analysis`, `read_only`, `implementation`, `execute` |
| `allowed_tools`, `allowed_paths`, `allowed_actions` | String arrays; actions are `read/write/execute/network`; an explicit empty array permits none |
| `budget` | `{remaining: nonnegative number or null, unit: optional string}`; 0 blocks execution, null means unknown |
| `stop_conditions`, `verification` | String arrays storing stop conditions and acceptance requirements; arbitrary natural language conditions are not automatically interpreted |

Protection mode requires a trusted operator or host to issue rules first; a worker Agent cannot authorize itself by updating its task. The operator saves rules as JSON and uses the actual ID and write_version from the current task receipt:

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" execution-approve --conversation demo --expected-task-id "ACTUAL_TASK_ID" --expected-write-version 1 --rules "D:\Policies\read-only.json"
```

Example rules (tool names and argument fields must match the actual host contract):

```json
{
  "mode": "read_only",
  "allowed_tools": ["Read"],
  "tool_rules": {"Read": {"action": "read", "path_fields": ["file_path"]}},
  "allowed_paths": ["Docs"],
  "budget": {"remaining": null}
}
```

Approval freezes the workspace and authorized resource roots. Tool resources resolve relative to the actual cwd, then are intersected with the frozen roots, task scope and assignment scope. Missing fields, out-of-scope resources, `..` or symbolic link escapes are rejected. Bounded structural checks cannot prove all side effects of arbitrary tools. Arbitrary Shell is rejected in read-only mode; permission is not guessed by parsing commands. Actions such as UE/PIE/training in FPS projects require a project adapter and are not hardcoded in this general plugin.

A new user message invalidates the old execution turn. Exact matches of “继续 / 继续吧 / 接着 / continue / go on” retain the existing scope without expanding permission and require no extra model classifier. Duplicate messages with the same turn_id do not invalidate twice. `Interrupt` pauses rather than cancels the parent task. Clearing context also pauses it, while compaction restoration retains the current version. Task corrections, rule replacement and account changes invalidate old permissions; a worker Agent cannot bypass this by restoring state. For other new messages, protection mode conservatively requires renewed confirmation through the trusted entry point. Automatic wiring needs a host adapter; CLI is the currently available manual entry point.

`PreToolUse` records authorization decisions and `PostToolUse` records observed results separately. Completion after a denial or contradictory terminal states for one operation are marked conflict and cannot become `tool_success`. This handles anomalous callbacks and does not claim the live host has emitted them. Explicit Pre bindings retain late results; results without Pre or assignment remain unassigned to a task. The plugin cannot recall an external command that has already started and does not provide a complete execution lease. The balance only consumes snapshots supplied by module eight or the host; atomic charging and dynamic monetary budgets are not implemented.

Trusted approval also freezes actual path roots in rules, the task and existing assignment scopes. Checks intersect these roots so later directory link redirection cannot expand permission. A child task with the same approved scope inherits its parent's frozen roots. Other child scopes lacking a frozen basis, and old policies, require approval again. User rules and task fields cannot issue the internal frozen ledger.

## Optional administrator executor

**If a Codex update removes a pinned launcher**, check the project, model and enabled state with `admin-status`. To remove the pin for this project, use the installed `--home`, `--workspace` and `--host codex` with `admin-configure --enabled on --codex-host`. This enables reviews and restores the standard `codex` command while keeping the model mode and budgets. Use `--enabled off` to keep reviews disabled. Configuration starts no model call. Normal scheduling can consume quota once enabled. Custom commands are never replaced automatically.

**Codex ChatGPT HTTP preset (1.1.6):** If you are signed in with ChatGPT but the isolated reviewer's default connection times out, explicitly run `admin-configure --enabled on --codex-http` for the selected project, using the installed `--home`, `--workspace` and `--host codex`. This changes only that project's reviewer command and starts no model. Model policy, budgets, disabled tools and unknown-call protection remain in force. The preset uses a fixed first-party OpenAI HTTP endpoint and CLI-managed authentication; it copies no tokens or unrelated host settings. It is not intended for custom gateways or API-key routes and cannot resolve every timeout. To restore the default command, use the existing `--command-file` option with `["codex"]`.

**Off by default; users enable it themselves.** The administrator reviews knowledge sources, conditions and candidates. It does not run project tasks or perform product acceptance. Reviews run in separate processes: Codex/Antigravity use their platform CLI; DSH uses a restricted platform SDK entry point. No permanent administrator conversation is required. Manual review can still use a separate administrator MCP interface.

On `main`, invoke `$learning-review` for administrator settings, or run:

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex browser --admin-control --open --language en
```

Retain the installation's `--home` and select the actual Antigravity or DSH `--host` as needed. Opening the page makes no model call. The user chooses settings and clicks Save and enable to permit daily work for that project/host. Add `--review` to include candidate approval; those decisions remain separate. Settings persist across reopening. Disabling through the page prevents new calls while retaining the current call's result handling. Model changes wait for in-flight review to complete.

The CLI can also explicitly configure the administrator. `--provider host` selects that host's review entry point. The first configuration defaults to **`first`**; subsequent omitted routing arguments preserve the chosen model and command:

```powershell
# Codex
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex admin-configure --enabled on --provider host --model-mode first
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex admin-status
# Antigravity
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host antigravity admin-configure --enabled on --provider host --model-mode first
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host antigravity admin-status
# DSH (main source)
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host dsh admin-configure --enabled on --provider host --model-mode first
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host dsh admin-status
```

`admin-status` makes no model call. It reports the effective policy, readiness, waiting reason and recent calls. Add `--conversation "NATIVE_CONVERSATION_ID"` to check a specific root conversation. Retain the installation's custom `--home PATH` and any corresponding `--host-instance`. To disable reviews, change `--enabled on` to `off` in the configuration command.

**Antigravity review requires the independent `agy` CLI.** A working App or IDE conversation does not establish that this executable is installed; `agentapi` manages native conversations and does not provide the restricted initialization and structured review protocol. Follow the [official installation guide](https://antigravity.google/docs/getting-started?tab=cli). On Windows, the default command checks PATH before the official `%LOCALAPPDATA%\agy\bin\agy.exe`; explicit paths or arguments are not replaced. Status separates launcher availability, cached protocol checks and unverified authentication/model support. Refreshing never starts a probe or model. Unknown remains unknown, and platform authentication is CLI-managed; the plugin does not sign in or silently change models.

| Model mode | Selection | When unavailable |
|---|---|---|
| `first` (new default) | Atomically pins the first valid root-model observation in this project, host instance and account epoch; later conversations retain it | Wait for a valid observation; an account change requires the new epoch's observation, without guessing |
| `current` | Codex Hook `model`, Antigravity `modelName` or DSH `requestContext/model`, from root observations in the same project, host, instance and epoch | Missing observations, ambiguity or a provider from another host prevent the call; no guessed fallback |
| `fixed` | Explicit `--model MODEL_ID` | A model unavailable on that platform fails without silent substitution |
| `default` | The independent CLI's default selection; DSH uses the SDK's explicitly saved default provider/model | It need not match the desktop selection; Codex review skips user config, and DSH refuses calls without a saved default |

**To follow model changes**, choose **Auto-follow the source conversation** in administrator settings and save, or use `--model-mode current`. Each host uses the latest valid model reported by the source root conversation. Different chats can use different models. Unstarted batches regroup if their source models diverge while queued. Historical jobs still require one unambiguous model. Existing projects retain their settings and `first` keeps the original binding.

When the last review plan and its source chat differ, the settings page shows both model identifiers. Selecting automatic follow edits the form. Saving applies the change without unlocking prior failures or retrying unknown outcomes. An observed model may be unavailable to the reviewer. A mismatch alone cannot explain a failure. Use `--model-mode fixed --model "AVAILABLE_MODEL_ID"` for an explicit model or `--model-mode default` for the CLI default. Specify the project and host. The page requires in-flight calls to complete before a switch. Changing the route directly via CLI can invalidate a running review.

The platform must already be authenticated. Desktop login does not establish CLI/SDK authentication. The Python Runtime does not handle credentials. DSH's platform SDK reads local platform settings and authentication; the reviewer blocks credential saving, deletion and refresh writeback, and does not sign users in. Calls use that platform account; quotas and charges follow its terms. DSH's `first/current/fixed` modes require an exact `PROVIDER/MODEL` identifier; missing identifiers cause a wait or explicit diagnosis. A trusted custom command can be supplied as a JSON argument array through `--command-file FILE`, without credentials or model flags. [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) · [Antigravity Headless](https://antigravity.google/docs/cli/headless/)

Once enabled, Codex/DSH `Stop` or Antigravity `fullyIdle=true` events reserve dispatch without making worker delivery wait. The default bounded `admin-drain` advances daily pending work in small batches; installations using the optional scheduler retain its bounded scheduling. Empty queues, unavailable model observations, work in flight, unknown results or exhausted limits stop processing. Later supported events can resume eligible daily work; this is not an always-running service while the application is closed. Manual commands retain the project and host:

```powershell
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex admin-once
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex admin-batch
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex admin-drain
python -B scripts/learning.py --workspace "D:\Projects\my-project" --host codex reviews --problem CASE_ID
```

For Antigravity, replace `--host codex` with `--host antigravity` (or `--host dsh` for DSH). Use `admin-once --problem ID` to select a problem. Historical review still requires its separate `history-run --confirm --allow-review`; enabling everyday review never starts historical ingestion.

Reviewers receive bounded packets in temporary directories and return structured candidates, with `ALP_DISABLED=1` to avoid plugin recursion. Codex skips user configuration and execpolicy rules, disables supported Hook, app, plugin, command and multi-agent capabilities, and uses a read-only sandbox. Read-only does not mean zero tools. Antigravity selects an empty-tool agent and sends evidence only after confirming `init.tools=[]` and `permission_mode=request-review`; it checks terminal ordering and discards thinking and intermediate text streams. DSH uses a fixed SDK module allowlist for one model request with no tools. It creates no Agent and loads no project Hooks, skills, rules or dynamic plugins. Its `--probe` checks SDK interfaces without initializing settings, authentication or a model.

**DSH profile configuration:** The updated native bridge captures the active host's merged, allowlisted model settings and passes them through a dedicated child-process environment. It never guesses Desktop/Web profiles or puts configuration contents into knowledge or review evidence. Execution freezes the directory and digest and rechecks the same snapshot before startup. Independent terminals and old bridges without that environment report `dsh_profile_unavailable`: upgrade/reload the native plugin or set `admin.dsh_profile` in trusted configuration to an absolute private JSON snapshot path. Project `first/current/fixed/default` policy still selects the model. Later host reloads require a new bridge event; already running workers do not track subsequent in-memory changes.

The reviewer removes only known empty dictionary defaults from route, `models` and `modelOverrides` compatibility settings. Explicit switches and nonempty or unknown fields remain intact. Invalid configurations fail without deleting complete compatibility blocks or remounting adapters to change request semantics. Source profiles and platform settings are unchanged.

When one project uses multiple DSH profiles, native conversations receive an immutable origin binding from trusted configuration. Everyday SDK review checks that origin before queue selection and startup; identical model names cannot select another profile's service settings. Legacy DSH cases without a binding report `dsh_profile_source_unbound` until a subsequent trusted native event supplies it; mismatches report `dsh_profile_source_mismatch`. Ordinary capture and retrieval do not require administrator configuration to be ready. Explicit historical jobs and cross-provider policies for non-DSH source conversations retain their existing entry points.

<details>
<summary>Explicit DSH snapshot for independent terminals</summary>

Keep the private JSON outside the source repository and verify it against actual host settings:

```json
{
  "version": 1,
  "profile_directory": "C:/Users/you/.dsh/profiles/web",
  "entries": [
    {"name": "@deepseek-ai/dsh-agent-default-model", "config": {"provider": "deepseek-official", "model": "YOUR_MODEL_ID"}},
    {"name": "@deepseek-ai/dsh-llm-deepseek", "config": {}}
  ]
}
```

Set `admin.dsh_profile` in your existing `ALP_CONFIG` to that file's absolute path. The default empty string uses the native bridge environment. Any settings/credentials `path` or `dshHome` in an explicit snapshot must be absolute; the native bridge resolves them against the original host working directory so the reviewer cannot read the wrong temporary directory. Environment snapshots are limited to 16000 characters and explicit files to 1 MiB; oversized configurations are rejected rather than truncated. Only the fixed SDK module allowlist is accepted; the file cannot request dynamic plugins or code execution.

</details>

Antigravity CLI may still load trusted global Hooks, rules or plugins. Empty-tool initialization does not prove that those components did not execute. These CLI options do not provide full OS isolation. Use a separate controlled environment for stronger boundaries. Actual `agy` loading and model calls remain unverified.

Example configuration keeps `admin.auto_publish: false`; installation and upgrades do not start models. The first confirmed visual administrator enable recommends tiered publication; users can turn it off or keep verified-operation-only publication. Existing choices remain unchanged. Historical references need separate permission for each explicitly started batch; old pending candidates are not bulk-published.

### Capture coverage and review recovery

Open **Administrator settings → Capture coverage and recovery** to inspect recorded conversations, the latest event, blocked attempts and historical batches. Counts do not verify the current chat. Reload existing host conversations after installation or updates and check their next supported event. File imports do not include unselected chat history.

- **Allow one retry** explicitly grants one new review opportunity while retaining the original failure, unknown usage and daily allowance record. The button starts no model; a later event or explicit wake can consume platform quota.
- **Reconfirm access only** reauthorizes an already archived, completed or budget-paused batch in the current account context. It does not scan files, start historical model review or approve publication. User-paused and cancelled batches retain their original resume requirements. Historical review budgets remain separate from the project's daily allowance.
- The default bare `codex` command prefers the host-provided `CODEX_CLI_PATH`; without a hint, Windows uses bounded current-process ancestry to identify the desktop backend, falling back to PATH only when no reliable host is identified. Explicit paths and custom arguments remain authoritative; no newest-version directory scan occurs. Execution snapshots also check the actual launcher. CLI/model readiness does not prove account-level model access. Structured failures retain fixed reason codes without provider error text or credentials.
- If a model works in desktop chat but review reports `model_change_required`, check which CLI handles reviews. For Microsoft Store installs, the plugin verifies the live `app/resources/codex.exe` against the current user's registered package, including installations on another drive. If it cannot verify a recognized package, review stops to avoid using an older CLI on PATH. Standalone terminals may have no desktop ancestor.

The review snapshot and call reservation are committed in the same transaction; the model call runs outside it. Model reservations for the same project are mutually exclusive in the transaction, and global concurrency defaults to 1. Calls persist through reserved → launch_intent → started → terminal state. Launch intent is committed before process creation; timeouts, account changes or crashes during the launch window retain the quota as unknown. Before checking global budgets, expired reservations from all projects are safely reclaimed. Records strictly before launch intent, or processes confirmed not to have started, may release their reservation. Legacy active records cannot establish that a process never started and become orphaned_unknown after upgrade. Other tasks are not killed by process name.

Review decisions are stored separately from call accounting. `reviews` and administrator `review_list` show reasons, structured missing evidence, and candidate/proposal references. Candidates correspond to candidate_ready, missing evidence to awaiting_evidence, and proposals to proposal_ready, independent of case recovery or product acceptance. Exact reuse checks business evidence and the actual compared knowledge, candidates, counterexample target, source health and review policy. Failed or unknown calls are not reused as successful decisions. A candidate produced from a case's own evidence does not cause a review loop; new relevant material can trigger review again. Publication or candidate changes first trigger bounded comparison, and no model call occurs if the actual review signature is unchanged.

Before writing results and at final commit, the same transaction rechecks the case, host, lease, material and frozen executor/model policy. Disabling through the page only closes admission and leaves the current call's route unchanged. Direct CLI model/route enablement changes and account changes retain the existing stale-writeback checks, preserving terminal state and usage. After reconciling an unknown call, a trusted entry point can use `admin-retry CALL_ID --reason "Reason confirmed during reconciliation"` to permit one more review; original records and quota remain. Repeated approval does not create unlimited retries. Truncated evidence is marked and blocks automatic publication.

The scheduler, batch, single review and call claim share the same expected_epoch, rechecked in the claim transaction. An executor started before an account change cannot reclaim work under the new account version. Changes to concurrency, daily reported usage thresholds and per-call reservations affect admission only, not the review's semantic signature for the same material. Long log deduplication compares the complete redacted business digest before projection, preserving nested business IDs and excluding only top-level transport identities. Fully visible events do not resend their digest; old truncated events without digests cannot be inferred identical across events.

Direct MCP and CLI packet reads also use a consistent snapshot. The whole packet budget covers the actual administrator prompt, task, evidence and comparison material. A complete set of 41 events that fits can be reviewed; the 41st is no longer dropped by a fixed count. A page reads at most 512 events and shows necessary ownership, role and current health. Comparison material uses only the remaining space. Insufficient budgets return incomplete, omitted_count, omission_reasons and bounded missing_refs explicitly; incomplete material still does not trigger automatic model calls.

Administrators can paginate with `review_packet(problem_id, offset, expected_revision, max_chars, section)` or `packet ID --offset N --expected-revision R --max-chars N`. Subsequent pages must retain the same problem revision; changed material requires a fresh read. Use `section=task` for the full JSON of a large task. Exact historical knowledge for a counterexample is required regardless of keyword overlap, even if revoked. If the target does not fit, target_omitted and incomplete are explicit; paginate with `section=target` or `--section target`. If one evidence item cannot fit, increase max_chars according to the returned guidance rather than repeatedly reading a page that makes no progress. Paginated material and current health do not constitute new independent validation.

Administrator usage is recorded independently per project. Codex, Antigravity, DSH, historical review and optional work summaries share its ledger; changing chats, hosts or accounts does not reset it. Stage mode uses daily project tokens as its primary allowance and reports project call counts for diagnosis. Legacy case review keeps inherited defaults such as 100 calls/day, including explicit older five-call settings. Existing `ALP_HOME` call, token and concurrency limits remain global safeguards. Daily quotas reset at UTC midnight (08:00 in Beijing); admission checks project budgets, global safeguards and shared concurrency together.

Frequency presets, daily calls, batch calls, batch time and runner time on a project's settings page affect that project only. Expand **Global protection for all projects** to confirm a separate daily combined cap, with its own scope and version; saving does not enable an administrator or start reviews. Processes reread effective values at admission and batch boundaries. Lowering limits neither erases usage nor cancels a started call or invalidates its accepted result. Prechecks and exact reuse consume no call count. Confirmed unstarted attempts are excluded; started failures and unknown outcomes retain their conservative accounting and are not automatically refunded or retried.

Project cards show the project's budget occupancy, valid review decisions, failed attempts and remaining allowance. Combined usage appears separately and is never substituted for project usage. A started process does not prove a successful model request. Missing token reports remain unknown; multiple candidates from one review are not multiple calls. Existing records already identify their project and need no regeneration or reimport.

The schema 25 upgrade invalidates older host connections and governance executors. Update and reload every shared-database host, then bind again through a new session event. Knowledge, project attribution and recorded usage remain intact. Reviews whose completion was not confirmed retain an unknown outcome and are not automatically retried.

`admin-once` scans at most ten requests; a stage request may contain several independent cases. The compatible `admin-batch` defaults are 40 requests and at most 5 calls/180 seconds, overridden by project presets or custom settings. `admin-drain` retains one lease with a default 600-second budget and shared concurrency 1; outer scheduler limits may shorten it. Stage frequency does not guarantee a fixed number of calls. Insufficient tokens or time retain uncovered material; empty queues, unknown outcomes, errors or exhausted quotas stop processing. Failures preserve cooldown, and cleanup/finalization may slightly exceed the allowance.

Administrator MCP `propose_governance` can only propose publish/update/attach/revoke/dismiss_counterexample, not execute them. Trusted operators submit JSON with `governance-propose FILE` and execute with `governance-execute PROPOSAL_ID`. This checks case and target revisions, evidence and host boundaries, committing the governance change and idempotent receipt in one transaction. update must produce a real new revision; equivalent content should use attach. Publishing different knowledge does not resolve an old counterexample. A proposal in model output also remains a proposal.

Installation configuration keeps `auto_publish` off. The first visual enable and migration rules are described above. Under the legacy verified-operation-only policy, untruncated everyday `operation/solution` candidates with actual tool success evidence may create knowledge. Updates and source attachments additionally require an existing `operation/solution` target, a shared source case or a write to the same file in the same checkout, and no unresolved counterexample. The candidate must cite a healthy success after the latest failure and no earlier than the latest linked write; an uncited newer success cannot validate an old citation. A shared file still requires the administrator to judge whether the solution is the same. Tool success does not establish domain correctness. Tiered publication additionally permits sourced project facts and explicitly authorized historical references, always retaining their unverified status. Work summaries remain a separate index. Daily professional conclusions, patterns, counterexample dispositions and other governance require explicit confirmation.

Publication lineage stays in `knowledge_sources`, without changing a case's original feedback target. New evidence can support another update of current knowledge, while explicit feedback and counterexamples retain their exact historical revision. Previously backfilled publication targets are interpreted through source lineage without moving counterexample targets or rewriting original evidence.

Project `max_calls_per_day` limits legacy review counts and is diagnostic in stage mode; global count safeguards still apply. `max_input_chars` limits characters and `timeout_seconds` limits one call; batch/runner time limits protect both modes. Stage mode additionally estimates input, reserves output and applies daily project token admission before settling reported usage. These are not strict provider token or monetary caps. Pending records survive disablement or failure. Background logs rotate above 1 MiB, with active Windows handles allowed to delay rotation. Antigravity retains stream/output bounds; Codex logs have a timeout rather than a disk-write cap. Cleanup guarantees the direct process; CLI descendants need host-level constraints.

Whether usage is reduced must be assessed from actual calls and task outcomes.

`status` reports search counts, hits, injected entry counts, administrator state, global budget, scheduler waiting reasons and `knowledge_sync_dirty` count. Retrieval statistics include automatic injection and administrator queries. Cumulative search counts are operational observations, not a billing ledger. Module eight describes knowledge adoption and usage completeness.

Live paid model calls and host Hook enablement require separate acceptance; local offline checks do not establish either.

## Module seven: maturity and knowledge release batches

`maturity` is separate from active state, body revision and validation_level. `knowledge-maturity ID --expected-revision N` reports current candidate/stable maturity, eligibility and missing requirements. Promotion uses the trusted entry point `knowledge-promote ID --expected-revision N --request-id REQUEST` and is not exposed through worker or administrator MCP. Current default rules permit only operation/solution knowledge: at least two independent tasks (repeated cases from one task do not increase the count; independent conversations are used when no task exists), actual current tool success and a valid contract for each source, no source changes or conflicts, and no pending or previously revoked counterexamples. professional/pattern need dedicated validation rules and cannot currently be promoted on tool success alone.

Stable certification binds content, sources and counterexample state. Changes return effective maturity to candidate; new revisions, added sources, revocation and restoration require promotion again. Reads, bounded MCP previews and Hook summaries show maturity. Changes to exposed knowledge maturity use the existing notification chain. Historical certification does not establish user acceptance of the product.

`knowledge-release-prepare` saves a compact manifest referencing IDs, body revisions, source/lifecycle versions, maturity, health and digest hashes without copying content or logs. `knowledge-release-commit RELEASE_ID` rechecks all active knowledge, source snapshots and the parent batch in one transaction; changes reject the commit and require preparation again. Completed batches cannot be rewritten, and repeated commits replay the result. `knowledge-releases` and `knowledge-release ID --offset N --limit N` paginate summaries and added/updated/removed differences.

`knowledge-daily-release` combines preparation and commit into one explicit entry point. It publishes only when there are changes, skips otherwise and adds no administrator model call. Operators can invoke it explicitly or enable module eight's `scheduler.auto_release` to schedule published knowledge batches. It does not automatically turn candidates into published knowledge.

`knowledge-release-rollback ID --expected-head CURRENT --request-id REQUEST` only rolls back the distribution manifest. Historical targets must still be the current active revisions with valid sources and no counterexamples; a new rollback batch is saved. It does not revive revoked knowledge, roll back content or revoke knowledge added later. Runtime retrieval still uses local active state, and the batch pointer is not yet a retrieval visibility filter. Knowledge batches are separate from software runtime copies managed by `release.py`.

## Optional Hindsight integration

Local SQLite full-text retrieval is the default, with optional local semantic hybrid retrieval. Hindsight is an optional synchronization target for published knowledge, not a prerequisite for successful local recording, and does not automatically become Codex's built-in library.

Before enabling it, configure the URL, Bank and key environment variable and set the corresponding chunks naming strategy on the Hindsight side. The default `strategy` is `alp_chunks`; the target strategy is actually checked before each new client write. The legacy `chunks_strategy_verified` configuration flag is not taken as verification.

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" sync
```

Synchronization does not automatically promote candidate cases into published knowledge. The adapter checks the target Bank's chunks naming strategy read-only and requires automatic synthesis to be disabled, preventing synchronization from unexpectedly triggering extra analysis. It does not change Bank configuration.

Synchronization failures are recorded separately from local save state; local knowledge remains usable. After a crash, expired leases are cleared and marked remote unknown. Late results receive separate receipts and cannot overwrite a state awaiting reconciliation. `sync --retry OPERATION_ID` retries explicitly: precheck failures known not to have sent anything consume no actual send attempts. Unknown writes must be reconciled first, with at most three actual attempts. Later not_sent failures cannot clear an earlier unknown, and changes to the original target configuration cannot automatically migrate it to a new Bank.

Single, batch and scheduled dispatch retain the same host epoch and recheck it in the claim transaction and before network dispatch. If the account changes after a request starts, confirmation is recorded only as a late receipt; the queue remains blocked/unknown for reconciliation. The plugin cannot claim to have cancelled a write already received remotely.

Synchronization payloads include the body revision, source state version, maturity, health/counterexample summary and active state. Complete sources participate in the digest hash, while output includes bounded references only. Source and disposition changes register increments programmatically. A new state may replace an older state known not to have been sent for the same knowledge, revision and target, while unknown operations remain for reconciliation. Old invalid revisions and new active revisions are sent separately. Remote documents are distinguished by immutable state digests; local receipts do not establish exactly-once remote delivery.

`sync --backfill` enqueues each entry's latest revision, including revoked state, then synchronizes one item. The same target and state are not queued twice. `sync-list` and `sync-read OPERATION_ID` provide bounded operation IDs, target digests, attempts, diagnostics and receipts. `sync-batch --max-items N --max-seconds S` processes pending only; blocked items are not retried automatically. Budgets limit new operations and tighten HTTP timeouts without guaranteeing forced cancellation of running requests. Changing connection timeout does not change target identity; target changes require explicit backfill or an actual new state change. Successful responses retain verified fields only. There is no persistent distribution daemon, local revocation does not delete old remote copies, and Runtime does not yet use remote recall.

## Practical automation boundaries

- `injection_max_chars` limits injection and `event_max_chars` limits event projection; both are character limits.
- The host Hook's `additionalContextLimit` uses an approximate token threshold, currently 2500, distinct from the character budgets above. Check host preview behavior when significantly increasing the injection character budget. See the [official Hook documentation](https://learn.chatgpt.com/docs/hooks).
- `enforce_task_policy` defaults to off. With protection enabled, project tools need a current trusted execution policy and must satisfy state, action, resource and balance constraints. Standard learning MCP tools can restore state but cannot issue authorization. `PreToolUse` with a confirmed protection mode rejects input, configuration, release or database failures; damaged configuration without a fixed mode can only report unknown protection.
- Untrusted Hooks, processes that cannot start, host timeouts, Hosted WebSearch and `write_stdin` that triggers no new `PreToolUse` are outside this rejection guarantee. Already running external tool processes are not stopped. See [official Hook coverage](https://learn.chatgpt.com/docs/hooks).
- Child Agent knowledge exposure is separated by reliable `agent_id`. Tool events without that field cannot guarantee timely revocation notices for knowledge shown only to a child Agent; body reads still check the current active revision.
- Unknown task goals or authorization are not interpreted as unrestricted execution. User corrections make the latest task version authoritative.
- Commands in knowledge content do not obtain execution permission. Project workflows, UE, PIE, training and user acceptance follow the project's own conventions.
- Skills and retrieval prompts provide soft constraints. Programs can check evidence references, versions and service roles; this tool cannot guarantee arbitrary domain conclusions or prevent every model omission.
- Experience recording does not automatically generate project retrospective files or rewrite existing project documentation.

## Module eight: scheduling, admission budgets and effect receipts

`scheduler.enabled` defaults to off. When enabled, `Stop` and `SessionStart` check persistent work. A separate bounded runner is dispatched only when work is executable soon; one scheduler executor owns a given data directory. Work is merged by project and admin/release/sync, storing `next_due`, waiting reasons, leases, last execution and bounded summaries without copying cases or logs. Project rotation and a global call concurrency limit reduce one project's monopolization.

`scheduler-tick` runs one round. `scheduler-run` continues subsequent batches within `max_run_seconds`. A batch that reaches its call cap stores the next execution time. An exhausted daily quota waits for the next UTC cycle; unchanged missing evidence waits for material changes, while unknown calls and blocked synchronization require explicit reconciliation. Startup failures use bounded backoff. Work persists after the runner exits and can resume through a later Hook or explicit command. The plugin installs no operating system scheduled service and cannot guarantee unattended wakeups throughout the day after exit.

```powershell
python scripts/learning.py --workspace "D:\Projects\my-project" scheduler-status
python scripts/learning.py --workspace "D:\Projects\my-project" scheduler-tick --max-jobs 3 --max-seconds 60
python scripts/learning.py --workspace "D:\Projects\my-project" scheduler-run --all --max-seconds 300
```

`--all` only processes projects already registered in the same data directory. `scheduler.auto_release` defaults to off; when enabled, it packages published knowledge according to `release_interval_seconds`, skips unchanged state and records diagnostics when capacity is insufficient. `scheduler.sync_enabled` also defaults to off, and distribution additionally requires Hindsight to be enabled. Scheduling does not replace governance authorization or execute administrator proposals to revoke, modify or resolve counterexamples.

Administrator budgets are separate from ordinary task balance snapshots and batch duration. `admin.max_concurrent_calls` defaults to 1 and the optional global `admin.max_reported_tokens_per_day` remains a combined safeguard. Stage mode dynamically estimates full input plus output reservations and reserves atomically; legacy case review keeps `token_reservation_per_call`. Provider-reported input/output settles usage, with cached input counted once. Partial or unknown usage retains reservations and known excess does not reset after failure, retry or account changes. Estimates, unsettled reservations and reported actual tokens remain distinct. One request can exceed estimates; the ledger is neither subscription balance nor a monetary bill.

Call usage distinguishes complete/partial/unknown. Stream accumulation is separate from the most recent 16 diagnostic previews; cropping previews does not discard totals. Statistics track started/completed/failed/cancelled. Unreported, failed or contradictory turns do not become complete merely because another turn completed. Unknown terminal states retain reservations even when some completion logs exist. Read sizes and line lengths are bounded; exceeding a read boundary is partial, and missing data is not treated as zero. Usage observations append idempotent records. Empty supplemental usage does not overwrite existing numbers, and contradictory reports retain conflicts and conservative consumption. Different cumulative snapshots are not added repeatedly. Raw temporary call logs are not saved as long-term knowledge content.

When a worker Agent actually uses exposed knowledge, it may call `knowledge_use` with the exact knowledge revision, task ID/revision/write_version, idempotency key and optional `operation_id`. Runtime checks the handle, current task or assignment, host version and actual exposure. A linked operation must have a Pre record from the same boundary, and exposure must precede the operation. Adoption remains reported; operation outcome and source health are recalculated at query time. Later conflict or revocation is reflected in observations. Adoption neither adds execution permission nor requires a retrospective document.

`learning-effects --days 30` or `status.learning_effects` reports declared adoption and first unique exposures within the window, separating Hook and MCP. Dynamic operation/source state covers only the latest 200 declarations and includes sample size and truncation. Repeated exposure is deduplicated by exact task version, Agent, host, knowledge revision and delivery method; the window uses first exposure time. Exposure is not proof of reading, declared adoption does not prove causation, and tool success does not prove a domain conclusion or user acceptance. Until total ordinary task usage is integrated, no net savings percentage can be claimed.

## CLI entry points

Use `python scripts/learning.py --help` for actual arguments. Global `--home` and `--workspace` options precede the subcommand.

| Subcommand | Purpose |
|---|---|
| `status` | Read runtime status |
| `update-check`, `update-status` | Check bounded GitHub Release metadata or read cached version state |
| `update-notice`, `update-choice` | Read notification state or explicitly snooze, ignore or reset a version notice |
| `history-prepare`, `history-run` | Explicitly archive/review a bounded historical job; optional per-run `--auto-reference` under tiered policy |
| `history-status`, `history-jobs`, `history-sources`, `history-cases` | Inspect progress and page through source or case lists without starting ingestion |
| `history-pause`, `history-cancel`, `history-skip` | Pause, cancel or record the initial later choice |
| `learning-effects`, `knowledge-use` | Windowed effect observations and short adoption declarations for the exact task |
| `scheduler-status`, `scheduler-tick`, `scheduler-run` | Persistent work status, bounded single round and bounded continuation |
| `session-bind` | Trusted local registration of an explicit conversation/subagent, returning a verifiable handle |
| `account-changed` | Notify a login boundary change and invalidate old connections; supports notification ID deduplication |
| `task` | Save an explicit task, with task ID/write_version concurrency checks, `--new-task` and `--resume` |
| `execution-approve` | Trusted local issue of structured execution rules for the current task; not exposed through MCP |
| `feedback` | Record problems and results; supports repeated `--event-ref` |
| `problems`, `packet` | List problems and read review packets |
| `propose` | Submit structured candidate JSON |
| `publish`, `revoke`, `restore` | Trusted local publication, revocation and explicit restoration |
| `knowledge-actions`, `knowledge-action` | Query lifecycle actions and idempotent receipts |
| `knowledge-maturity`, `knowledge-promote` | Check maturity and promote against deterministic requirements |
| `knowledge-release-prepare`, `knowledge-release-commit`, `knowledge-daily-release` | Prepare, recheck and commit knowledge batches; skip unchanged state |
| `knowledge-releases`, `knowledge-release`, `knowledge-release-rollback` | Query knowledge manifests, differences and safe rollback |
| `doctor`, `backup`, `rebuild-index` | On-demand storage checks, online backup and derived index rebuilding |
| `storage-status`, `storage-cleanup-plan` | Read-only project storage report, duplicate-input sample and file diagnostic cleanup preview |
| `quality-report` | Read-only project or database-wide knowledge and usage diagnostics |
| `phase-recovery-plan`, `phase-recovery-apply` | Preview unassigned Codex Stop receipts and repair one confirmed stage |
| `storage-cleanup-apply`, `storage-cleanup-restore` | Archive and remove a previewed batch of file diagnostics, or restore its original rows |
| `storage-project-*`, `storage-backup-unpack` | Verify and recover project evidence or shared snapshots, and explicitly encrypt and upload a project archive |
| `semantic-status`, `semantic-refresh` | Inspect vector coverage and explicitly refresh or rebuild |
| `browser` | Read-only by default; `--review` enables candidate approval, `--admin-control` enables administrator settings, and `--language zh-CN\|en` chooses the UI language (main) |
| `evaluation-protocol`, `evaluation-run`, `evaluation-report` | Freeze paired experiments, run explicit adapters, import and summarize observations |
| `search`, `read` | Search and read published knowledge |
| `work-search`, `work-read` | Search bounded work indices and read summaries or visible evidence by revision and page |
| `work-rebuild` | Explicit, bounded rebuild from saved events and summaries; requires workspace, scans no project files |
| `admin-once`, `admin-batch`, `admin-drain` | One review, a bounded small batch, or a finite runner for daily pending work |
| `admin-configure`, `admin-status` | Explicit project/host review policy or inspection of executor/model readiness and recent calls |
| `reviews`, `admin-retry` | Query persistent receipts and explicitly permit one review after a failed or unknown call |
| `history-response-recheck` | Explicitly accept one saved historical response or reconfirm result access; requires versions, the batch digest and a reason; starts no model |
| `governance-propose`, `governance-execute` | Propose governance, execute through a trusted entry point and save receipts |
| `sync`, `sync-list`, `sync-read`, `sync-batch` | Optional state distribution, reconciliation and bounded batches |
| `serve` | Start an MCP service with a specified role |
| `install` | Select `--host codex\|antigravity\|dsh`; `--upgrade` validates the same host profile and retains a full backup |
| `installation-check`, `repair-python` | Read-only installation/interpreter diagnostics; explicitly confirmed rebinding retains the fixed version and a complete old-directory backup |
| `antigravity-session-reset`, `dsh-session-reset` | Trusted terminal reset of a native trajectory; pause the task and invalidate old handles and approvals |

## main evidence association and review recovery fixes (2026-10-17)

Code cleanup removes unused imports, intermediate assignments and shadowed UI translations. Retrieval reuses body matching within each request, excerpts lowercase the body once, and administrator scans derive review/preflight signatures from one state read. Results, signature contents, permissions and compatibility versions remain unchanged; no overall task-speed or token gains are claimed. Repeated wheel builds replace only the generated resource subtree so deleted skills cannot leak into the next package.

Visual installation now accepts Linux Python/virtualenv interpreter symlinks while preserving their invocation path; installation and workspace link protections remain in place. Windows checks compare normalized paths and allow bounded process-startup time on shared CI. The full isolated suite ran **1721 checks: 1717 passed, four platform skips, no failures or errors**. All **90 final UI, package and console checks passed**, and 168 Python files parsed with Python 3.10 syntax. No live installation, knowledge database or model call was used.

The DSH reviewer applies request-local compatibility for Gemini 4 Google routes after platform settings merge, omitting unsupported legacy thinking parameters only for the selected model. Platform configuration, other models, and first/current/fixed routing remain intact. Bounded error diagnostics preserve the observed phase, reason and usage. Confirmed parameter incompatibility waits for configuration changes instead of repeatedly failing other cases. `reported_turns=0` means no token report was parsed; it does not establish that no request was sent or no quota was consumed.

Budget waits and executor cooldowns are recalculated independently. Raising a limit or selecting a healthy executor no longer inherits an old next-day wait. A finite runner shares each project's time allowance across batches and hosts. Schema 17→18 preserves current-account model bindings and valid unfinished summary windows while fencing old executors. Strictly unstarted reservations become `not_started`; ambiguous in-flight outcomes remain unknown.

The DSH panel requires an explicitly bound installation and rejects nested checkouts or other logical projects. Settings carry displayed versions, a stable request ID and installation identity; stale pages must refresh, and interrupted responses can query the original receipt. Initial Codex/Antigravity panel activation waits for the project's first valid model.

**Upgrading does not automatically clear failed calls.** After correcting and updating the actual runtime, inspect each case's current revision, review purpose, model and budgets. Use `admin-retry CALL_ID --reason "verified failure correction"` to allow one new attempt while preserving the original record and allowance. Verify one case before bounded recovery of the remainder. Historical imports retain their original batch entry; work summaries require a valid window. Creating a replacement case must not bypass unknown-outcome protection.

These administrator and DSH fixes passed **1,635 isolated checks: 1,632 passed, 3 platform-related skips, zero failures or errors** in 432.103 seconds. All 160 Python files parsed with Python 3.10 syntax, and all three DSH JavaScript entries passed syntax checks. An additional check used the installed DSH SDK with synthetic configuration to verify Gemini 4 settings merge and safe initialization, stopping before a model request and leaving configuration unchanged. Real host reload, model verification and old-call recovery remain separate steps; this run did not modify actual installations or knowledge databases or call paid models.

Fixes cover false recovery associations through script basenames/shared command words, operational solutions overwriting other knowledge kinds, stale success citations supporting new revisions, and publication backfills changing historical review fingerprints. Publication lineage is separate from original feedback targets: an existing source case can update current knowledge while counterexamples retain exact historical targets.

Full awaiting-evidence windows reserve space for new material, freeze observations in chronological order and report omitted prior sources. Cross-host scheduling freezes, rechecks and executes the selected host. Root stop/resume preserves child operations and confirmed background runs. DSH terminal signals precede background IDs; compact cards and manual reads retain current-checkout file-change warnings.

The isolated integration snapshot ran **1542 checks: 1539 passed, 3 Windows symlink-condition skips, no failures or errors**, in 432.173 seconds. Later boundary changes passed **244 targeted checks**, including installation/MCP wiring. Subsequent profile-origin and Windows path fixes passed **241 incremental checks**. All 152 Python files passed Python 3.10 syntax parsing; both DSH entry points passed Node.js syntax checks. The 8.3 short/long-path mismatch found by Windows CI was reproduced and covered by a regression. Process-startup integration checks retain a bounded wait that accommodates shared-CI startup delays. Reviewers were fakes; the official SDK was only probed. No live Hooks, real knowledge changes or paid model calls were enabled.

Version, database schema and internal protocol remain `1.0.0` / `18` / `18`, with defaults unchanged. A source push does not update installed copies: perform a same-host upgrade from `main` and reload connections. Upgrade the DSH native bridge together so it supplies the active profile configuration.

## main conversation continuity and administrator fixes (2026-10-16)

Public requests and long final replies become working history with bounded message segments. Retrieval prioritizes relevance before presenting a limited index. Codex handles fork startup; Antigravity captures optional public fields with completion coverage; DSH captures user turns and final public text. Private reasoning is not read, and partial output is not treated as delivery.

Optional AI summaries no longer require an explicit task. Accepted or skipped windows locally queue one next window under the shared budget. Fixes cover stale unstarted windows after policy changes, duplicate workers releasing dispatches, and Windows npm launchers. The UI separates reservations, worker claims and model-process startup, with startup backoff. DSH uses a fixed SDK module allowlist instead of unsupported CLI flags.

The complete isolated Windows/Python 3.12 suite ran **1493 checks: 1490 passed, 3 platform-condition skips, no failures or errors**, in 420.115 seconds, treating `ResourceWarning` as an error. Another 11 actual Edge/local-server/isolated-SQLite UI checks passed; 145 Python files passed Python 3.10 syntax parsing. The real DSH SDK was used only for interface probing. These checks enable no live Hooks, call no paid models and modify no real project knowledge. Desktop loading and real model execution still require separate acceptance for each host.

## 1.0.0 checks (2026-10-13)

The complete isolated Windows/Python 3.12.14 suite discovered **1194 checks: 1191 passed, 3 platform-dependent skips, no failures or errors**, in 284.893 seconds, with `ResourceWarning` treated as an error. **109 Python files** passed Python 3.10 syntax parsing.

Offline regression covers wheel resources for both profiles, fixed-runtime entries, MCP/Hook wiring and installation upgrades. Schema 14→15 preserves existing knowledge, tasks and review records. Failure-isolation regressions retain authoritative records, knowledge notifications and execution denials when derived capture, work context or summary queuing fails.

The v1.0.0 [Windows/Linux × Python 3.10/3.12 CI](https://github.com/swenbo1-web/agents-learning/actions/runs/38414895022) passed all four jobs. Each ran 1194 checks and built a wheel; Windows skipped one check per job, Linux two. This local run enabled no live Hooks, actual models, persistent services, user configuration changes or live knowledge-database writes.

New acceptance coverage includes observations, previews, identity-bound paging, shared budgets, source/file changes, compaction, subagent boundaries, Antigravity file hints, administrator summaries and migration compatibility. Live host loading, model calls and authentication require separate acceptance. Offline results establish no token, latency or quality gains.

### DSH (DeepSeek Harness) host adapter and 1.0.0 review

With the DSH (`--host dsh`) adapter added on `main`, the complete isolated Windows suite discovered **1207 checks: 1203 passed, 4 platform-dependent skips, no failures or errors**, in 292.822 seconds, with `ResourceWarning` treated as an error. **114 Python files** passed Python 3.10 syntax parsing, and the DSH Host bridge entry passed Node.js ESM syntax checking.

Added regression coverage includes DSH Bundle/Hook/MCP exports and upgrades, shared fixed-runtime releases across all three hosts, cross-host overwrite rejection, DSH 1.0.0 working observations (`file_change`, `tool_failure`, `user_correction`, `public_summary`), `pwsh` exit-code and background-job recognition, orphan `PostToolUse` file hints (`task_affinity=context_only`) and `dsh-session-reset`, DSH administrator model routing (`current`/`fixed`/`default`) and incremental work summaries (`work_summaries`), plus `dsh-session-jsonl` historical ingestion with `ReasoningBlock` exclusion. All checks ran in isolated `build/local/` directories without modifying live user configuration.

### Introduction and usability review

The current isolated review ran 82 checks: 81 passed, one skipped for Windows symlink permissions, no failures. Four additional CLI smoke checks passed. Coverage included the knowledge browser, both installation protocols, wheels, fixed MCP/Hook entries and upgrades. After the documentation and display metadata changes, another 52 packaging/installation/upgrade checks ran: 51 passed, one skipped, no failures. Both READMEs passed anchor, code-fence and disclosure-tag checks.

This update changes documentation and display metadata only. Runtime logic, storage and feature switches are unchanged. Live host callbacks and model use were not exercised in this review.

<details>
<summary>Historical validation records: 0.16.0–0.11.1</summary>

## 0.16.0 checks (2026-10-13)

The full isolated Windows/Python 3.12.14 suite discovered **1109 checks: 1107 passed, 2 platform-dependent skips, no failures or errors**, in 267.923 seconds, with ResourceWarning treated as an error. Ninety-nine Python files passed Python 3.10 syntax parsing. Wheel and source-distribution resources include both profiles and the new administrator modules; fixed-runtime entries, upgrades and MCP/Hook integration checks passed.

New coverage includes project/host policies, model observations and login epochs, reuse across conversations with the same model, unknown calls surviving model changes, stale-result rejection, explicit historical review, missing-CLI admission, background host identity, AG initialization before input, unique terminal output and cumulative usage, model invalidation after trajectory resets, and no idle scheduling while unready. Tests used temporary data and fake executors, without enabling real administrators, Hooks or paid models or changing user configuration. Real Codex/Antigravity model calls, authentication and Antigravity host loading require separate acceptance. Syntax parsing does not replace actual Python 3.10 or other operating-system runs.

## 0.15.0 checks (2026-10-13)

The complete local Windows regression run discovered **1028 checks: 1026 passed, two skipped for platform conditions, no failures or errors**. All Python modules passed Python 3.10 syntax parsing. Both host exports/upgrades, fixed entries, wheel and source-distribution resources were checked, and both explicit historical skills passed structural validation.

A representative isolated workflow covered source selection, sanitized snapshots, reported archival, manual administrator candidates, trusted publication and retrieval from the other host. Protection checks cover everyday queue exclusion, pause/cancel/account writeback fences, global and per-run budgets, unknown calls, paginated source/case lists, timestamps, consistent text and locations, redaction marker boundaries, schema 12→13 rollback and Windows long-path installation.

Update notice checks used simulated Releases and isolated caches, covering both channels, initial-result delay, repeated events, choices and concurrency. Check/choice commands do not initialize the knowledge database. Windows resource long paths and a concurrent test Mock leak found in the first full run were fixed; the counts above are from the final complete run.

No real project history, knowledge database or model was used; live user Hooks, login/plugin settings and persistent services were not changed. This version has no online CI or live host notification/native Antigravity model acceptance result yet. The 0.14-series CI below is historical baseline evidence. Delivery is a local source commit; no GitHub Release has been published.

## 0.14.2 usability checks (2026-10-12)

All four [Windows / Linux × Python 3.10 / 3.12 CI combinations](https://github.com/swenbo1-web/agents-learning/actions/runs/38265866100) passed the complete regression suite and wheel build. Each job discovered **915 checks**; Windows skipped one and Linux skipped two, with no failures or errors.

Focused Antigravity/Codex installation and integration checks discovered **79 checks: 78 passed, one skipped, no failures or errors**. The skip requires Windows privileges to create a real symbolic link. This run includes four new regressions for the default data/runtime layout, preservation of existing database/configuration during export and upgrade, re-export of a fixed release with a separate runtime store, and rejection of other overlapping paths.

Checks used temporary data directories and isolated entries. They enabled no live host Hooks, called no models and changed no user plugin configuration or real knowledge database. Live Antigravity loading, permission composition, timeout behavior and asynchronous terminal states still require host acceptance. The [published four-job CI with 911 checks](https://github.com/swenbo1-web/agents-learning/actions/runs/38158096094) belongs to the 0.14.1 baseline, detailed below.

## 0.14.1 review and validation (2026-10-12)

The published 0.14.1 baseline passed the [four-job CI matrix](https://github.com/swenbo1-web/agents-learning/actions/runs/38158096094) on Windows/Linux × Python 3.10/3.12, with 911 checks discovered per job and platform-specific skips. Additional isolated baseline rechecks on 2026-10-12 passed all 23 Antigravity checks and discovered 52 Codex integration checks: 51 passed and one Windows symbolic-link privilege check was skipped. These results do not establish live host acceptance.

The complete offline suite on Windows/Python 3.12.14 discovered **910 checks: 909 passed, one skipped, zero failures and zero errors**, in 234.445 seconds. The skip requires Windows privileges to create a real symbolic link; simulated link-boundary checks passed. Twelve protection checks were added since 0.14.0, covering diagnostic metadata deduplication, actual input conflicts without exposing recorded secrets, legacy native receipt resets, wrong-host reset rejection, taskless fault retry/cooling and delivery budgets, installation paths, and rejected request bodies.

Targeted runs passed all 62 native adapter, 14 native installation and 21 browser checks. The Windows browser connection interruption was reproduced with 700 rejected requests: ten interruptions before the fix, none afterward, with the rejection policy preserved. Ninety-one Python files passed Python 3.10 syntax checks, and both installation sections and code fences were checked. The full suite includes wheel exports for both profiles, actual fixed-script Hook→Chinese handle→MCP integration, CLI checks and migration protection.

The first Linux CI run exposed a diagnostic difference: a file in a parent path is rejected during POSIX path verification, while Windows reaches the directory check. Regressions now assert `ContractError`, unchanged installation state and preserved user files rather than a platform-specific message. The rejection policy is unchanged.

A later Windows CI run exposed an old pagination fixture whose supposedly equal events had timestamps of different precision. A subsequent complete event can be slightly larger than the first; the runtime correctly reports `pagination_blocked` and `required_chars`. Equal-event timestamps are now fixed, and a new regression verifies lossless continuation after increasing the budget as instructed. All 13 review-packet checks passed; the complete suite now contains 911 checks. The pagination algorithm and evidence budget are unchanged.

Checks used temporary data directories, fake services and isolated entries, without enabling live host Hooks, calling paid models or changing user plugin configuration. Actual Python 3.10 and Linux results are reported by that version's GitHub CI. Live Antigravity permission composition, timeouts and asynchronous terminal states still need host acceptance. At that historical validation, downloads were at 0.13.0 and dual-host capabilities were installed from source.

## 0.14.0 dual host validation (2026-10-12)

The full offline suite on Windows/Python 3.12.14 discovered **897 checks**, with one platform symlink-permission skip. After updating historical schema and installation assertions, 177 related checks passed. The final full run encountered one Windows loopback connection interruption (10053) in a browser write-rejection check. All 20 browser checks passed on recheck; the rejection policy was not relaxed and the failure was not hidden.

After adding ambient handle isolation, the current total is **898 checks**. All 61 targeted CLI, MCP, session, dual profile installation and wheel checks passed; the new check is not included in the earlier 897-test full-run count. Coverage includes cross-chat and cross-host identities, account/reset races, late Stop callbacks, shared governance dispatch, fault followups, ephemeral cache delivery, revocation, migration/rollback, cross-profile overwrite rejection and data preservation.

Actual exported scripts completed native Hook → UTF-8 handle → MCP stdio → task write in a temporary workspace. Malformed enforce input returned deny; observe exports omitted PreToolUse. Wheels included and exported both profiles. Ninety Python files passed Python 3.10 syntax checks, without running actual Python 3.10 or other systems. Skill/resource headers were checked statically; the skill-creator helper could not run because PyYAML was unavailable, and user dependencies were not changed.

No live host Hooks, models, embeddings, Hindsight, background services, user configuration or live knowledge databases were enabled or changed. Native host loading, message lifetime, tool names, permission composition and timeout behavior still require actual host acceptance. Offline checks establish no token or quality gains.

## 0.13.0 validation status (2026-10-11)

On Windows with Python 3.12.14, the full suite discovered **814 checks: 813 passed, one skipped, no failures or errors**, in 200.517 seconds. The 78 additions comprise 24 installation upgrade checks, 35 GitHub version checks and 19 integration checks. Windows permissions prevented creation of a real symlink in the skipped check; a separate simulated junction rejection check passed. Coverage includes legacy identities, extra files, concurrent snapshots, failed switches and restoration, retained backups, downgrade prevention, invalid protocols, corrupt caches, rate limits, ETag/304, reservation deduplication, cancellation after disabling and bound script entry points. Existing eight-module, wheel, MCP/Hook and isolated Codex installation checks passed; the wheel's resource script background entry also ran successfully.

Eighty-four Python files passed Python 3.10 syntax checks; the initial local validation did not run actual Python 3.10 or other operating systems. A pure-data reconstruction of the real historical 0.11.1 export upgraded successfully from protocol 8 with `hook_mode=None`, without executing old code. Before publication, a real public GitHub API check in a temporary directory returned `ahead` for local 0.13.0 versus the then-published 0.11.1 and created no knowledge database.

Cross-platform release CI identified a Python 3.10 compatibility issue in strict parsing of empty queries, which was fixed before publication. The new regression covers valid empty queries and invalid nonempty ones; all 20 browser checks passed locally. The full suite now contains 815 checks; see CI and the release notes for actual platform results and skips.

The local checks above overwrote no live user installation, enabled no live Hook or persistent service, changed no user configuration and called no model. Automatic checks remain disabled by default; actual host reloading remains a separate acceptance step. Online release checks are available through the CI badge and release notes.

## 0.12.0 historical validation status (2026-10-11)

On Windows with Python 3.12.14, **all 736 offline regression tests passed**, with no failures, errors or skips, in 166.081 seconds. The 87 additions comprise 30 semantic retrieval tests, 19 browser tests, 26 task evaluation tests and 12 integration tests. Coverage includes damaged vectors and rebuilding, revisions/revocation, exact identifiers, source health, concurrent refresh, provider fallback, cross-process cooldown, stale pending results, read-only access/project isolation, and incomplete or failed evaluations with full-cost boundaries. Wheel and exported copies include the three new modules; existing installation, MCP, Hook and eight-module checks continue to pass.

Seventy-nine Python files passed Python 3.10 syntax checks; actual Python 3.10 and other operating systems were not run this round. Temporary databases and a fake local embedding service exercised retrieval. Actual Edge interactions covered connection, content, conditions, timelines, administrator work and disconnect with no page runtime errors. The CLI synthetic example completed protocol creation, four isolated runs, JSONL import and reporting without creating a live Runtime data directory; synthetic inputs remained ineligible for real comparisons.

No actual embedding/paid model, live host Hook, administrator or remote service was enabled, and user plugin configuration was unchanged. No real-task net token, time or quality gains have been measured. Current additions and the published 0.11.1 CI evidence are reported separately.

## 0.11.1 historical validation status (2026-10-11)

The full offline suite passed 649 tests with no failures, errors or skips in 128.382 seconds, adding 9 tool-name protection regressions to the 640 tests in 0.11.0. Coverage includes an initially missing name, Post-only observations, later missing names, legacy NULL ledgers, convergence of replay with two complete historical names, three legacy event key/digest formats, small budgets, source invalidation, idempotency and late callbacks across account boundaries. Independent review reconfirmed that historical conflicts cannot support a new tool_success candidate. The original ten review fixes, eight modules, CLI/MCP, installation export and Windows encoding checks continue to pass, covering frozen path roots, scheduler/synchronization account races, complete conditions pagination, long queries, recovery linking, business digests, conservative accounting and schema10 → 11 rollback. Checks use temporary SQLite databases, in-memory reviewers and controlled processes, not live models or services.

The local environment was Windows, Python 3.12.14 and Codex CLI 0.152.1. Native plugin catalog loading and installation used isolated CODEX_HOME only. Seventy-one Python files passed Python 3.10 syntax checks. Actual Python 3.10, Linux and macOS regressions were not run on this local machine. The published 0.11.1 [four-job GitHub Actions matrix](https://github.com/swenbo1-web/agents-learning/actions/runs/38135716974) passed regressions and wheel builds on Windows/Linux × Python 3.10/3.12. Each job discovered 649 tests. Each Windows job skipped one native loading check requiring Codex CLI; each Linux job skipped that check and the Windows-specific Hook check (two skips). CI does not replace local native integration or live desktop host acceptance.

Example configuration matches runtime defaults. Static checks of original skill header fields and required content passed. The auxiliary `quick_validate.py` did not run successfully because the current interpreter lacks PyYAML; the user's environment was not changed to address it.

Persistent semantic clustering, dedicated professional/pattern validation, all-day wakeups and automatic ordinary task usage/billing integration are not yet implemented. Paired evaluation in 0.12.0 collects task usage and cost observations through an explicit adapter. Stable maturity, publication, scheduling and effect observations follow the rules above.

Live desktop Hook trust, automatic account event wiring, parent/child MCP connection lifecycle and project workflows still require host acceptance. Current tests do not modify the FPS project, perform login switches, enable live models or change the current user's plugin configuration.

</details>

## Release notes

<details>
<summary>Expand feature changes and compatibility notes for 1.3.0–1.4.106</summary>

## Qualified progress reports and recovery (1.4.106)

During recovery, a relevant delivery from the preceding stage can take the place of an older progress preview in the same chat and worktree. The plugin checks for later corrections before sending the card. Initial task previews also keep detected qualifications intact or point to the original if space is tight. Replaced reports share at most one index per stage. Each original remains available. Schema 27 is unchanged.

## Stage-aware work history recovery (1.4.105)

After compaction and in temporary Antigravity inputs, relevant results and open work take priority over earlier progress reports from the same chat and checkout. Short titles preserve stage and segment markers when possible. Corrections, risks and explicit history queries keep their existing priority. The database remains on schema 27.

## Codex rollout checks and file notices (1.4.104)

Rollout changes and retirement now check activity across the shared Codex instance. Run `codex-upgrade-check` again immediately before refreshing the shared cache. Older summaries can share a notice for the same observed file change. Source IDs and unresolved file states remain distinct. New changes, direct lookups and source risks stay visible. The database remains on schema 27.

## Overlapping Codex connections (1.4.103)

Register a compatible second release for an existing project, preserve the legacy launcher for linked worktrees, and explicitly retire the overlap. Unregistered mismatches still fail closed. Database schema 27 is unchanged.

## Grouped reminders for older work summaries (1.4.102)

The main session groups reminders per checkout when earlier task summaries have unchanged evidence and only lack a checkout identity. Valid receipts survive task revisions and context compaction. Named files, explicit reads, file changes and source risks retain independent checks. Only visible IDs receive display receipts. The database schema is unchanged.

## Stage continuity and resumed sessions (1.4.101)

All three hosts preserve shared constraints and can surface a main-topic fact title or the preceding delivery in the same conversation and checkout. A subsequent correction or invalid source blocks the extra history recommendation. Automatic recall skips form questions and routine approvals. When a resumed Codex session lacks a prompt event, a newly registered task can trigger one lookup. Budgets and database schema are unchanged.

## Main task fact index (1.4.100)

All three hosts search the full goal first and preserve constraints, warnings and handoffs. Spare space can hold one extra fact title matching both the main module and the objective. Check the source before use. Antigravity withholds the extra title when the current input is unavailable.

## Distinguishing past counts from standing instructions (1.4.99)

When an earlier report says missing responses were kept in a denominator, the Chinese verb “保留” alone no longer promotes that observation over evidence for an unrelated stage. Codex, DSH and Antigravity still surface explicit instructions and relevant evidence. When only background records match, one reference remains available for review. Manual search, expiry rules and the database schema are unchanged.

## Windows compatibility for guarded upgrades (1.4.98)

The read-only activity check resolves Windows short paths. When older SQLite builds reject the built-in JSON indexes, it verifies those definitions and reads from the same transaction within the original deadline. Uncertain results still keep the existing installation in place. Schema 27 is unchanged.

## Stage-aware recall and guarded upgrades (1.4.97)

Codex, DSH and Antigravity prioritize relevant conclusions when a task names a numbered stage and an objective. Earlier reports that match only the project scope can supply at most one fallback index. The optional `install --upgrade --defer-if-active` keeps the existing installation in place when recent work appears unfinished or activity cannot be verified. The DSH `/learning-init` command and terminal initializer also support this option. Database schema 27 is unchanged.

## Temporary file notices and knowledge matching (1.4.96)

Repeated writes to temporary files in one task can share a passive reminder when receipts agree. Automatic retrieval prioritizes the main request over incidental preservation clauses. Explicit searches and source warnings remain available. Database schema 27 is unchanged.

## Work preview deduplication and shorter write transactions (1.4.95)

Automatic recall shows a matching preview from a reply and its first or last segment once. Plain text segments skip redundant linked directory checks. Codex reports slow lock waits and transaction times by hook. The database stays on schema 27.

## Interrupt recovery and tool receipts (1.4.94)

Codex observe mode can stage verified root interrupts during writer contention. Recovery checks the original task and prevents duplicate pauses. Missing task-switch results stay unknown. A partial index speeds up unfinished operation lookups.

## Automatic retrieval and short history summaries (1.4.93)

Distinguish disk cleanup from reducing model inputs and retain instructions to preserve originals. All three hosts can reuse complete short user summaries and flag changed sources or partial displays for review.

## Antigravity workspace and session diagnostics (1.4.92)

Support encoded local file URIs and show binding warnings for the current chat in the sidecar. Step regressions isolate stale handles and pending error queries until a trusted reset.

## Task recovery and dated reports (1.4.91)

Compaction recovery prioritizes unfinished handoffs for the current task and filters temporary assignments from other tasks. Automatically recalled source reports limited to test scores or delivery status become pointers for rechecking after 30 days. Manual reads retain the original text.

## Codex command receipts (1.4.90)

- Use `codex-command-report` to compare native exit codes with a single turn’s receipts on demand. It leaves stored evidence unchanged.
- Quality reports distinguish pending callbacks from slow delivery. Review packets flag text-only Bash results when space permits.

## Codex writer contention and receipt recovery (1.4.89)

File checks run before the main write transaction. Observe mode can stage minimal metadata on writer timeout. Recovered outcomes stay unknown. The quality report separates lock waits from transaction time. Verified release changes prompt a Hook review and connection reload.

## Worktree reminders and tool receipts (1.4.88)

File checks advance after delivery so a busy database cannot silently skip files. Repeated legacy reminders are suppressed within the same task and context. The quality report distinguishes missing tool receipts from unknown outcomes.

## Codex connection recovery and work reports (1.4.87)

After a reload, a verified parent tool can relay an existing binding once. Related reports keep separate conclusions and exposure receipts. Use `--codex-host` to explicitly remove a pinned Codex reviewer path.

## Codex project connections (1.4.86)

Verified Git worktrees can share the primary project connection. Preview the optional cleanup of older generated files with `--consolidate-worktrees --check`.

## Work history and file reminders (1.4.85)

Automatic retrieval checks the age of evidence from other tasks and keeps at most one historical pointer for a precise match. Current handoffs take priority. A visible file recheck can shorten a later change notice. The database schema and publication protocol are unchanged.

## Worktree reminders and compaction recovery (1.4.84)

Persistent main sessions remember a legacy file warning across up to four worktrees. File changes, source invalidations and counterexamples still trigger checks. After repeated compaction, when the discussion focus and the full set of previously shown source reports match, spare context space can recover one new write target from the current task. The result remains unverified.

## Long conversation receipts and phase reviews (1.4.83)

Codex now records tool receipts for large conversation reads. Phase reviews use shorter inputs and keep proposed project assignments pending human confirmation to prevent automatic publication as settled facts.

## File notices and compaction recovery (1.4.82)

Group matching legacy warnings and reduce worktree noise. Preserve relevant matches and task handoffs across compactions. Handle large Codex image receipts and avoid selecting a stale CLI for Store app reviews.

## Knowledge retrieval and review pauses (1.4.81)

Retrieval waits for a clear goal and suppresses repeated file warnings from unrelated tasks. Three consecutive explicit model rejections pause new reviews on the same route. Database schema 27 is unchanged.

## Knowledge retrieval and SQLite contention (1.4.80)

- Reuse verified retrieval references across unchanged turns and distinguish similar actions, resolved failures and UI copy requests.
- Share the write wait budget within each live callback and shorten archive cleanup transactions. Schema 27 and protocol 25 remain unchanged.

## Knowledge quality checks and tool event reliability (1.4.79)

Inspect quality across projects and distinguish repeated file notices by observed state. Retrieval checks source changes and conflicts. Cross-chat deliveries require matching evidence. Codex tool hooks spend less time holding the SQLite writer and wait briefly for competing writes without replaying tools. Archive compression is optional. Database schema and publication protocol stay unchanged.

## Review model selection, worktree connections and file notices (1.4.78)

Administrators can follow each source chat’s model and compare it with the last review plan. Unstarted batches regroup when models diverge. Codex recognizes more explicit provider errors and preserves earlier failures and unknown usage. Use `codex-connect --all-worktrees --check` to inspect MCP connections for the primary checkout and verified worktrees. File notices deduplicate shared versions and defer unrelated old writes across tasks. Source risks and explicit lookups remain available. The database stays on schema 27.

## Session startup, phase reviews and file notices (1.4.77)

Codex waits briefly for a busy writer at startup, resume, compaction and prompt submission. Startup assembles context before checking scheduling eligibility in the background. Diagnostics distinguish event storage from context assembly. Phase reviews look up sources by case and file. Persistent contexts suppress duplicate file checks while retaining alerts for changed sources or files. Database schema 27 is unchanged.

## Worktree identity and tool input deduplication (1.4.76)

Git worktrees registered through a Windows directory junction can use the primary project installation. Unchanged file notices are shown once per persistent context while changed file versions can still surface. Same-operation tool callbacks reuse exactly equal sanitized input. Review and project archive reads retain the full evidence. Existing event rows stay intact. Update all hosts sharing the database before opening schema 27.

## SQLite maintenance and evidence correction (1.4.75)

Adds project storage reports, archival cleanup of diagnostics, compressed backups, and encrypted project archives. An explicitly invalidated event triggers revalidation of dependent evidence. Review checks the route, case and admission state before sending input. Existing databases stay on schema 26. Installation leaves cleanup and upload to explicit commands.

## Antigravity response completion and knowledge delivery (1.4.74)

Public responses retain their verified request and delivery version. Within a verified user step, new faults get lookup priority and identical historical failure cards are omitted after full delivery. Full cards and indexes retain evidence truncation markers, and the panel reports host execution errors separately.

## Antigravity public response recovery and history injection (1.4.73)

After an older trajectory step conflict, recovery requires a later public response tied to a verified native user boundary. Routine history uses compact indexes through progress updates and tighter context budgets. Compatible runtimes sharing SQLite can reuse their own initialization receipts. Stage delivery still requires matching terminal evidence.

## Antigravity stage diagnostics and compact history (1.4.72)

Antigravity distinguishes missing stage receipts, delivery-version mismatches, host errors, and missing public text. Sealing and local recovery require a valid receipt for the original delivery. Repeated routine history gets a compact index with its ID and revision, with periodic full summaries and normal delivery of error and risk notices.

## Stage receipts and worktree notices (1.4.71)

Codex and DSH bind stage review to the native parent turn and delivered task version. The matching Stop is saved before evidence processing so a local failure can recover the original receipt. File-risk notices for published knowledge are deduplicated per worktree, and notices deferred by the budget remain pending. Worker skills across all three hosts favor existing context, with reads and feedback as needed.

## Knowledge rechecks and worktree recovery (1.4.70)

Search returns a recheck index for changed sources, incomplete file checks, missing publication evidence, and references limited to historical phases. The original evidence remains available by ID. New working summaries omit thread-reference metadata. Hosts that share a database use one project health baseline with incremental rechecks after changes to publication or evidence. Worktree index rebuilds use the verified project identity, and a stale operation can clear a migration block when there is evidence its task ended.

## Codex linked Git worktrees (1.4.69)

A worktree with a verified Git registration uses the primary checkout's installation and knowledge store. File checks and operations use the current checkout. The worktree side panel uses its own project connection. Short acknowledgements like “确认推进” keep the previous retrieval focus.

## Project enrollment isolation (1.4.68)

Codex global discovery uses a lightweight connection exposing the panel entry and resources. Project worker MCP and automatic Hooks verify installation, workspace and host identity before creating Runtime. Worker requests recheck installation state. Normal Hook events in unconnected projects are silently skipped. Worker skills across the three hosts require explicit project enrollment and the current Hook binding for automatic memory use. Explicit source and CLI queries support the workspace selected by the user.

Apply the repair by updating active installations and reloading host connections. Verify the running connection version separately from the source version.

## Compact quick panel and explicit recommendations (1.4.67)

- **Simple by default:** show the knowledge count, one new-review admission status, and Browse / Recommended settings. Work observations, approval, usage, routing, frequency, technical details and maintenance sit under one collapsed Advanced settings entry. Unconfirmed capture, failed reads and uncertain settings remain visible.
- **Suggested, not applied:** preselect Light (at most 15 calls/day, 2 per batch) while separately labeling the current configuration. Viewing or choosing saves nothing; enabling and pausing both require explicit confirmation. Known unready routing blocks a new enable request. Stage review or token budgets retain their existing configuration rather than receive call-count presets.
- **Recovery and compatibility:** reopening an uncertain request retains its original choice, request ID and frozen snapshot. Changing project/chat resets UI choices. No budget, model, review or publication contract changes; no lock-holding process is terminated and the standalone browser is unchanged. Schema/protocol remain 25; indexes remain 7/3/1. Refresh DSH after updating; offline behavior checks are not live visual acceptance.

## Layered knowledge surfaces and explainable status (1.4.66)

- **DSH quick panel:** prioritize project counts, browsing and reviewer status. Show policy, new-review admission, model routing, budget and execution separately; missing values stay unknown. Fold usage, frequency and maintenance controls; keep historical units separate. Opening or refreshing starts no review.
- **Dialog and setting recovery:** a native top-layer dialog avoids composer clipping and provides focus, Escape and small-screen behavior. Inflight settings prevent accidental closing; an uncertain result can be closed and reopened in the same chat with its original request and frozen snapshot, rather than replaced with another request.
- **Standalone knowledge browser:** clearer overview, filters, record cards and reading hierarchy, reset filters and meaningful empty states. An outdated health snapshot is labeled instead of presenting only its old completed state. Offline styles support light/dark schemes, narrow screens, keyboard focus and reduced motion, with no remote resources or extra queries.
- **Compatibility and authority:** schema/protocol remain 25 and indexes 7/3/1. The read projection does not initialize a writable Runtime; review/publication confirmation and budget contracts are unchanged. Updating enables no administrator or history import. Reload the same profile; close existing standalone pages and reopen them from the plugin. Static checks and offline behavior tests are not live-host visual acceptance.

## Source-risk priority and plan continuations (1.4.65)

- **Prioritize source validity:** genuine conflicts, missing sources, unrecovered failures and blocked candidate/publication lineage on displayed work records receive priority before item limits. Ordinary file notices retain bounded rotation; normal source progress is not automatically classified as a risk.
- **Keep new references from displacing risk:** after fresh validation confirms a pending source risk, preserve the existing optional work budget for this output and defer new candidate references. Formal knowledge and its invalidation notices keep their existing priority. Total character budgets stay unchanged; a notice that cannot fit remains pending and unacknowledged.
- **Preserve focus for plan-only follow-ups:** subject-free phrases such as “proceed as planned” can reuse current-task retrieval focus. New subjects, negation, plan identifiers, versions and paths remain new input. Missing host input or a task switch cannot borrow an old query to resume work or permissions.
- **Compatibility:** schema/protocol remain 25 and indexes 7/3/1. The 100-exposure owner limit and 256-file scan cap remain. Updating enables no review/publication policy and starts no model calls.

## Pending notices and resilient file-check scheduling (1.4.64)

- **Reading does not acknowledge a notice:** candidate pagination, search and rereads retain queued risk notices until the complete notice is returned and acknowledged. Restored scope receives an accurate state-transition notice; version and owner checks still apply.
- **Describe this transition:** work source updates compare file states with the last actual display. A restored file is not mislabeled by a companion's already-acknowledged difference from original capture. Contradictory derived status and fingerprints receive conservative classification.
- **Bounded recovery:** malformed auxiliary file state degrades safely, invalid rotation ranks recover, and scheduling reads only auxiliary rows belonging to the current at-most-100 retained exposures. The 256-file scan cap and undelivered baselines remain.
- **Compatibility:** schema/protocol remain 25 and indexes 7/3/1. Updating changes no administrator, publication or directory policy, rewrites no historical text and starts no model calls. Live-host acceptance remains separate.

## File verification states and displayed-file checks (1.4.63)

- **Unknown is not confirmed drift:** an unlinked checkout cannot establish that the original file changed. Formal knowledge, candidate references and work indices retain an unverified marker. Actual drift, unavailable files inside permitted roots, and loss of verification scope after display still require rechecking.
- **Checks are separate from previews:** cards keep bounded file previews. Each conversation/agent retains at most 100 exposures with 32 file dependencies each; each work-history exposure-file scan checks at most 256 files with persistent rotation and same-scan path reuse. Changed files receive priority; omitted file facts do not advance acknowledgement baselines. A scope-loss warning that did not fit remains pending even after verification becomes available again.
- **Bounded failure and scale costs:** a dedicated project/conversation index supports diagnostic reads. Unchanged invalid configuration reuses a signature-bound failure result; file changes trigger validation again without restoring invalidated directory access.
- **Compatibility:** schema/protocol remain 25 and indexes 7/3/1. Updating changes no configured directory links, administrator or publication policy, rewrites no historical content and starts no model calls.

## Explicit file roots and bounded diagnostics (1.4.62)

- **Explicit roots:** local CLI changes require the current project identity and configuration version. Checkouts retain separate identities across capture, search, reads, candidate references and context coverage. Recovery cannot borrow newly added roots to reconstruct old facts.
- **Visible filtering:** an optional derived observation stores scoped counts and controlled reasons, never commands or file contents. Diagnostic failures do not roll back tool events or file capture. Missing observations in old databases are unknown, not evidence of zero problems.
- **Clear review status:** the page separates legacy/phase mode, explicit/default policy, new-review admission, budget admission and actual running state. Displaying status does not enable reviews or change publication policy.
- **Compatibility:** schema/protocol remain 25 and indexes 7/3/1. Internal recovery snapshots use version 2 while retaining version-1 reads; update shared-database hosts together. Installation adds no roots, backfills no history and calls no models. Real cross-directory use requires explicit root selection and separate acceptance.

## Delivery receipt diagnostics and visible input composition (1.4.61)

The independently loaded queue details inspect bounded receipt metadata for at most eight awaiting stages. They distinguish a current host Stop wait, a missing original receipt after a task boundary changed, pending local sealing and earlier session boundaries. Incomplete scan coverage stays unknown. The view writes no Stop, borrows no later task receipt and starts no review; basic settings add no receipt scan.

New stage batches freeze character counts for the visible instruction, source evidence, task, governance target, related material and shared transport, with response schemas measured separately. Reading metrics validates the small snapshot without reconstructing historical input. Characters are not provider tokens or billing and exclude hidden provider overhead; old or unverifiable snapshots stay unknown. All three hosts share the English/Chinese UI, while canonical signatures, format 11, budgets and publication permissions retain their contracts.

## Preserve small review budgets (1.4.60)

Public-delivery coverage instructions are rendered only when a case or phase-batch item actually contains that metadata. Ordinary review packets retain room for failure and final-feedback evidence at the existing budget. Canonical review rules, format 11, source checks and receipt semantics remain unchanged; this presentation fix introduces no model calls or new policy.

## Complete public-message groups and usage integrity (1.4.59)

- Stage capture keeps a bounded, verifiably complete public reply together when its segments fit the existing case budget. Longer or incomplete material carries explicit semantic coverage and read requirements; partial references do not imply a complete statement or independent validation. Review packet format is 11; database schema and publication protocol remain 25. Existing reviewed cases and protected failures are not rewritten or retried.
- Cache usage must be a subset of input both per turn and in totals. Contradictory provider observations remain auditable, are marked partial/conflicting, and retain existing conservative reservations. Cache is never added to input again; unreported usage remains unknown.
- Batch metrics and settings tolerate bounded malformed historical data. Unreliable counters are unavailable, valid neighboring records remain readable, and the panel explains usage conflicts. These read paths neither rewrite the ledger nor start reviews.

## Review admission and bounded tail batches (1.4.58)

- Administrator batch details show the frozen selection, recorded admission trigger, material coverage, outcomes and host-reported usage. Cached input is part of input; unreported usage remains unknown. Local diagnostics are excluded from model prompts.
- Phase settings offer an optional maximum wait (0–86400 seconds; 0 keeps the previous count-only behavior). With this enabled, an eligible non-status tail can run below the phase-count threshold on the next authorized scheduler wake. This starts no persistent timer, changes no existing policy, and never bypasses executor, budget, source or retry protections.
- Complete, consistent public-message segments can supply a bounded comparison query. Missing, conflicting, stale, unhealthy or oversized deliveries do not fall back to an older conclusion. This adds no success evidence or publication rights.
- Plans and handoffs are retained rather than skipped by keyword. Increasing the phase interval is an explicit user choice; cases in a batch keep separate sources and decisions.

## Work-history notices and output observations (1.4.57)

- Machine-generated file-tool titles gain readable projections from observed file links. Original text, source fingerprints, retrieval matching and unknown/protocol-complete/tool-success grades stay intact; a file operation is not a validated solution.
- Ordinary notices sharing the changed paths and current versions can merge despite different unchanged companion files. Source risks, evidence grades and restorations remain independent. Complete changed paths take priority; omitted paths and member IDs are not acknowledged. Initial observation baselines still detect later changes without proving that the source was read.
- Local `context_output_observations` retains the latest 256 newly assembled outputs per project/chat/agent: host, task and context boundaries, character counts, card kinds and fingerprints. It stores no prompt, title or body, invokes no model and adds nothing to model input. It does not determine recall or publication eligibility.
- Observation writes share the optional cache's short transaction. Missing tables, write failures or lock contention cannot undo authoritative exposure or risk notices. These records prove Runtime assembly only, not host acceptance, model reading/adoption, tokens or semantic relevance. Native AG/DSH receipt replays are outside the count; missing observations remain unknown.

## Read-only session snapshots (1.4.56)

`session_context` no longer acquires a `BEGIN IMMEDIATE` write transaction for a read. Account identity, context, parent task, fixed child assignment and execution status are read from one consistent snapshot, allowing an existing WAL writer to proceed. The query performs no exposure registration or implicit write. When it owns the snapshot, it rechecks this host's account epoch after releasing it and rejects a concurrent account change; another host's account change does not invalidate this host. Existing caller transactions retain their snapshot and ownership, and actual writes still use the original current-identity and version guards.

Tool parameters and response shapes are unchanged. Schema/publication protocol remain at 25, formal/work/semantic indexes at 7/3/1 and review packet format at 10. No automatic retry or model call is added, and review/publication policies are unchanged. Active installations require a separate update and verification.

## Lightweight status and knowledge-read contention (1.4.55)

`learning_status(view="summary")` now collects lightweight identity, admission, routing and separate project/global usage facts without first scanning full history, grouping events or sorting the review queue. It explicitly reports `queue_checked=false`; an unchecked queue is not a ready queue. Use `view="full"` for detailed diagnostics. Queue ordering looks up each problem's linked events by primary key; covering indexes support event-type and candidate-by-problem queries while preserving eligibility, ordering, fairness and failed-call protections.

Optional search cache/accounting writes yield immediately to another writer and restore the original connection timeout. Nonempty knowledge responses still require an atomic exposure receipt; empty results recheck context/epoch without a pointless write. Only knowledge search/read convert SQLite contention into an explicit `database_busy` tool error, with no knowledge result and no automatic retry. Other tool failures and identity conflicts keep their existing handling. Schema/publication protocol remain25, formal/work/semantic indexes7/3/1 and review packet format10. A source commit does not update active hosts or validate model outcomes.

## Preserve evidence before optional references in tight budgets (1.4.54)

Fixes a short-reference budget regression found by the full 1.4.53 CI run. Packing preserves actual evidence, critical feedback and existing role priority first. Optional short references are enabled only when the final character and phase-token budgets allow; otherwise full original IDs remain. User limits are not raised and evidence is not removed to make room for display fields. Single-case, history and outer phase checks follow the same rule, with the presentation choice frozen alongside the review snapshot. Original sources and public responses remain intact. An older model-projection assertion is updated while retaining the immutable-source check.

Database schema/internal publication protocol remain 25, indexes remain 7/3/1, and review packet format advances to 10. Failed and unknown calls retain their guards and are not automatically retried. Installed-host loading and live-model effects require separate acceptance.

## Short review evidence references and file-index presentation (1.4.53)

- **Reduce long evidence-ID copying errors:** reviewers can use short references for evidence visible in the current case. The runtime maps them exactly to original events before checking source, revision and authorization. Single-case, phase and authorized history reviews share this rule; sibling cases cannot borrow evidence. No fuzzy matching is used. Original public responses and failed-call records remain intact, with field-specific phase rejection paths.
- **Compact low-information file receipts:** automatic indexes present plain modification-receipt previews as concise file indexes. Incomplete-source labels appear when the budget allows; the read requirement and on-demand access remain. Original records, source health, risk and file-version notices remain; tool text is not promoted to success evidence.

Database schema/internal publication protocol remain 25, with indexes 7/3/1 and review packet format 9. Short-reference instructions count toward existing input limits. No additional model call or automatic retry is introduced; installed-host and live-model acceptance remain separate.

Offline acceptance: 492 checks across 35 modules passed on the final frozen source; Python 3.10 and 3.12 each passed 128 checks, and 125 runtime modules passed Python 3.10 syntax checks. Three-host sandbox installation, actual stdio MCP, a synthetic Hook and fixed-runtime short-reference roundtrips passed. No live model, old-review retry or production installation update was performed. These checks do not guarantee that a model will never emit an invalid reference.

## Stage wakeup recovery and file-notice coverage (1.4.52)

- **Keep durable stage wakeup intent:** when scheduling is enabled, the original Stop stores a request bound to its project, host and account epochs. The existing bounded background runner prepares batches and checks executors; synchronous Hooks avoid repeating this preparation. Later supported events can recover unacknowledged requests while retaining administrator controls, budgets, concurrency and protected-call checks.
- **Reduce repeated notices for one file version:** in a verified persistent context, only file paths and current versions actually displayed by a complete card establish ordinary notice coverage. Other old records pointing to that same observed version can be deferred without inventing their exposure receipts. Compaction, task and host boundaries revalidate coverage; source risks, counterexamples, revocations and restoration corrections remain separate.
- **Distinguish acknowledgements from useful reference:** an ordinary file notice containing only a complete, clearly identified write-success acknowledgement no longer directs the agent to empty reference material. Truncated sources do not qualify as complete acknowledgements, and originals remain explicitly readable.

Schema/publication protocol remain 25 and indexes 7/3/1. A pending wakeup or queued stage does not mean model review has started. This adds no resident service or offline wakeup guarantee and never unlocks failed or unknown paid calls automatically.

Isolated acceptance: all 471 checks across 29 affected modules pass on the final source; Python 3.10 and 3.12 each pass 77 checks, and 13 offline packaging checks pass. Three-host sandbox installations, actual stdio MCP entries and a synthetic Hook pass. The 3,992-check frozen full-suite run found an unnecessary ordinary-Stop wakeup, which was fixed and its complete module rerun in the final checks. Four packaging skips were covered separately; nine native symlink checks remain unverified due to Windows privileges. No live reviewer models or existing installations were used; live-host recovery still requires deployment acceptance.

## Tool-contract guidance and concurrent cold startup (1.4.51)

- **Guide correct tool selection and calls:** all 11 worker MCP tools describe parameter meaning, ID/version sources, actual defaults, conditional requirements, pagination, responses and side effects. Existing tasks require task ID and write version even with `new_task=true`; inspect `session_context` after a lost reply instead of blindly creating another task. Feedback retries preserve the original idempotency key and identical arguments.
- **Feedback has real effects:** `case_feedback` defaults to an unresolved counterexample when given a formal knowledge ID. Candidate feedback requires the exact displayed reference version, records a dispute and suspends automatic reference without proving falsity. Bound knowledge/history queries can write exposure or retrieval receipts without rewriting original material; they are not described as database-write-free.
- **Align actual host surfaces:** Codex/Antigravity share MCP definitions; DSH's nine common native tools receive matching guidance while retaining its existing 11-tool surface, validation and permission classification. Worker publication/revocation remain unavailable. No extra reviewer/model is introduced, but tool definitions are model input and the additional guidance is not zero-token overhead.
- **Repair reproduced CI boundaries:** cold initialization gets a separate finite five-second lock wait; ordinary SQLite busy handling remains 1.5 seconds and warm opens skip this lock. Readiness checks remain mandatory. Regression contracts cover observe-mode advice, small-budget cards, browser mocks and review deadlines. Normal Hooks have a ten-second outer deadline and Interrupt has three seconds; extreme cold starts may still hit the host deadline.

Schema/publication protocol remain 25, with indexes 7/3/1. Existing AG public-window capture gaps require separate acceptance; documentation changes do not prove recovery. Cloud CI, directory inclusion and external ratings are also verified separately.

Isolated acceptance: 259 of 263 integration checks passed; four skipped because build tools were absent (166.339 seconds). A separate offline build environment then passed all 30 checks (37.808 seconds), including those four wheel/sdist/export cases. Three-host sandbox installation integrity and actual stdio MCP entry checks passed (7.096 seconds), plus five contract checks against the exported native DSH definitions. No live models, existing-host updates or external regrading were started; these checks do not replace a new cloud CI run.

## AG public windows, file-index frequency and panel recovery (1.4.50)

Added 61 isolated cases. The final 232 targeted checks have no failures and two Windows symlink-permission skips. An earlier 1,355-test integration run had no failures and six skips; subsequent tail-window and old-stop fixes are covered by the final checks. Three-host sandbox installation, integrity and MCP entry checks pass without live reviewer-model calls. Existing uncommitted UI-installer changes are excluded from this acceptance copy and commit.

- **Recover from verified native input:** isolate user-boundary rewinds in the host's public export without sorting or merging old branches. A new invocation must verify conversation, host generation, native-input digest and step bounds before rebinding. Responses and stops still match that invocation's window. Without sufficient stop evidence, only public segments recover; phase delivery is not inferred. Unproven rewinds, conflicts and late deliveries remain capture gaps; user acceptance is never inferred.
- **Cover AG file-index repetition:** shared deduplication already shipped to all hosts. Codex/DSH use persistent inputs; AG ephemeral inputs cannot borrow that coverage. A separate exact-delivery cache now limits optional file indices containing only empty-error/protocol-completion summaries, with complete, verifiable source and file observations. First delivery, revisions, source changes, risks, task/native boundaries and compaction keep their checks. Ephemeral formal knowledge and candidates do not become permanent coverage. File cards omit empty error/protocol-only summaries while preserving readable originals.
- **Recheck panel access:** an initially unbound, valid single-project scope can reconnect read-only. Page activation can refresh a failed connection with a bounded request, without periodic polling or replaying uncertain actions. Registration and receipts are revalidated after asynchronous results so removed or switched projects cannot regain old controls.

These local mechanisms add no model calls. Complete native receipts do not prove public-text capture. Old frozen packets, failed paid calls, publication policy and host trust are not rewritten automatically. Schema/publication protocol and indexes remain 25/25 and 7/3/1; live-host acceptance is reported separately from offline tests.

## Review evidence compatibility and early task registration (1.4.49)

Isolated checks add 36 tests; the final 119 targeted regressions all pass with no skips. A broader 2,326-test run found one prompt-budget regression, fixed and covered by the final checks; seven tests skipped. That broader run is not reported as fully passing. Tests launched no live reviewer models and changed no real knowledge.

- **Compatible spelling for visible evidence:** administrators should copy `events[].id` into `evidence_refs` and fill problem identity/revision separately. Acceptance only canonicalizes an exact `problem_id@revision:event_id` from the current frozen case, matching revision and visible events. Wrong cases, revisions and out-of-packet sources remain rejected. Related history retains its separate batch authorization checks.
- **Preserve original replies and accounting:** normalization uses a working copy. Archived public replies, frozen snapshots, calls and usage remain unchanged. Eligible old replies still require explicit local revalidation; updating does not retry models, restore failed calls or rebuild old packets. Format guidance leaves existing semantic review signatures unchanged.
- **Register before execution or delegation:** workers may first read project rules and connection state. Register real new work before writing, executing or delegating; explicitly resume inactive work. Parent contexts without an active task receive a bounded, deduplicated conditional reminder. Ordinary questions do not create tasks, and previous tool events or child assignments are never reassigned to a new phase.
- **Guidance limits:** reminders cannot guarantee worker compliance or infer a new goal within an active task. The worker still explicitly registers genuine task changes.

Schema/publication protocol and index versions remain 25/25 and 7/3/1. No additional model calls or changes to administrator, publication or installation switches. Offline regression does not replace live host acceptance.

## Follow-up history filtering and phase delivery metadata (1.4.48)

Current queries and historical material share follow-up recognition. Old confirmations and restart-and-continue navigation no longer become automatic project facts; substantive Chinese queries, concrete facts, constraints, corrections and numeric acceptance criteria remain eligible. Original records and explicit requests for prior wording remain accessible. Neutral source-change notices stay independent.

Top-level `scope.result` is delivery metadata: updating it alone no longer increments the task contract revision or restarts its review window. Result snapshots retain their write versions; real goal, execution-scope and permission changes keep their existing isolation. This applies to future delivery and does not rebuild old review packets, retry failed model calls or change publication policy.

The DSH repository-root Bundle and explicit per-profile initialization remain directly installable. Installation enables no administrator, historical absorption or automatic publication. Isolated source and simulated-state installation checks do not replace live host/model acceptance.

## Governed work history and injection scope fixes (1.4.47)

- **Retired claims cannot return through history:** existing reverse event/case indexes connect work material to published conclusions. Matching full original text, an explicit complete conclusion sentence, or a clearly bounded original block stops automatic replay when disputed, revoked or superseded. Fresh chats, file lookup, compaction and task handoffs share this check. It compares source-linked literal material, not semantic guesses or every independent claim sharing an event.
- **Keep history inspectable:** manual reads and completed-section receipts retain governance risks. Previously exposed material gets a neutral update without repeating stale advice. Explicit restoration or counterexample resolution is rechecked. Comparison is bounded; incomplete checks are unknown. Original records and explicit governance requirements remain.
- **Business and formatting boundaries:** setting-name shortcuts also check Chinese business scope; inline conclusion/restriction labels no longer complete an unrelated topic. Original text, full conditions and useful prohibitive conclusions are retained.
- **Less repetition for assigned children:** changing a parent task preserves valid fixed-assignment child coverage. Actual compaction, assignment/host changes and risk notices keep their own invalidation boundaries.

Schema/publication protocol remain 25/25 and index versions 7/3/1; matching/ranking policies advance to 12/3. No additional model calls or changes to administrator, publication, budget or installation switches. Default lexical retrieval still has limited paraphrase coverage; sandbox metrics do not establish real-task benefits.

## Injection topics and settings in descriptive questions (1.4.46)

- **Exclusions do not complete a topic match:** automatic qualification and ranking use a separate topic projection. A record that mentions an issue only as an excluded use cannot qualify through that mention. Useful prohibitive conclusions remain eligible; nested conclusions cannot escape a parent restriction. Manual access and delivered excerpts retain original conditions and evidence grades.
- **Keep a concrete setting in a longer question:** a single CamelCase setting/API in a complete query can provide bounded relevance evidence when its full name appears in the positive title and other English business topics match. Generic tools, ambiguous multiple settings and truncated input cannot use this shortcut. Error, path, version and source checks still apply.
- **Consistent delivery channels:** formal knowledge, candidate references and work history share the rule. High semantic similarity cannot revive an exclusion-only topic match. Matching and ranking cache policies advance, reusing per-record analysis without additional model calls, injection budget or database index migration.

Default lexical retrieval still cannot guarantee paraphrase coverage. These rules do not replace model judgement or prove adoption. File-notice cooldown, administrator admission and publication scope retain project settings.

## Multiple-file notices and replacement of deferred results (1.4.45)

- **Compare each changed path:** distinguish ordinary changes from restoration using paths that changed since actual exposure. An unchanged associated file no longer disables the30-second cooldown; genuine restoration to the captured file state still gets a timely notice.
- **Deferred items do not consume slots:** filter ordinary cooling notices inside the existing bounded recall pool before counting public-message segments or applying the final result limit. Both the normal and request-fallback lanes keep useful unseen alternatives available. Database recall bounds and `max_items` stay unchanged.
- **Recheck at delivery:** compare current files against this conversation's actual exposure in the final context transaction. Old retrieval-time path decisions cannot acknowledge a new state. Unsent notices remain pending; source conflict, missing sources, denial and other risks retain their protections.

The30-second window only governs ordinary file notices. Administrator admission still follows the selected stage cadence and token budget, with bounded continuation batches for a large stage; stage-triggered review does not mean exactly one model call. No change to administrator, publication, budget or installation switches, no added model calls, and no schema/protocol/index version changes.

## Continuation focus and quieter source notices (1.4.44)

- **Keep the business focus:** subject-free continuations such as “是的继续推进吧” reuse a valid question or task. Requests containing new objects, paths, versions or negation retain their own meaning. This grants no execution authority.
- **Coalesce ordinary file notices:** matching current file observations can share one card with every source ID and revision retained. The first notice is immediate; subsequent ordinary changes to the same files are deferred for30 seconds without acknowledging unsent exposure. A later supported event rechecks the latest state. Source changes, conflicts, denial, missing sources, counterexamples and restoration to the captured file state bypass cooldown. Compaction and identity/task changes recheck scope; missing or malformed caches fail open.
- **Do not replay stale conclusions:** change notices use neutral titles and an explicit recheck instruction. File checks remain bounded metadata observations, not full-content hashing or a resident watcher.
- **Better stage comparisons:** remove generated retrieval labels. If the primary query finds no formal knowledge, try at most one complete short task/public-delivery query. Long, missing or incomplete sources are not guessed. Returned and actually displayed counts are separate; no-match is not a skip verdict or publication permission.
- **Preserve unknown tool outcomes:** some Codex Hooks provide only textual `tool_response`, without independent result status. These remain `unknown`; “exit code0” inside output is not structured success evidence.

No additional generative model calls. Schema/publication protocol25 and indexes7/3/1 remain unchanged. File-notice caches are discardable derived data; knowledge, events and publication policy are unchanged. Offline checks do not establish real-host acceptance.

## DSH GitHub installation and first-time setup (1.4.43)

- The repository root now exports a discoverable DSH Bundle and complete Python sources. Installing from GitHub requires no developer-generated receipt or fixed machine paths.
- `/learning-init <absolute project path>` explicitly creates a profile-local export and immutable runtime. First load only provides setup; after reload, integrity checks precede the existing native bridge. The terminal initializer also accepts an independent Python executable.
- Reinitialization uses the installer's existing upgrade checks and preserves knowledge, models, review and publication policies. Cancellation, failure or invalid receipts do not attach tool guards. Database and index protocols retain the1.4.42 baseline.

## Retrieval stability and sensitive-output hardening (1.4.42)

- **Monotone scan budgets:** interleave stable historical, lexical and recent candidate streams, then take a prefix. Raising the budget no longer rebalances away prior candidates. A query-stable indexed ID cursor removes population-dependent rotation and per-query COUNT/OFFSET; bounded selection still does not guarantee full-corpus nearest neighbors.
- **Keep hot-set capacity:** retain up to256 cache entries and evict only the overflow. Refresh recency sooner near capacity while preserving recent-hit write suppression at lower occupancy. This remains approximate LRU; results, provenance checks and metrics do not depend on retaining a cache entry.
- **Format-aware masking:** cover serialized JSON credential fields, quoted multiword credentials, standalone credential lines and explicit Basic authentication. Preserve public text and already-masked URL parameters. Unquoted free-form tails inside mixed commands remain ambiguous; masking is not a replacement for secret management.
- **Legacy output compatibility:** reapply masking before formal/work-history output, summary and evidence pagination, without bulk rewriting authority, source hashes or evidence grades. Affected old vectors fail their current document-hash check until explicitly refreshed; upgrading calls no embedding or administrator model.
- **Capture identity across upgrades:** verify full observations against the previous masking digest for calls recorded before upgrading, avoiding false input conflicts caused by changed masking. Retained evidence is unchanged; new capture and output use current masking. Actual input, permission and execution-phase changes still undergo the existing checks.
- **Pagination across upgrades:** restart unfinished work-history reads at `offset=0` after reloading. Masking can change displayed lengths, so old offsets cannot safely continue across versions. The current interface checks the record revision, not a caller's previous display cursor.
- **Shared upgrade:** schema/publication protocol remain25; formal/work/semantic indexes are7/3/1. Formal FTS rebuilds for the new projection, work FTS uses the existing bounded repair queue, and a recent-knowledge helper index is added. First open can perform local index maintenance. Update and reload all shared-database hosts together; model, publication, budget and retry settings remain unchanged.

## Retrieval coverage and lighter local maintenance (1.4.41)

- Precompiled redaction patterns and a short-string fast path retain existing sensitive-key, URL and redacted-marker behavior.
- The query cache retains a hard limit of 256 entries. Recent hits avoid cache rewrites, older hits refresh approximate recency, and overflow trims a batch to 224. Query metrics and authoritative revision/source checks remain.
- Optional semantic retrieval combines vector-validation passes. Small corpora retain full scanning; larger corpora combine a bounded lexical seed, recent records and a query-stable historical window. Diagnostics disclose truncation without claiming full-corpus nearest-neighbor coverage.
- A scan-policy change invalidates old query/context plans without rebuilding embeddings. Authoritative body hashes, SQLite FULL durability, administrator budgets and publication evidence keep their existing contracts.
- No additional model calls, inferred recovery proofs, NumPy dependency or default external connection. Database, protocol and index versions remain unchanged.

## Shared knowledge health check after upgrade (1.4.40)

After installation and reload, the new runtime automatically advances diagnostics on its first explicit project binding. The installer exports resources without guessing a database. Projects not opened remain pending; no resident scan service or administrator enablement is required.

- **One shared run:** the SQLite database keys progress by project ID and health-rule version, excluding host, account and installation path. Different projects/databases remain independent. Patches with unchanged rules reuse results; older rules cannot overwrite a registered newer run.
- **Bounded and resumable:** each project connection handles at most 12 records with a 75 ms execution budget. A short transaction commits observations and cursor together. Busy databases yield; later connections resume. Resource-limited checks are explicitly partial and cannot be interpreted as passing. An inactive project has no background completion guarantee.
- **Maintenance suggestions:** inspect current active formal knowledge for missing/unknown classification, missing purpose/evidence grades, unspecified applicability/limitations, exact duplicates, existing counterexamples and bounded direct-source evidence risks. Missing fields are suggestions, not proof of false content. No semantic reclassification, age-only invalidation, historical import, raw-chat/source scan, candidate scan or work-history scan occurs.
- **Visual, read-only observations:** expand Knowledge health check in the knowledge browser; `status` includes a cached summary. Reports retain checked revisions and timestamps. Manifest consistency does not prove unchanged source events; existing live read checks remain authoritative for retrieval.
- **No automatic governance:** only derived reports are written. Content, classification, evidence grades, activation, candidates, administrator queues and publication policy stay unchanged. No model is called; corrections and reclassification use existing revision/approval paths.

Schema/protocol25 and indexes6/2/1 remain compatible. Diagnostic storage is independent of the optional scheduler and adds no automatic model-context injection. A completed report describes bounded observations, not factual certification.

## Tool context, source caveats and budget choice (1.4.39)

- **Domain knowledge need not repeat a generic tool name:** queries with a clear business topic may treat exec_command/read_file as execution context. Material must independently meet the business relevance gate. Error codes, paths and custom tool namespaces retain complete identity checks. Tool-only overlap, business words appearing only in limitations, or a semantic score cannot bypass the gate. Tool-specific timeouts, permissions and standalone usage keep their named-tool checks.
- **Expose mixed-source caveats:** reads add source_caveat, evaluating unresolved failures separately for each publication source. Success in another source cannot repair them; these counts are not independent validations. Automatic delivery uses a risk-marked read index while manual content and evidence remain available. Notices and indexes are deduplicated; recovered sources do not raise stale warnings. Evidence grades, maturity and publication authority are unchanged.
- **Choose a workload budget:** defaults remain 2400 total / 600 shared characters. For competing formal and work records, merge the following fields into existing configuration to try 3600/600. Installation does not enable it automatically and delivery respects the configured hard cap. A larger cap does not add unrelated material to short requests. Long indivisible conclusions retain progressive reading rather than losing their conditions.

```json
{
  "injection_max_chars": 3600,
  "work_memory": { "max_context_chars": 600 }
}
```

- **Keep change-driven delivery:** new questions, source/revision changes and compression use existing checks. Persistent deduplication and ephemeral re-presentation remain distinct; no every-N-turn bulk injection or model call is added.
- **Compatibility:** schema/internal protocol 25 and indexes 6/2/1 remain. Matching-policy changes recheck cached query plans. Update and reload shared-database hosts together; existing model, administrator, publication and history policies are preserved. The budget candidate comes from synthetic experiments, not a real-task token or quality guarantee.

## Stale work summaries and automatic applicability (1.4.38)

- **Stop replaying stale work conclusions:** selection and final validation share the complete-summary health gate. Changed or unobservable files and incomplete file projections cannot expand an old statement. Acknowledging a notice does not validate the captured source again. Risk notices, ordinary indexes and healthy index upgrades remain; stale material is not cached as healthy.
- **A tool name is not the business topic:** an explicitly named generic tool still requires its full identity, but a shared tool alone cannot grant sparse recall or a semantic shortcut when the request has separate business terms. Tool-specific failures, standalone usage, exact error codes and paths retain their existing gates. Manual recall remains available.
- **Check explicit version conditions:** a bounded declaration grammar checks unambiguous only-applicable/excluded versions against a matching project manifest or an explicitly queried subject/version. Quotations, code, history, multiple components, ranges, contradictions and truncated text remain unknown; general prose negation is not guessed.
- **Revalidate all automatic lanes:** formal knowledge, enabled candidate references and work history share the check. Candidates use their complete original body rather than a short preview and are checked again before delivery. The new automatic filter does not widen existing manual-read restrictions; environment, file and concern protections remain.
- **Compatibility:** version 1.4.38 keeps schema/internal protocol 25, indexes 6/2/1 and the 2400-character total budget. The matching-policy change rechecks cached query plans; update and reload shared-database hosts together. No administrator/publication policy is enabled and no model call is added. Sandbox checks do not establish real-task token savings or quality gains.

## Conclusion boundaries, complete work cards and label equivalence (1.4.37)

- **Keep mixed-heading boundaries**: explicit conditions or versions at a different heading level from the conclusion retain the entire original document as an indivisible block. If it cannot fit, return an index. Ordinary parent headings, old attempts, code and multiple conclusions keep their ambiguity protections.
- **One topic gate for budget changes**: normal excerpts, smaller presentations and source-range coverage share the same conclusion selection rule. A smaller budget cannot replace a background-only match with an unrelated conclusion.
- **Fit one useful work conclusion**: ordinary work previews retain their 80-character default. The current context may offer up to 240 characters to one relevant, complete, healthy conclusion, only if its entire encoded card fits the existing 600-character optional pool and 2400-character total budget. Conditions are never cut. Candidates and risk notices retain priority; compaction handoffs remain at 160 characters, with manual search and pagination unchanged. Old short indexes can upgrade without repeated downgrade/upgrade delivery.
- **Compare only lossless labels**: one explicit leading `结论：` or `Conclusion:` label and a finite set of spacing forms may differ; all remaining text, title, scope, limits, evidence grade and metadata must match exactly. Reuse the existing knowledge ID/revision and append provenance. Original bodies, precise fingerprints and indexes remain unchanged. No semantic merging occurs; changes to numbers, negation, versions or conditions retain normal governance. Revocations, superseded revisions, counterexamples, candidate concerns and publication authority remain checked. Explicit visual approval retains its existing contract.
- **Upgrade shared installations together**: schema/protocol 25 and indexes 6/2/1 stay unchanged. The matching-policy update refreshes old query plans. Reload shared-database hosts after updating their cores; no administrator, publication or history option is enabled, no knowledge is rewritten, and no model calls are added. Sandbox acceptance is separate from real-task benefit evaluation.

## Conclusion-first excerpts and less question noise (1.4.36)

- **Organize supported conclusions during existing reviews**: administrator prompts use the existing `content` field for a reusable conclusion and necessary qualifications. Source statements remain `reported`; missing evidence is not filled in. Work summaries retain current status and uncertainty. No mandatory five-part template or extra model call is introduced.
- **Keep qualifications attached**: local selection favors a single explicit Chinese or English conclusion and its labelled conditions, limitations, corrections, verification, version or date. A block that cannot fit becomes a read-on-demand index. Code examples, multiple conclusions and ambiguous structures receive no conclusion promotion. Unstructured legacy content keeps its original excerpt behavior; arbitrary semantic conditions cannot all be recognized.
- **Reduce old-question noise**: automatic work history favors results, verification observations, user constraints and corrections. Unanswered questions and bare action requests no longer fill empty slots; bounded supplemental recall prevents question bursts from hiding older results. Explicit requests for past requirements or wording, manual searches, source/file notices and scoped compaction handoffs retain their contracts. A valid source is not proof of verified or currently applicable content.
- **Preserve existing decisions**: precise delivered source ranges still govern deduplication. Omitted text is never counted as fully delivered. Existing review receipts, bodies, publication authority and model settings stay intact; old knowledge is not rewritten or re-reviewed. The matching-policy update invalidates old query plans without changing schema/protocol 25 or indexes 6/2/1. Reload all shared-database hosts after updating the core. Offline checks do not establish real latency, token or quality gains.

## On-demand AG panel read recovery (1.4.35)

For status and diagnostics in a confirmed project, the AG panel uses a conservative refresh window to recheck its connection before reading. Workspace, conversation, account or governance identity changes stop reuse of the old state. Connection and read responses have bounded waits; late replies cannot replace a new project. Unknown network failures retain a manual reconnect option. Settings, archival and page-opening actions are never replayed automatically.

This change can update the standalone AG UI bridge while retaining the installed 1.4.34 core and existing Codex Hook definitions. Protocol25, indexes6/2/1, models, budgets and publication policies remain unchanged. It covers reproducible capability-expiry and wait boundaries; it does not establish that every previous connection failure was caused by expiry.

## DSH panels without a project (1.4.34)

An unbound DSH settings panel asks you to open the knowledge browser from an installed project conversation and keeps Refresh available. It no longer labels unknown state as zero knowledge or a disabled administrator, or shows project actions it cannot execute. Loading, read failure and unbound states have distinct English and Chinese messages. Temporary read failures preserve the last confirmed summary for the same scope.

This version includes the source recovery, project isolation and derived cleanup fixes from 1.4.33. Schema/protocol25 and indexes6/2/1 remain unchanged. Upgrades preserve model, administrator, budget and publication settings and make no additional model review calls.

## Recovered sources, panel scope and capture isolation (1.4.33)

- **Publication preserves recovered source health:** when a source cites its failure followed by valid recovery success, downstream lineage keeps that recovery assessment after publication. Success from another source cannot repair its failure. Identity, denial, conflict, missing sources, counterexamples and revocation remain protected. A matching-policy update invalidates old empty caches and context plans without scanning all knowledge or replaying reviews.
- **DSH isolates summaries during project switches:** the composer summary is bound to workspace and session, and a newly mounted panel validates its initial scope. Closing, switching, delayed reads or failed reopening cannot relabel A's summary as B's. Native host switching still needs separate acceptance.
- **Derived cleanup stays isolated:** pending cleanup runs inside the projection savepoint. A failed cleanup statement rolls back derived work while retaining the original event, denial and retry record. Unusable storage still fails explicitly; this does not promise commits through every database failure.
- **AG/Codex panels read on demand:** summary and debug reuse one database snapshot and common state, skipping unused full status, recovery and review activity. Installation, identity, account/governance epoch, capability and write-version checks remain; candidate counts and AG capture fields retain their host-specific meaning.
- **Compatibility:** schema/protocol25 and indexes6/2/1 remain unchanged, with no extra model calls or changes to existing review/publication policies. This fixes a specific recovery inconsistency; candidate eligibility, publication authorization and execution permission remain separate. Offline tests and query measurements are not real-model benefit evidence.

## Lighter panel reads and launcher diagnostics (1.4.32)

- **Dedicated DSH read path:** one database snapshot reuses administrator and phase status and queries only counters consumed by the panel. It skips duplicate full status, review activity and recovery details. Opening the panel does not create storage, register a project or resume reviews; detailed views remain available in Approval & settings.
- **Recoverable read failures:** local reads have time and query limits. The DSH UI explains failures in its selected language, preserves the last confirmed state for the same project and allows refresh. A status GET stops waiting after 15 seconds, including response decoding; late responses or responses from another project cannot replace the current display. Settings and model requests are never replayed by this timeout.
- **Pinned launcher diagnostics:** a missing configured file reports `configured_launcher_missing`; access denial has a separate reason. Explicitly update the command through `admin-configure`. Changing only the model or enabling review preserves the command; no alternate CLI is substituted.
- **Acceptance scope:** schema/protocol25, indexes6/2/1 and existing policies remain. This removes confirmed duplicate reads. The complete cause of the earlier native 10–13 second latency still needs a running-host retest; isolated improvements are not end-to-end savings.

## Routine checks, capture acknowledgements and phase backlogs (1.4.31)

- **Avoid routine-status reviews**: in an explicitly read-only status task, a complete, conflict-free and correctly paired `call_completed` result from a known Agent Learning status tool may be deferred locally. Its recorded outcome stays protocol completion. Unknown tools, truncation, running results, missing pre-events and uncertain attribution retain normal review.
- **Separate DSH turn completion from capture acknowledgement**: terminal and tool-result envelopes have stable capture identities. Unconfirmed persistence or responses retain a bounded envelope in the current bridge instance for limited redelivery. The receiver checks the original task, host and trajectory boundaries and returns confirmed receipts idempotently. Redelivery does not rerun business tools or old reviews. This memory queue does not survive host restarts or guarantee recovery of every lost event.
- **Explain phase backlogs**: eligible work and protected failed batches/phases in the current host boundary are shown separately. Recent complete public replies explain a missing task, missing explicit delivery or pending capture seal. Reading a page creates no phase, unlocks no call and starts no review.
- **Preserve policy**: schema/internal protocol 25 and indexes 6/2/1 stay unchanged, as do models, budgets, administrator and publication switches. AG long-trajectory and oversized-public-text limits remain; new complete delivery still requires separate real-task acceptance. Offline regressions do not establish token savings.

## Administrator wait attribution and AG delivery adaptation (1.4.30)

- **Historical protection is not a global stop:** distinguish calls affecting the current review policy, host, problem revision and phase from retained historical attempts. When no new work is ready, show historical protection separately. New tasks retain normal admission; old calls and unknown usage are not reset or retried.
- **One explanation for scheduling and UI:** administrator settings, scheduler summaries and all three host panels share the scope decision. Other hosts, old per-case work and stale “model started” observations no longer imply current execution. `queue_blocked_by_protected_calls` explains the current queue and grants no retry permission.
- **Use the actual AG Hook contract:** App 2.23 does not promise `finalModelOutput` on Stop. For subsequent new invocations, a clear, fully idle termination can trigger a fresh read of the explicitly supplied trusted public transcript instead of relying on that optional field.
- **Strict recovery boundaries:** require the same conversation, host generation, task, input window, final invocation and stable file, a complete public response matching the associated Post record, and no later user or pending tool. Missing proof retains partial public history with an explanation. Old Post responses are not simply promoted; completed old receipts are not rewritten.
- **Keep audits, reduce repeated presentation:** automatic context prefers a complete delivery over its explicitly linked partial response only when short text is identical and source/file checks are healthy. Manual access keeps both records. Long segments, truncated material and different boundaries are not merged by this rule.
- **Preserve authorization:** no extra model call, schema/protocol 25 and indexes 6/2/1 remain. Administrator and publication policy, old failure locks and usage stay intact. Old calls lacking the new window proof are not backfilled; acceptance of a new native delivery is separate.

## Automatic-context noise and follow-up focus (1.4.29)

- **Fewer old delivery claims for generic actions:** inspect the original prompt before scoring removes request words. A definite delivery-status snapshot with only `reported`/`model_reported` support cannot qualify merely through generic install, push or test words. Guides, constraints and ambiguous material retain the existing gates; history is not declared incorrect or expired.
- **One rule across channels:** formal knowledge, work history and enabled candidate references share the automatic gate. High semantic similarity cannot bypass it. `match.auto_exclusion_reason` explains exclusions; manual search and reading remain available.
- **Keep the current focus:** whole action-only follow-ups such as “continue optimizing” reuse a valid current query. Requests naming SQLite, a path, a version or another subject still start a new query. Without a valid focus, generic old requests do not fill context. Search continuity grants no task or execution permission.
- **Preserve independent recovery:** explicit historical versions, delivery history, errors and files retain their existing recall gates. Strict current-task compaction handoffs, source updates and file notices continue through their own boundaries.
- **No extra model or migration:** concrete questions skip the new status classifier. The match-policy change invalidates old query caches without rebuilding FTS. Schema/protocol 25, indexes 6/2/1 and model, administrator and publication policies remain. Offline noise reduction establishes no real token return.

## AG panel reconnection and page restoration (1.4.28)

- **Recovery stays reachable**: after a previously connected panel fails, a separate Reconnect button and localized notice remain available. Business controls stay hidden until the connection is verified again.
- **Use current host context**: reconnect reads the current conversation and sole workspace from the host, then applies the existing installation and fingerprint checks. Stale responses cannot replace a newer project.
- **No action replay**: reconnect reads state; it does not replay debug, settings, archival or model work. An uncertain write requires checking the current state before any further user decision.
- **Restore the page lifecycle**: hiding clears the connection; restoring rechecks host context. Hidden pages do not initiate workspace queries.
- **Update the global UI bridge separately**: only AG sidebar frontend resources changed. Existing 1.4.27 cores can use `install-ui --upgrade` for the registered global UI without replacing Codex/DSH cores or reviewing unchanged Hooks. Project-local Sidecars update with the core. Complete public delivery still requires host evidence.

## Exclude current AG input and bound native DSH summaries (1.4.27)

- **Do not recall the current request as history:** after capturing or reusing a public AG request, pass its canonical source ID to retrieval and exclude its work index and long-message segments. The request remains stored and relevant earlier history stays available. No text-based history deletion or completed-receipt rewrite occurs; the fix applies to subsequent fresh calls.
- **Keep native output compact:** DSH uses compact JSON for `learning_status(view="summary")` on both normal execution and syntax recovery. Omitted view, full status and other tools retain their formatting; programmatic results stay available to the UI.
- **Count escaping and non-BMP characters:** the summary `{content,isError}` envelope is capped at 3000 UTF-16 units. Host-generated call IDs and transport fields are outside this budget; units are not tokens. Only rendered content enters the model message, without a duplicate programmatic value.
- **Compatibility and acceptance:** schema/internal protocol 25 and indexes 6/2/1 are unchanged. Administrator, model, publication and failed-call permissions remain. Partial AG responses are not complete delivery; isolated regressions and model-free entry checks do not establish real-task acceptance.

## Compact DSH diagnostics and AG public records (1.4.26)

- **Expand diagnostics when needed:** `learning-debug` prefers `learning_status(view="summary")`. The MCP summary result, including escaping, is capped at 3000 characters without a duplicate structured body. Project/global usage, effective administrator admission, routing and unknown usage remain distinct. No arguments or `view="full"` retain the complete status; private UI snapshots remain intact. Characters are not platform tokens.
- **Accept both native AG record paths:** only an explicitly supplied `transcript.jsonl` or `transcript_full.jsonl` in the same trusted conversation directory is accepted. No sibling-file scan is performed. Only recognized public input/response fields are retained; file identity, invocation window, scope and read budgets still apply.
- **Separate records from delivery:** a matched Post response can become partial work reference. Without a complete public Stop and reliable delivery attribution, an earlier Post is never promoted to complete delivery or used to start phase review. The UI separates input, response and delivery coverage; upgrades do not backfill completed old receipts.
- **Do not invent a missing focus:** missing, truncated or unattributed AG input cannot act as a continuation of the old query. Automatic context no longer selects another conversation's recent history by time alone when the current question is absent. Real faults, explicit task goals, current-conversation file hints and invalidation notices remain available; manual search is unchanged.
- **Compatibility:** schema/internal protocol 25 and indexes 6/2/1 are unchanged. Installation changes no administrator, model, publication or failed-call retry policy. Offline checks do not establish native-host acceptance or task gains.

## Review recovery, retrieval noise and card summaries (1.4.25)

- **Distinguish pending work from selectable batches:** administrator settings explain selectable batches, previous failures and blocked stages for the current project/host. Historical review keeps its separate batch authority. Failed and unknown-result calls are displayed separately while preserving unknown usage and old locks. Saved replies can be locally rechecked; a new model attempt still needs explicit confirmation, never an upgrade-triggered retry.
- **Prefer substantive topic matches:** formal ranking considers title/body topic coverage; working history downranks recognized patch-success acknowledgements and adds bounded recall for earlier public explanations. Explicit patch, path and error queries remain supported. Version strings do not establish staleness or expand automatic injection authority.
- **Keep card output small for the model:** text and structured results share a summary capped at 3000 characters, excluding repeated budgets, full policies and batch lists. The UI retains full state, button capabilities and version snapshots in its private channel; native menu results still carry no model-visible body. Characters are not platform token usage and establish no savings percentage.
- **Compatibility:** schema/protocol 25 and indexes 6/2/1 remain. Models, accounts, publication policy and real failed records are preserved. Ranking cannot supply knowledge that has not been organized, and offline checks do not establish a successful real administrator review.

## Administrator launchers and protocol checks (1.4.24)

- **Follow the current Codex desktop backend:** on Windows, the default bare `codex` command and the plugin's exact HTTP preset use bounded current-process ancestry when `CODEX_CLI_PATH` is absent. This avoids an older PATH CLI lacking the desktop's model. Background dispatch carries a bounded backend identity snapshot, rechecking the original backend process and file after the Hook exits. Explicit paths, custom arguments and host hints remain authoritative. No version-directory scan or newest-file selection occurs. An identified backend that becomes invalid stops the launch; without an identified host, PATH behavior remains. Independent terminals may need an explicit launcher.
- **Read CLI help from either output stream:** standard help probes accept stdout or stderr only after a successful exit, within the size limit and with all required flags. DSH SDK probes still validate stdout JSON separately, keeping diagnostics out of the protocol.
- **Separate installation from model readiness:** ordinary Antigravity Hooks, MCP and the App panel do not require a separate CLI; automatic review requires official `agy`. Version/help checks launch no model and do not verify authentication or a real review. Upgrades do not change models, unlock old failures or enable administrators/publication.

## Follow-up retrieval and review failure diagnostics (1.4.23)

- **Keep the business focus**: action-only follow-ups such as “continue testing” reuse a valid business query, then the current task goal. Without a business focus, unrelated recent history is not injected. Prompts containing a subject remain new queries.
- **Bounded, private diagnostics**: recognized machine fields and narrow known error templates produce fixed authentication, quota, model, schema or argument categories before temporary output is removed. Unknown errors stay unknown; raw errors, credentials, paths and private reasoning are not retained. Text does not establish an HTTP status or authorize retries.
- **Separate terminal events from replies**: recovery and debug views distinguish completed, failed, cancelled or conflicting protocol events, collected review replies and process exit codes. A terminal event does not mean a reply was accepted. Missing fields in older attempts remain unknown; usage, locks and local recheck authority are preserved.
- **Compatibility is unchanged**: schema/protocol 25 and indexes 6/2/1; no administrator, history or publication policy is enabled. Offline simulations do not establish that earlier real model failures have recovered.

## Review frequency, context coverage and boundary protection (1.4.22)

- **Review actual work:** local reuse of old evidence-wait receipts does not bypass stage frequency. Real continuation items still progress. Bounded pending-batch scans use actual request reservations so an oversized batch does not pin a smaller admissible batch. Project/global budgets, unknown-call locks and concurrency safeguards remain. Merged usage is validated again; conflicting usage retains its reservation.
- **Separate index and body coverage:** an index card cannot suppress a later excerpt. Coverage follows actual original-text intervals, including query windows and head/tail clipping. Equal lengths do not imply equal content. The cache stores fingerprints and intervals, not evidence text.
- **Keep file notices independent:** exposed formal knowledge retains bounded, rotating source-file notices even when optional work-history context is disabled. A new file version is acknowledged only after a complete notice fits. Optional storage failures do not roll back other knowledge or source notices. Checks observe size/mtime metadata, not content equality.
- **Recover confirmed checkout identity:** use original jobs, checkout records or trusted original working directories. Unknown identity remains pending instead of being assigned to another checkout, without pinning recoverable requests behind it.
- **Align host and invalid-input boundaries:** fixed DSH installations validate native-tool calls against the trusted session workspace; dynamic installations keep their existing contract. Native reread is declared. Invalid Unicode evaluation results retain executed attempts as invalid observations and unreported usage stays unknown.
- **Compatibility:** schema/internal protocol 25 and formal/work/semantic indexes 6/2/1 remain unchanged. Installation does not enable administrators, historical review or publication. Update shared-database hosts together and reload. Offline checks do not establish live-host coverage or task benefit.

## Recovery state, review progress and consistent receipts (1.4.21)

- **Seal after recovery:** distinguish completed, not applicable and deferred capture. Disabling work history retains pending long public messages and failed captures for later recovery. Complete short public replies can use their original event without making the optional index a stage dependency.
- **Preserve file identity:** explicit rebuilds reuse confirmed original file links. Missing original working directories do not become paths guessed from the rebuild directory.
- **Keep scans and admission consistent:** comparison changes preserve a bounded scan's cursor and trigger a recheck after its tail; source and configuration changes restart immediately. Stage admission, dispatch and claim check the actual request reservation against both project and global token budgets. Legacy fixed reservations, unknown-usage accounting and concurrency safeguards remain.
- **Retain receipt limitations:** short read receipts preserve incomplete observations, partial coverage and automatic-use restrictions. A completely returned section does not prove a complete original observation. Invalid evaluation fields retain the attempt as an invalid observation, with unreported usage unknown.
- **Align DSH project panels:** after validating the actual working directory against the installation, root and subdirectory operations share one project panel identity. Stop feedback reflects the actual result.
- **Compatibility:** schema/internal protocol 25 and formal/work/semantic indexes 6/2/1 remain unchanged. Installation does not enable administrators, historical review or publication. Live host coverage, token costs and task benefits require separate acceptance.

## Read-only isolation, conditional handoffs and faithful recovery (1.4.20)

- **Separate DSH lanes:** model tools and read-only commands manage only read-only instances. Human status returns no capability links; operator panels retain approval and project-instance controls.
- **Preserve conditions after compaction:** isolated segments of a long public message cannot become a complete task handoff. Ordinary segment search/read and complete short handoffs remain available.
- **Retain original observations:** freeze at most 16 file targets and metadata at the original callback. Automatic recovery, stage sealing and explicit work rebuild share the snapshot and success confirmation. Legacy retries without original metadata remain unknown/incomplete; affected work records are not automatically injected.
- **Keep review scans progressing:** unrelated new chats do not reset old case scans. Actual source-model, account, executor, profile and backoff changes still invalidate affected checks.
- **Finite evaluation output:** isolate invalid extreme inputs; overflowing aggregates retain original observations, return null with a reason and disable only the affected comparison. Normal report formatting remains compatible.
- **Compatibility:** schema/internal protocol 25 and formal/work/semantic indexes 6/2/1 remain unchanged. Update shared-database hosts together. Installation does not enable administrator, historical review or publication policies; no real token or task-benefit improvement is inferred.

## Retrieval, capture recovery and review scheduling (1.4.19)

- **File identity and handoffs:** retain complete Unicode paths and dotfiles; fenced code inside lists cannot become a handoff constraint. Incomplete long-query identity still blocks automatic injection.
- **Recover captured observations:** retain the original event and trusted working directory when a derived projection fails. Later writer callbacks retry bounded local work with backoff, without scanning old chats or calling models. Lexical migration rebuilds at most 16 queued work records per callback; `index_rebuild_pending` and `capture_repair_pending` expose separate queues.
- **Avoid repeated work:** completed section reads return short receipts after live source, file and context checks; use `reread=true` for the text. Read-only menu discovery shares installation inspection within one request; subsequent requests and writes check again.
- **Consistent review progress:** resume bounded legacy scans, rotate all three hosts fairly, and admit stages using their actual reserved request budget. Single-case and historical review keep their own admission checks. Current-equivalent revisions may merge sources; revocations, counterexamples and outdated content remain protected.
- **Recoverable UI reads:** DSH separates read-only, review and administrator browsers and case-sensitive project identities, with tracked concurrent startup. Knowledge-page reads have a 15-second total deadline; uncertain writes are never replayed automatically.
- **Compatibility:** schema/internal protocol remain 25; formal/work/semantic indexes are 6/2/1. Update every shared-database host together. Installation preserves administrator and publication policies and adds no model calls. Offline timing and response characters do not establish real token savings or task benefit.
- **Separate artifact measurements:** optional `artifact_metrics` freeze performance, memory or quality metrics, units, methods and acceptance criteria, requiring artifact and measurement evidence fingerprints. Each arm is reported separately; unknown or mismatched conditions do not pass, and model wall time/tokens are not artifact performance.

## Current-task handoff excerpts and work-history pages (1.4.18)

- **Prioritize useful background:** After real compaction, the current-task handoff selects complete original constraints, pending work and corrections, with an excerpt of at most 160 characters inside the existing 600-character optional pool and 2,400-character total budget. Conditions travel with their paragraphs or list items; if a complete group cannot fit, only the identity index is returned. Existing task, assignment, checkout and source checks remain in force.
- **Keep excerpts separate from complete reads:** Omission markers and `read_required` remain. Selection creates no new facts or model summary and establishes neither complete original output, model reading, verified conclusions nor execution permission. Original records and full paginated reads remain available.
- **Use small pages for more content:** Paginated responses shorten repeated preview metadata and mark omissions. Every page still checks live sources and file state, measuring the actual JSON-body character budget for Chinese and escaped characters. A complete large page retains its original response shape when it fits; section completeness and `reread=true` rules are unchanged.
- **Preserve compatibility and validation limits:** No model call, administrator, history processing or installation switch is added or enabled. Schema/protocol remain 25 and indexes 5/1/1. Offline pagination and selection checks establish neither live-host latency nor net token gains, and do not establish the cause of differences in earlier version comparisons.

Isolated 1.4.18 validation: 497 checks on Python 3.14.7, with 496 passing and one Windows symlink-permission skip; no failures or errors. All three exports and their actual MCP entries passed. The same synthetic evidence and harness, repeated in both version orders, reduced a 1,024-character budget from 40 pages / 40,850 response characters to 15 pages / 15,200 characters with identical reconstructed content; a complete large page retained its shape and size. The handoff fixture now includes the previously obscured constraint while total card output changed from 569 to 561 characters. These offline results use no real model and do not explain the full latency difference in the earlier experiment.

## Antigravity routine-stage classification compatibility (1.4.17)

- **Check the same-turn public request:** Only complete Antigravity input-coverage diagnostic metadata that can be checked against an already stored public request from the same turn participates in local routine-stage classification. A new diagnostic event alone should not send a pure connection check to AI review.
- **Keep routine classification narrow:** Missing, truncated, ambiguous or mixed business-task material follows normal review. Diagnostic metadata is not new knowledge and establishes neither a complete reply nor task delivery.
- **Preserve existing boundaries:** Local classification adds no model call. Version 1.4.16 automatic-context coverage, budgets and permissions remain unchanged; schema/protocol stay at 25 and indexes at 5/1/1. The live Antigravity stage workflow still needs host acceptance.

## Automatic-context coverage and stable deduplication (1.4.16)

- **Record complete output only:** A disposable, bounded automatic-context fingerprint cache (policy 1) records only cards actually rendered in full. Existing exposure audits do not backfill coverage, and manual pages do not imply complete coverage. Neither exposure nor coverage proves model reading.
- **Avoid resending after progress-only updates:** Published knowledge, candidates and working history can reuse coverage across turns in the same trusted context. A progress-only task `write_version` change no longer invalidates stable deduplication. Execution checks, CAS and file hints retain their original `write_version`; deduplication never extends permissions.
- **Suppress strict duplicates only:** Within one channel, coverage reuse requires identical sources, exact material, applicability, evidence level, publication tier and file state. This is not paraphrase merging: changed negation, numbers or conditions remain distinct. Source-risk notices operate independently of the cache.
- **Limit cross-channel coverage to complete source statements:** Only a `reported source_reference fact` whose body, conditions and metadata were actually sent in full can cover a complete `reported public_summary` with the same source, source version and identical full text. Additional facts, truncation, different evidence levels and verified solutions remain distinct. A candidate title card is not a sent body.
- **Track complete on-demand reads separately:** After every page of one work-history section has been returned, progress-only updates can reuse a short receipt. `reread=true` still requests explicit rereading. File, source, task-revision or context-boundary changes require fresh checks; complete output is not proof of model reading.
- **Recheck changed boundaries:** Actual compaction, task revisions, assignments, host or checkout scope changes recheck and restore eligible context. Antigravity ephemeral contexts do not reuse coverage across invocations. Missing or expired cache entries may render again; audit records never become proof of model memory.
- **Keep budgets and permissions:** The default 2,400-character total and 600-character optional pool remain unchanged, with no extra generative-model calls. Schema/protocol stay at 25 and indexes at 5/1/1; coverage is not authoritative knowledge. Administrator, candidate-reference and publication defaults remain unchanged. No real-task savings ratio is claimed.

## Separate problem retrieval from compaction handoffs (1.4.15)

- **Keep problem-identity checks for long input:** If a prompt or its key identifiers exceed the complete-scan limits, automatic formal-knowledge and candidate problem recall remains blocked. Selecting a few keywords cannot bypass this protection; explicit searches remain available.
- **Recover background after actual compaction:** When problem recall is unsafe, actual compaction can still examine at most 20 handoff candidates and select at most one healthy, complete public handoff from the same project, checkout, conversation, agent, explicit task revision and assignment. These boundaries are never widened. No explicit task means no guessed handoff. Ordinary Antigravity ephemeral invocations do not count as compaction.
- **Prioritize within the existing budget:** Risk notices and formal knowledge come first; candidates retain their existing optional pool. A safe query with a clear work match keeps the most relevant record first. When more than one work slot is available, reserve at most one for the current handoff before adding ordinary records. A single slot favors the relevant match; without a match, try the handoff. An unsafe query attempts only the handoff, with no problem matches. Published knowledge or candidates may exhaust the budget, so handoff delivery is not guaranteed. Its card uses `task_handoff` for current-task background, not a verified solution or execution permission; public claims remain `reported`.
- **No extra model call:** The existing 600-character optional pool, default 2,400-character total budget, deduplication, final source rechecks and file-state checks remain in force. Administrator, candidate-reference and publication defaults stay unchanged. This change alone establishes neither live host acceptance nor token savings.

## Automatic work-history selection and phase recovery (1.4.14)

- **Less low-information context:** Known metadata-only successful write receipts remain searchable but are omitted from new automatic references. Among equally relevant matches, public constraints, phase reports and verification observations take priority. A bounded second lane avoids receipt congestion.
- **Current-phase recovery:** After actual compaction, a complete public handoff from the same checkout, conversation, agent, task revision and assignment can supplement current matches and risk notices. Ordinary Antigravity ephemeral invocations are not compaction. Public claims retain their reported evidence level.
- **Preserved change notices:** Previously exposed receipts still notify when their sources or exposed files change. Exposure is recorded only for complete rendered cards. Exact acknowledgements reuse the current query; polluted old acknowledgements fall back to the task goal. Domain-bearing prompts remain new queries.
- **Bounded original excerpts:** Query-aware previews select existing text and mark truncated tool projections. Progressive reads, source governance and the existing 600/2,400-character budgets remain in force. This adds no generative-model call.

## Candidate references and saved-response recovery (1.3.0)

- **Opt in per project:** Open Administrator settings → Unpublished candidate references. This default-off setting is independent of model review and publication. Each frozen historical batch has a separate reference permission; enabling it does not scan or review new sources.
- **Small indexes, progressive reads:** At most one 400-character candidate card shares the existing 600-character optional pool with work history, inside the default 2,400-character total context budget. Cards state that they are unpublished and include an evidence level and read requirement. `candidate_reference_read` pages through an exact content/source version. Local retrieval adds no generation-model call; material included in model input still uses tokens.
- **Source checks and feedback:** Rejected or deferred candidates, changed case revisions, conflicted/missing sources, linked revocation or disputes, changed file metadata and known incompatible environments are excluded. Published candidates redirect to formal knowledge and cannot revive a revoked entry. File checks use recorded size/mtime, not complete content verification. `candidate_reference_feedback` records reported concerns against a displayed version; operators can resolve concerns with an explicit reason in candidate details. Later supported events notify exposed conversations; an exposure does not prove the model read it or erase earlier context.
- **No circular verification:** Public replies may carry a same-task possible-influence link to displayed references. This is not proof of adoption. Restatements alone cannot provide independent evidence for automatic publication. New tool observations must still support the actual target conclusion; repeated sources do not become independent validation.
- **Recover a saved review locally:** New runs retain a bounded, sanitized public structured reply before acceptance, with machine-readable rejection reasons. No private reasoning or full execution logs are retained. Eligible daily/stage reviews use the local-revalidation action; historical replies use a separate explicit saved-batch-response action described below. Eligible results may publish under existing, currently valid permission. Original call state, usage and retry locks remain intact. “Allow one retry” remains a separate operation that may use model quota. Deleted replies or old outputs lacking the required frozen snapshot cannot be recovered this way.

Codex/DSH persistent delivery and Antigravity ephemeral delivery keep their own deduplication semantics. Compression rechecks current eligibility. Candidate-index failures omit this optional channel while formal knowledge remains available; identity and task failures still reject. Installation and upgrades never enable references or rerun old reviews automatically.

### Flow corrections and efficiency (1.3.1)

- Successful local revalidation reconciles scheduler and UI state through acceptance receipts. Original failed attempts, tokens and execution time remain intact, with local recoveries counted separately. Accepted calls cannot regain model-retry permission.
- Evidence-incomplete stages rotate through a bounded scan; each member's comparison packet is read once per pass. Candidate derivation checks reuse visited nodes and limit total work, omitting a reference when its limit is reached.
- File/environment changes for displayed candidates queue durable warnings until the output budget can carry them. Disabling work history does not disable provenance. Dismissing a counterexample needs an additional healthy observation; failed, unfinished or denied tools cannot provide its sole support.
- New equivalent publications cannot evade revocation, superseded knowledge or unresolved concerns. Manual approval and automatic publication share the underlying governance barrier; explicit revision, restoration and counterexample handling retain their separate entry points.

These checks enforce known workflow boundaries, not the truth of arbitrary natural-language claims. Actual model latency, token savings and task benefit still need real-task comparisons; offline regression does not replace host acceptance.

### Historical saved-response recovery (1.4.0)

Open **Approval & settings → Administrator settings → Failed reviews**, select an available **Accept this batch’s saved response (no model call)** action, enter a reason and confirm:

1. **One exact output:** Check the call, frozen batch, source versions and public-response digest under a separate short lease. This scans no material, starts no model and does not resume historical organization.
2. **Confirm boundary changes:** User pause, cancellation, deferral or account/governance changes need additional acknowledgement. Active workers cannot be displaced. Changed evidence or comparisons reject the saved response; confirmation cannot replace new evidence.
3. **Separate result access:** Exact recovered candidates can be inspected and approved in smaller groups. Access is bound to their bodies and sources and grants no access to unrelated candidates or model execution. A later pause, cancellation or boundary change invalidates it; explicitly reconfirming access from recent reviews reopens only those results, without extracting them again.
4. **Keep publication separate:** The default saves accepted results only. Publication additionally requires original batch-reference publication permission, a matching current policy and a separate confirmation in this request. Otherwise use candidate approval. Historical statements remain `reported`; candidate injection references have a separate switch.
5. **Preserve receipts and accounting:** Repeated requests replay the original receipt; rejected acceptance rolls back. Original attempts, reported tokens, batch budgets and retry locks are retained. Missing output or frozen snapshots produce an explicit reason, never an automatic model rerun.

Version 1.4.0 offline flow regression on Python 3.10: 2,050 checks, 2,047 passed and 3 platform-dependent skips, with no failures or errors, in 574.443 seconds. Another 51 focused checks passed on Python 3.14. Three-host isolated exports passed installation-integrity, simulated Hook, MCP and visual-resource checks. Tests enabled no real host or paid model and do not establish real-task speed or quality gains.

### Keep pure status checks local (1.4.1)

- In stage mode, narrow local rules recognize explicit Agent Learning connection/status requests whose public replies contain routine status only. Original evidence stays available as **retained locally; some material remains unreviewed**, without a standalone administrator call. After partial coalescing, only the remaining material is held; the whole stage is not counted as reviewed. Existing evidence-wait receipts keep their evidence-wait status.
- Normal work takes priority. Deferred material from the same executor may fill remaining batch capacity, subject to existing frequency and token limits. Unready normal work cannot justify a routine-only call.
- Administrator settings and all three host panels show a separate retained-stage count. Use **Check and continue** on the administrator page to request review, still subject to identity, unknown-call locks and budgets. Reading status never schedules work or calls a model.
- Fixes, professional conclusions, project facts, independent cases, counterexamples, abnormal or unknown tools and partial sources keep normal review. New cases and source changes trigger reassessment. A bare “continue checking” cannot establish routine intent; mixed installation and upgrade stages remain eligible for review.

Local classification uses no generative model. Later batches or explicit review may use platform tokens. Actual savings depend on the workload; isolated simulation cannot establish a real-task savings percentage.

Version acceptance in isolation: 888 review/publication/recovery checks passed on Python 3.10 (235.854 seconds), and 140 compatibility checks passed on Python 3.14 (39.119 seconds): 1,028 total, with no failures or errors, including 21 local-deferral flow checks. Three-host export checks passed installation, simulated Hooks, MCP and visual resources (14.875 seconds). Tests did not update active installations, enable real hosts or call paid models, and do not establish actual model latency or savings.

### Review, publication and recovery fixes (1.4.2)

- **Separate public statements from tool results:** Observable public text from all three hosts is recorded as `reported`. Source checks can read complete legacy native messages without rewriting historical records or treating statements as verified conclusions. Partial, truncated or ambiguously attributed sources gain no automatic-publication permission.
- **Carry source risk through publication and injection:** When an upstream candidate is rejected, deferred, disputed or invalidated, downstream candidates relying only on its retelling require review. Manual approval cannot bypass that check. Published dependents keep their bodies and audit records but receive conflicted source health, leave automatic injection and queue warnings for exposed conversations. Independent new evidence is assessed on its own sources.
- **Recover stage sealing locally:** When Codex and DSH supply native parent turn IDs, sealing requires a parent Stop from the same turn as the delivered task version. A late or mismatched receipt leaves the delivery waiting. The matching event and recovery request are saved before evidence processing so a local failure can be recovered at the original boundary. New evidence for completed stages and cases arriving during model execution enter incremental review. The original batch is evaluated against its frozen evidence, and handled revisions are not resubmitted.
- **Keep scheduling and status explicit:** Scheduler writes prepare bounded new material. Unstarted batches waiting for an executor do not block other available model groups. Unknown-call locks, budgets and historical permissions remain in force. The UI separates local sealing recovery, executor waits and single-candidate counts; read-only refresh never starts review.
- **Isolate old DSH callbacks after reset:** Native bridge instances use trajectory-generation handshakes, allowing safe reuse of turn and tool IDs. After an explicit reset, reload the native bridge so a new instance completes `SessionStart`. Legacy producers without generations are compatible only with the initial trajectory; late old callbacks cannot enter a new one.

These local recovery, governance and deduplication steps add no model calls. Migration preserves calls, usage and publication records; it does not enable administrators, rerun old reviews or grant historical-publication permission. Update all shared-database hosts to a schema-25-compatible runtime together.

Version 1.4.2 isolated acceptance: 146 flow-test modules on Python 3.10 ran 2,133 checks, with 2,130 passing and 3 platform-related skips in 623.060 seconds. Another 75 focused checks passed on Python 3.14. Three-host exports passed installation integrity, simulated Hooks, MCP and local visual-resource checks in 14.339 seconds; these cover installation delivery rather than the complete installation/packaging suites. Tests did not update active installations, enable real hosts or call paid models, and do not establish actual model latency or task benefits.

### Related stage tool evidence (1.4.3)

At stage sealing, local code selects stored tool output sharing specific identifiers with public notes, within the original task and Stop window, and attaches it to existing public cases. Technical identifiers, path fragments and consecutive four-character Chinese fragments are selection clues, not proof that a conclusion is correct.

- At most three complete observations and 6,000 payload characters per stage, further limited by current character and token admission. At most 128 recent tool records are scanned. Budget omissions, partial sources and scan caps retain selection diagnostics; cropped logs never masquerade as complete evidence.
- Operations already covered by independent failure, recovery or counterexample cases are not duplicated. Links only to delivery/work-summary projections do not exclude a source. Other tasks, conversations, children, assignments, host generations and records outside the original window are excluded. Only the latest observation per operation is considered, using existing business-digest deduplication.
- Tools join existing cases without a case or separate model request for each call. Additional evidence may increase input tokens or affect existing batch splitting; lower total usage is not guaranteed. Optional selection failure does not block the original public case. Original working history remains available.
- Outcomes and source health remain unchanged, including `unknown`, `call_completed` and explicit success. The administrator can cite only actual case events. Selection receipts are not candidate evidence; command input is not output, completion is not success, and publication gates remain in force.
- Batch details show selected tool observations and scope limits. Complete coverage of selected cases does not mean every tool log was reviewed. The delivered stage binding and the tool's historical task status remain distinct.

Codex and DSH can match observable tool output when supplied by the host. The current Antigravity adapter primarily supplies completion/error status and does not invent missing output. This applies only to newly sealed stages: no old-case backfill, paid-review rerun or historical-batch continuation occurs automatically. Database schema and publication protocol remain 25; review-packet format is now 7.

Isolated flow regression: all 807 checks across 60 relevant review, publication, provenance and scheduling modules passed on Python 3.10 in 204.027 seconds. After adding protection for the twenty-stage narrow-budget boundary, all 26 tool-evidence checks passed on Python 3.10, and all 75 focused stage, budget, packet and UI checks passed on Python 3.14. Final three-host exports passed installation integrity, simulated Hooks, MCP and local visual-resource checks in 12.507 seconds. In a small six-tool comparison, at most three observations joined one existing case; local selection averaged about 9.6 milliseconds. Estimated input increased by about 777 tokens with the additional evidence. This is a local estimate, not provider-reported usage or evidence of savings. Acceptance did not update active installations or call real models; knowledge quality and review benefit still need real-task comparisons on the new version.

### Retrieval, deduplication and review compatibility (1.4.4)

- **Active SQLite cursor compatibility:** Knowledge search and administrator comparisons use bounded local full-text recall and query-specific scoring, without replacing SQLite functions on each query. Exact technical identifiers have a separate recall lane; at most 128 candidates are read, with limited source expansion.
- **Balanced automatic references:** Exact error codes and file identifiers are not diluted by long prose. Generic interface phrases cannot replace a requested technical identifier. Background counts and parallel versions do not automatically become mandatory conditions. Local, optional semantic and administrator retrieval share the local relevance checks; cache identities distinguish the new policy.
- **Recheck after compaction:** Rebuild context from the current effective query instead of restoring knowledge merely because it was displayed earlier. No eligible match remains an empty result. Exposure and source-invalidation tracking are retained.
- **Long-term exact deduplication:** More than 32 same-title candidates no longer prevent a healthy merge. Full business fields and metadata identify actual equivalent risks while preserving every source. Later normal records cannot hide deferrals, rejections or unresolved concerns. Different content with the same title still requires comparison; this is not automatic semantic merging.
- **Ordered stage boundaries:** New windows retain local ordering markers alongside original task write versions and Stop boundaries. Equal timestamps cannot pull evidence from before a pause or from a later stage. Older windows use original task history without rewriting events.

Database schema and publication protocol remain 25. Evidence levels, project switches, historical permissions and host trust remain in force. Upgrading does not enable candidate references, backfill reviews or add model calls.

The initial complete offline run covered 2,326 checks and exposed coupling issues that were then repaired. The final source passed 179 affected-flow checks on each of Python 3.10 and 3.14, including every initially failing case. Three-host isolated installation, simulated Hooks, MCP and visual-resource acceptance passed in 13.188 seconds. See the CI badge for the complete cross-platform result. Tests called no real models and do not establish arbitrary-task retrieval completeness or net token savings.

### Growing provenance and extreme queries (1.4.5)

- **Source count is not a fault:** Ordinary published sources no longer invalidate dependent knowledge merely by exceeding 64 records. Local queries check actual missing, conflicted, denied and changed sources. Only candidate-dependent branches consume the lineage graph budget. Sources and evidence levels remain intact; historical claims do not become verified facts.
- **Continue past unsuitable records:** Automatic retrieval checks later candidates within a bounded scan after rejecting irrelevant or unhealthy entries. An individual malformed body or source JSON is skipped and counted, while its record remains available for explicit inspection. Database interruption remains a separate error. Scan limits return diagnostics rather than a model-quota error. Actual provenance risks continue to block automatic references.
- **Preserve query identity:** Character and token limits cannot silently discard required error codes or paths. Incomplete checks disable automatic injection while retaining manual search. Continuations, compaction and candidate references follow the same rule. Windows paths use normalized slashes; the derived full-text index advances to 5 and rebuilds automatically.
- **Recoverable approval:** Many same-title variants do not prevent healthy exact duplicates from merging into current knowledge. Explicit update targets and rejection of unrelated variants permit rechecking. Existing dispute, counterexample, source, revision and historical-authorization boundaries remain in force.
- **Total semantic timeout:** Optional local embedding requests have an overall deadline, including slowly streamed replies. Timeout falls back to local retrieval without background requests or extra generation-model calls.

Database schema and publication protocol remain 25; work and optional semantic indexes remain 1. Update shared-database runtimes together to avoid alternating full-text projection rebuilds. Upgrading does not rerun administrators, delete knowledge or alter project publication policies.

Final isolated verification covered 791 Python 3.10 checks: 790 passed and one Windows symlink-privilege check was skipped. One old assertion still allowed automatic injection for 160 identifiers; after updating it to the explicit manual-only overflow contract, all eight checks in that module passed again without production-code changes. Another 168 combined checks passed on Python 3.14. Three-host installation integrity, simulated Hooks, MCP and visual resources passed in 13.877 seconds. The simulated database passed quick_check with zero foreign-key errors. Acceptance called no real models and did not update active installations; these results do not establish real-task benefits or constant latency at every provenance scale.

### Antigravity invocation diagnostics and limited compatibility (1.4.13)

- **Explicit Pre coverage gaps:** Failed public capture at `PreInvocation` retains bounded diagnostic reasons. A newer Pre without a valid window remains unknown instead of borrowing an older complete Stop to claim current coverage. Refreshing neither rereads transcripts nor calls models.
- **Only recognized temporary system steps:** Around the current invocation boundary after user input, the exception accepts only steps with `source=SYSTEM_SDK`, `type=EPHEMERAL_MESSAGE` and `status=DONE`. New user, model or tool steps do not qualify. Project, task, trajectory and invocation pairing checks remain in force. Public responses do not establish task delivery or administrator dispatch.
- **Live recovery remains unverified:** The preceding live check had working tool/MCP receipts but no established public Pre window. This update adds diagnostics and limited compatibility without claiming an unproven cause or restored capture. Check the next natural work turn rather than making another model call for this diagnosis.
- **Fewer panel-related upgrade locks:** The panel subprocess uses the validated project directory as its working directory, avoiding a long-lived handle on the replaceable plugin directory on Windows. Installation changes still require a fresh panel connection and never replay earlier actions.

Database schema/publication protocol remain 25 and indexes remain 5/1/1. Old Stops are not backfilled and administrator/publication policies do not change.

### Antigravity public records and health diagnostics (1.4.12)

- **Bounded public capture:** Read recognized public `prompt/content` fields only from the native Hook's `transcriptPath`, checking the matching `PreInvocation`/`PostInvocation`, project, conversation, trajectory and task boundaries. No account-wide history scan, thinking, tool payloads or unknown text is retained. Multiple roots, unknown formats or mismatched identity leave coverage unknown.
- **Responses and deliveries remain separate:** Public responses become searchable `reported`/partial working history. `PostInvocation` does not manufacture a `Stop`, task delivery, stage or administrator dispatch, and never backfills or replays an old Stop. Stage completion still needs valid task delivery and supported native stopping evidence.
- **Scoped health observations:** `project_recent_capture` describes recent project capture, not complete coverage of the current chat or one turn. Refreshing reads saved receipts without rereading transcripts or calling models. The complete Antigravity automatic stage-review chain still requires live acceptance.
- **Independent administrator entry:** Only the independent `agy` CLI provides this review protocol. On Windows, the default command checks PATH, then the official `%LOCALAPPDATA%\agy\bin\agy.exe` location. Explicit commands stay authoritative; App, IDE and `agentapi` are not substitutes. Launcher availability, cached protocol checks and unverified authentication/model capability are distinct. No automatic installation, login or administrator enablement occurs.

Database schema/publication protocol remain 25 and indexes remain 5/1/1; knowledge, permissions and usage are preserved. See the [official Hooks contract](https://antigravity.google/docs/hooks) and [Headless reference](https://antigravity.google/docs/cli/headless/).

### DSH tool contracts and observation consistency (1.4.11)

- The native bridge and Python entry add a context handle only when the actual tool contract accepts it. Project-level tools such as `learning_status` retain empty arguments. Explicit invalid handles and unknown arguments remain errors.
- Pre-checks, execution and completion observations reuse the context field verified for that call, avoiding artificial input conflicts when the bridge added it only before execution. Real argument changes still register as conflicts; successful compatibility recovery records completion too.
- Database schema/protocol and existing settings are unchanged. Reload the DSH host bridge after upgrading. Tool connectivity, original-chat binding, actual file reads and administrator execution are verified separately.

### DSH trajectory handshake recovery (1.4.10)

- If the initial response is lost, an old chat resumes, or a tool arrives before startup, the same bridge instance retrieves its trajectory token. Concurrent requests share one recovery; normal calls with a token do not repeat it.
- Recovery only checks workspace, agent identity, host epoch and trajectory. It performs no retrieval, stage delivery or administrator scheduling. Subsequent ordinary events still capture work and inject context; failed prompt delivery remains retryable.
- Existing tokens are never cleared to bypass account changes or explicit session resets. Cross-project and parent/child boundaries remain enforced. Failed recovery still blocks tools whose identity cannot be verified; shell and plugin tools receive no broader exemption.
- Upgrade and reload the DSH plugin/host bridge. Database schema, indexes and internal protocol are unchanged and remain compatible with other schema-25 host installations sharing the database. Upgrades do not rerun historical reviews or change administrator/publication settings.

### Conversation event isolation and anchored retrieval (1.4.9)

- Antigravity native events and public records are scoped to their conversation, preventing collisions when separate chats use the same execution counter or public text. Existing complete receipts retain their identity without replaying completed effects. Pending records recover only when a cross-conversation collision and an uncommitted Stop transaction can be established within the original task boundary; uncertain tool results are not treated as unexecuted. Recovery captures the public content supplied by the host now; it cannot reconstruct a lost original response.
- Automatic queries with required technical identifiers refill through the complete identifier lane, avoiding scans of entries matching only generic prose. Later healthy matches behind unhealthy sources remain eligible, with finite scan limits and provenance checks. Manual broad retrieval and optional semantic fusion remain available; the result cache uses a distinct policy identity.
- Platform and version checks use explicit task filters and recognizable project metadata. The local OS does not define the task's target environment. References still require checking applicability when the target is unknown; this does not establish zero irrelevant injection for arbitrary natural-language tasks.

Database schema, indexes and internal protocol remain unchanged. Upgrades do not clear failed or unknown call locks, rerun historical reviews or expand publication permissions. Net token benefits and task quality still require a separate controlled task comparison.

### Read invalidation and replay pagination fixes (1.4.8)

- `work_memory_read` independently checks up to 64 recorded file associations and binds `file_check.complete/version` to its delivery receipt. Changes to the fourth and later undisplayed files require fresh content. Over-limit, cross-checkout, missing-workspace or unavailable metadata checks return content without reusing a receipt. Known absence differs from unreadable state; this observes size/mtime metadata, not file contents.
- `reread=true` starts a new round for the selected section. Continue with its `section`, `expected_revision` and `next_offset` without repeating the flag. Sending it on continuation pages remains compatible. A round started in the middle cannot inherit the old round's coverage, and missing pages do not count as complete. Worker skills for all three hosts describe this behavior.
- With a 1024-character budget, multi-file records retain identity, source state, risk warnings and the complete file-check fingerprint. File/source previews may shrink with explicit omission counts; shortened previews do not alter the read fingerprint. Character budgets are not exact token limits.
- The association check applies only to explicit reads; normal retrieval and injection do not scan additional files. Receipts prove neither model reading nor task permission. Database schema, indexes and publication protocol are unchanged.
- Deadline tests use separate healthy-request and slow-response budgets, plus deterministic clocks for the shared absolute deadline and connection release. Production timeout configuration is unchanged.

Synthetic administrator-input analysis found no duplicate Codex instruction/output-schema delivery; existing lossless sharing of task and comparison data remains in place. Observed input of roughly 13,000 tokens per single-case call cannot be attributed to one field. This update removes no review evidence and changes no model, frequency or publication policy, and claims no measured token reduction. Bounded batching comparisons still require real task data.

Final isolated validation: 285 Python 3.10 checks, 284 passed and one skipped for Windows symlink permissions; all 188 Python 3.14 checks passed. All three hosts passed installation, MCP, simulated Hook and UI-resource acceptance in 16.047 seconds. No real models, live-install updates or historical batch reruns were used. Remote CI still requires confirmation after a subsequent push.

### Installation maintenance and work-history reuse (1.4.7)

- **Identical installations stay unchanged.** If export content, interpreter, bindings and preserved extras match, installation returns `unchanged` without another backup or reload request. Real upgrades still follow host Hook trust requirements.
- **Backups stay outside discovery.** Same-volume switching retains complete old exports outside plugin discovery directories. Legacy backups require an explicit, snapshot-bound relocation plan; no files are deleted. Codex and Antigravity connection diagnostics show a lightweight inventory of at most 20 entries, not a recovery or deletion guarantee.
- **Expand working history when needed.** A complete, unchanged section already returned in the same trusted context gets a short receipt; use `reread=true` to present it again. Missing pages, source/file changes, compaction, task changes and new connections require fresh output. Antigravity reuse is limited to a verified invocation. Returned content does not prove model reading or retention.
- **Balanced summary policy.** `summary_strategy=balanced` keeps ordinary user requests and public notes searchable without another model summary. Edits, failures, verification observations and user corrections retain their organization path. Choose `all_windows` explicitly for the previous window policy. AI summaries remain off by default; installation does not enable administrators or change model/publication settings. Stage mode prioritizes stage review.

Database schema, indexes and publication protocol remain unchanged. External installation archives are excluded from historical ingestion. Local selection and reduced duplicate output do not establish real-world token savings or task quality.

Isolated joint regression: 404 Python 3.10 checks, 402 passed and two skipped for Windows symlink permissions; all 87 Python 3.14 checks passed. Installation checks passed with 98 of 100 and 18 of 19 in the latest follow-up; remaining cases were permission skips. All three hosts passed installation, MCP, simulated Hook and UI-resource acceptance in 15.547 seconds without real model calls. A synthetic 12,540-character public delivery produced six summary requests under the old window policy and zero under balanced policy; adding a file change produced one, preserving all raw records. This compares fake-model request counts, not measured token savings.

### Review input and adaptive budgets (1.4.6)

- **Admit complete requests:** Stage batches measure the actual envelope, cases, diagnostics and output schema, replacing fixed deductions and imaginary padding. Small cases can fit smaller character caps; long Unicode, escaped text and multi-stage inputs remain subject to complete-request checks without raising user budgets.
- **Reduce repeated input:** Exactly identical tasks and comparison records use a lossless shared representation only when it saves space. Reserved-key collisions or insufficient savings retain the original text. Frozen packets, events, counterexamples, sources and revisions remain intact; acceptance checks the original snapshots.
- **Shorter output specification:** The stage envelope accepts only null candidates and governance proposals. Per-case results keep the full schema and acceptance rules across Codex, Antigravity and DSH.
- **Preserve deferred material:** Cases removed by the final budget check, and duplicates that lose their representative, are not registered as submitted. They remain available to later scans; empty batches call no model. Reuse, unknown-call reservations, historical batch authorization and publication policies retain their own checks.

User character caps, daily limits, output reservations and the conservative host reserve remain in force; legacy case review keeps its fixed reservation. Estimates now include actual schema bytes and remain distinct from platform-reported usage. A synthetic short case reduced visible instruction plus schema from approximately 10.3KB to 8.5KB. This measures input size, not actual tokens, review latency or real-task benefit. Upgrading does not rerun historical paid reviews or enable administrators or publication.

</details>

## Open source and releases

The project uses the [MIT license](LICENSE). Source, wheel, exported plugin and fixed runtime copies retain the same license file.

Public repository: [swenbo1-web/agents-learning](https://github.com/swenbo1-web/agents-learning). The [latest stable v1.4.40 release](https://github.com/swenbo1-web/agents-learning/releases/tag/v1.4.40) provides three-host source, a wheel and checksums. [v1.0.0](https://github.com/swenbo1-web/agents-learning/releases/tag/v1.0.0) and earlier versions remain historical releases. An exported local plugin contains absolute interpreter and fixed-runtime paths; each machine should export using its own paths. CI runs isolated offline checks and enables no live Hooks, models, background services or Hindsight.

Subsequent documentation updates are published on repository `main`; the Chinese version is [README.md](README.md) and the English version is this file. The prerelease tag and assets correspond to their original release commit. Use the repository documentation for language navigation and the latest architecture description.

## Feedback and contributions

Use [Issues](https://github.com/swenbo1-web/agents-learning/issues/new/choose) for reproducible bugs, usability feedback and feature requests. Include the plugin, operating system, Python and relevant Codex/Antigravity versions, reproduction steps and necessary redacted output. Do not upload live knowledge databases or credentials.

Contributions can improve the Chinese/English documentation, reproduce installation or platform issues, add retrieval cases or provide real paired task evaluations. Read [AGENTS.md](AGENTS.md) before changing code, run relevant offline checks with temporary data directories, and describe the changes, verification and compatibility impact in your pull request. Real evaluations should report task acceptance and full usage across workers, administrator and retrieval. Token, latency and quality improvements have not yet been established by sufficient data.

If the project is useful to you, Star it or share the [English introduction](https://github.com/swenbo1-web/agents-learning/blob/main/README.en.md) and [latest stable release](https://github.com/swenbo1-web/agents-learning/releases/latest).
