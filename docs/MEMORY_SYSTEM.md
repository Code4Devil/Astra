# Astra 2.0 — Memory Subsystem Specification

## 1. The Five Memory Tiers

Astra 2.0 implements a unified **Five-Tier Memory Model** designed to reflect human cognitive retention:

```
┌─────────────────────────────────────────────────────────────┐
│ 1. PROFILE MEMORY (Stable Identity & User Traits)          │
│    • Name, preferred IDE, system config, hardware setup    │
├─────────────────────────────────────────────────────────────┤
│ 2. WORKING MEMORY (Active Session & Ephemeral Context)      │
│    • Current conversation turns, scratchpad, active window │
├─────────────────────────────────────────────────────────────┤
│ 3. PROJECT MEMORY (Initiatives & Structured Task Graphs)    │
│    • Repositories, roadmap, blockers, dependency states     │
├─────────────────────────────────────────────────────────────┤
│ 4. LONG-TERM KNOWLEDGE (Semantic Facts & Preferences)       │
│    • Extracted domain facts, architectural rules, insights  │
├─────────────────────────────────────────────────────────────┤
│ 5. EXECUTION MEMORY & AUDIT LOG (Immutable History)        │
│    • Tool calls, command outputs, timestamps, approvals     │
└─────────────────────────────────────────────────────────────┘
```

### 1.1 Tier 1: Profile Memory
* **Characteristics:** High permanence, low mutation frequency, deterministic key-value structure.
* **Content:** User full name, preferred voice, code editor preference, primary programming languages, timezone, and explicit developer preferences (e.g., *"Never write bash commands with sudo"*).
* **Storage:** Persisted in `users.profile_data` as typed JSON.

### 1.2 Tier 2: Working Memory
* **Characteristics:** High volatility, session-bound, sliding-window retention.
* **Content:** Last 10 conversation turns, current uncommitted tool outputs, scratchpad notes, and active Hyprland desktop context (window class, title).
* **Lifecycle:** Wiped automatically after 24 hours of inactivity or explicitly via `/api/v2/memory/working/clear`.

### 1.3 Tier 3: Project Memory
* **Characteristics:** Relational, hierarchical, task-oriented.
* **Content:** Tracked software repositories, root filesystem paths, task statuses (`pending`, `in_progress`, `completed`, `blocked`), task dependencies, and git remotes.
* **Integration:** Synchronizes with git repositories. When the user switches to a workspace directory, Project Memory rehydrates the current active tasks and previous blockers.

### 1.4 Tier 4: Long-Term Knowledge Memory
* **Characteristics:** Semantic, append-heavy, indexed for hybrid keyword and vector retrieval.
* **Content:** Extracted facts (e.g., *"The CachyOS kernel requires module signing disabled for VirtualBox"*, *"User prefers pytest over unittest"*).
* **Indexing:** Dual-indexed in SQLite using **FTS5** (BM25 keyword search) and **`sqlite-vec`** (semantic vector embeddings).

### 1.5 Tier 5: Execution Memory & Audit Log
* **Characteristics:** Append-only, tamper-evident, strictly non-mutable.
* **Content:** Every capability action dispatched by the Brain, raw redacted arguments, user confirmation nonces, execution durations, and exit statuses.
* **Purpose:** Provides complete post-mortem diagnostics, undo logging, and security auditing.

---

## 2. Automated Fact Extraction Pipeline

Long-term memories are not dependent on manual user commands like *"remember that..."*. An asynchronous background worker extracts meaningful knowledge continuously:

```
[User Turn + Assistant Turn]
             │
             ▼
[Turn Completes & Response Sent to User]
             │
             ▼
[Enqueue to Background Fact Extraction Worker]
             │
             ▼
[Cheaper LLM Prompt (e.g. gpt-4o-mini or local qwen2.5)]
             │
             ├── Prompt: "Extract stable facts, preferences, or technical configurations."
             │
             ▼
[Parsed JSON Facts: [{ "key": "...", "content": "...", "importance": 1.2 }]]
             │
             ▼
[Contradiction & Deduplication Check (Cosine Similarity > 0.88)]
             │
             ├── If duplicate: Update last_accessed_at, increment access_count
             ├── If contradicts: Mark older fact archived, insert newer fact
             └── If new: Compute embedding & Insert into memory_facts + FTS5
```

---

## 3. Hybrid Retrieval Algorithm (FTS5 + sqlite-vec)

When a user query arrives, the Context Engine queries SQLite for relevant long-term memories using a weighted hybrid formula:

```
               ┌───────────────────────┐
               │    Incoming Query     │
               └───────────┬───────────┘
                           │
             ┌─────────────┴─────────────┐
             ▼                           ▼
    [FTS5 Full-Text Match]      [sqlite-vec Vector Query]
    • BM25 Keyword Score        • Cosine Distance Score
    • Code symbols & paths      • Semantic intent
             │                           │
             └─────────────┬─────────────┘
                           ▼
              [Hybrid Reranking Engine]
                           │
                           ▼
          [Top-K Memories Injected into Context]
```

### 3.1 Composite Scoring Function
For each candidate memory record $m$:
$$\text{Score}(m) = w_1 \cdot \text{BM25}(m) + w_2 \cdot \text{CosineSim}(m) + w_3 \cdot \text{Importance}(m) \cdot e^{-\lambda \Delta t}$$

* $w_1 = 0.40$: Keyword BM25 weight (preserves exact terms like `wpctl`, `/etc/fstab`, line numbers).
* $w_2 = 0.40$: Semantic vector similarity weight (captures paraphrased queries).
* $w_3 = 0.20$: Base importance weight.
* $e^{-\lambda \Delta t}$: Exponential temporal decay function where $\Delta t$ is elapsed time since last access, ensuring stale memories fade gracefully unless reinforced.

---

## 4. Memory Consolidation, Deduplication & Decay

1. **Daily Consolidation Job:** Runs nightly at 03:30 in the background daemon.
2. **Deduplication:** Groups facts with cosine similarity $> 0.88$. Merges duplicate references, combining their context tags and summing their access counts.
3. **Decay & Pruning:**
   * Facts with importance $< 0.3$ and no access in the past 60 days are demoted to an archived tier.
   * Execution memory audit logs older than 90 days are compressed into cold JSON archives (`audit_YYYYMM.json.gz`).

---

## 5. Data Privacy & "Right to Be Forgotten" Policies

To comply with personal privacy standards and user trust:
* **Project-Scoped Deletion:**
  * Endpoint: `POST /api/v2/memory/forget`
  * Payload: `{"project_id": "proj-123", "cascade_facts": true}`
  * Deletes all associated tasks, project notes, working scratchpads, and tags in `memory_facts`.
* **Universal Wipe:**
  * CLI command: `astra memory reset --confirm`
  * Re-initializes the database, deleting all tables while preserving the schema migrations.
