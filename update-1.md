# Update 1: Understanding the two platforms

Paths are relative to each repo root. Bare `.py` names in U1 are in `agent/src/`, and `shared/` means `cdk/src/handlers/shared/`. ABCA is at `681770d5`, the agentic platform at `d94cc2fe`. This comes from reading code, config and docs. Nothing was run or deployed.

## U1. One background coding task (ABCA)

`bgagent submit --repo owner/X --task "fix the typo in the README"`

| Stage | Files | What happens |
|---|---|---|
| CLI | `cli/src/commands/submit.ts`, `cli/src/api-client.ts` | Picks `coding/new-task-v1`, sends `POST /tasks` with a Cognito token |
| API | `cdk/src/constructs/task-api.ts`, `cdk/src/handlers/create-task.ts`, `cdk/src/handlers/shared/create-task-core.ts` | Checks the request, saves it as `SUBMITTED`, starts the orchestrator |
| Orchestrator | `cdk/src/handlers/orchestrate-task.ts` (durable Lambda), `cdk/src/handlers/shared/orchestrator.ts` | Admission, pre-flight, hydration, session start, polling, finalize |
| Runtime | `agent/src/server.py`, then `run_task` in `agent/src/pipeline.py` | AgentCore session by default |
| Agent work | `agent/src/repo.py`, `runner.py`, `post_hooks.py` | Clone, branch, baseline build, edit, test, push, PR |

**Checked before any compute**

- At submit: workflow and model allowed, repo onboarded, field limits, idempotency key, monthly budget, Bedrock Guardrail on the task text.
- In the orchestrator: a concurrency slot (otherwise `QUEUED`), then GitHub token and repo write access (`shared/preflight.ts`), then context and memory (`shared/context-hydration.ts`).

**The PR:** the prompt (`agent/src/prompts/new_task.py`) tells the agent to run `gh pr create`. `ensure_pr` in `post_hooks.py` creates one only if none exists.

**State:** `TaskTable` is the source of truth. History is in `TaskEventsTable`, with separate concurrency, approval and budget tables. The work itself is on the GitHub branch.

**If the runtime crashes halfway**

- Heartbeats (every 45 s) stop. After about 4-5 minutes the task is `FAILED` and the slot is freed. There is no retry or resume. Pushed commits survive. A PR exists only if the agent had already opened it.
- A stall inside the agent loop is different: the heartbeat runs on its own thread, so the task can sit until the 8-hour session limit.

**Limits**

| Limit | Value | Enforced in |
|---|---|---|
| Turns | 100 default, 500 max | `shared/validation.ts`, `runner.py` |
| Cost per task | None unless set | `runner.py` |
| Monthly budget | Checked at submit only | `shared/budgets.ts` |
| Concurrency | 10 per user | `admissionControl` in `shared/orchestrator.ts` |
| Policy | Hard denies and approval gates | `agent/policies/*.cedar`, `policy.py`, `hooks.py` |
| Time | 8 h session, 30 min build check | `cdk/src/stacks/agent.ts`, `post_hooks.py` |
| Isolation | Own session, data access scoped per task | `cdk/src/constructs/agent-session-role.ts` |

Isolation has gaps: outbound HTTPS is open (the DNS firewall only logs), repo build code runs with the GitHub token in its environment, and the policy rules match command text while the SDK runs with `bypassPermissions`.

**Where code and design disagree**

- A repo's own `github_token_secret_arn` never reaches the agent. Pre-flight and hydration use it, but the payload built in `shared/orchestrator.ts` leaves it out, so clone, push and PR use the platform token.
- `docs/design/ORCHESTRATOR.md` says success is inferred from the PR and commits on GitHub. In code the agent decides, and the orchestrator reads the task row.
- It says AgentCore idles out after 15 minutes. The stack sets 8 hours.
- `docs/design/ARCHITECTURE.md` puts hydration before pre-flight. The code runs pre-flight first.

## U2. One chat message (agentic platform)

**The chat agent cannot actually answer "what did we discuss yesterday?"** Figure 2 does not match this agent: it calls the LLM gateway only, with no memory, retrieval or MCP calls.

**Path:** `POST /api/agentic-chat/stream` → CloudFront → internal ALB → middleware → server → controller → agent → LiteLLM → Bedrock → server-sent events back.

| Layer | File under `src/agentic_platform/` |
|---|---|
| Middleware | `core/middleware/` |
| Thin server | `agent/agentic_chat/server.py` |
| Business logic (only passes through) | `agent/agentic_chat/controller/agentic_chat_controller.py` |
| Agent (Strands, one calculator tool) | `agent/agentic_chat/agent/agentic_chat_agent.py` |
| Stream conversion | `agent/agentic_chat/streaming/strands_converter.py` |

- **Identity** enters at `AuthMiddleware` (Cognito JWT, audience check off). The agent never reads it, and the gateway gets a shared key, not the user.
- **History** lives only in the memory of one Strands `Agent`, created at import. On EKS everyone using a pod shares it, which is a cross-user leak. `session_id` is ignored and a restart loses everything. The memory gateway has user-scoped read and write endpoints, but no agent calls them.
- **Sent to the model:** `anthropic.claude-sonnet-4-20250514-v1:0`, the shared history plus the new message, the calculator tool, `stream: true`. No system prompt (the prompt file is never imported), no user ID, no date. This is reconstructed from code and the Strands 1.23.0 source, not captured.
- The Helm gateway's model list lacks that model name, so on EKS the call should fail.

**Fix:** a new `Agent` per request, history loaded and saved through the memory gateway (Postgres store), and today's date plus a past-conversations lookup tool.

**Why gateways instead of cloud credentials**

| Gains | Costs |
|---|---|
| Model permissions in one place | A long-lived key instead of short-lived IAM credentials |
| Budgets and rate limits per key | Extra hop, and one outage stops every agent |
| Change models without redeploying agents | New Bedrock features wait for gateway support |
| Portable agent code | AWS logs show only the gateway's role |

The repo does not fully get those gains. Agents hold the gateway's **master key**, the AgentCore runtime role can call Bedrock directly, and the Jira, Glue/Athena and RAG agents bypass the gateways for some calls.

## U3. Putting the two together

```
      ABCA (coding tasks)                   agentic-platform (chat)
+--------------------------------+     +--------------------------------+
| CLI/API -> orchestrator        |     | client -> chat agents          |
| sandbox: Claude Agent SDK      |     | memory gateway (user chats)    |
| git/PR flow, task tables       |     | retrieval gateway              |
| own memory (per repo)          |     |                                |
+---------------+----------------+     +----------------+---------------+
                | per-task key                          | per-agent key
                | Bedrock format                        | OpenAI format
                v                                       v
        +-------------------------------------------------------+
        | SHARED: LiteLLM gateway (models, limits, spend)       |
        +---------------------------+---------------------------+
                                    |
                                    v
                             Amazon Bedrock

      Also shared: AWS billing, CloudWatch/X-Ray, MCP tool code
```

- **Memory stays separate.** The memory gateway accepts only user logins, and ABCA files memory by repository.
- **Retrieval** is shared for company-wide documents only, because it does not filter by caller.
- **MCP:** share code, not servers. Both servers currently run over local `stdio`.

**What the coding agent gains:** a per-task spend cap enforced outside the sandbox, rate limits, and one place to cut off or change models. The cap is unproven: the LiteLLM docs I checked do not say spend is tracked on the streaming Bedrock route Claude Code uses.

**What is hard**

- No gateway config lists Opus 5.5 or Haiku 5.5, ABCA's defaults. Entries are needed at least for pricing and limits; whether the pass-through route requires them is unchecked.
- Claude Code should use the gateway's Bedrock-format route with a bearer key. The MicroVM backend currently blanks that key.
- CloudFront (30 s) and load balancer (60 s) idle timeouts can cut long thinking pauses.
- Network: ABCA can reach the gateway publicly over HTTPS through CloudFront (`/api/litellm`). The private load balancer serves HTTP on port 80, which ABCA's security group cannot reach, so a private path needs HTTPS.
- A repo's `.claude` settings can override environment variables, so the gateway URL must be pinned in managed settings.
- ABCA's per-task AWS cost tags are lost.

**Two biggest risks**

1. **Key theft.** Repo code runs in a sandbox with open outbound access, and the gateway is reachable publicly through CloudFront. Use per-task keys with a small budget and an expiry, never the master key.
2. **Shared fate.** A gateway failure, or coding tasks using up the Bedrock quota, takes chat down too. Today it runs one copy on an unpinned `main-latest` image. It needs replicas, a pinned version and per-key limits.

## What I verified myself

**ABCA**

- `cdk/src/handlers/shared/bedrock-model-constants.ts`: Opus 5.5 and Haiku 5.5 are the defaults.
- `cdk/src/handlers/shared/orchestrator.ts` (lines 815-910): the payload leaves out `github_token_secret_arn`.
- `cdk/src/stacks/agent.ts`: the DNS firewall has `observationMode: true`.
- `agent/src/microvm_credentials.py`: it blanks `ANTHROPIC_AUTH_TOKEN`.

**Agentic platform**

- `src/agentic_platform/agent/agentic_chat/controller/agentic_chat_controller.py`: a singleton agent at line 13, and no memory gateway.
- `infrastructure/modules/litellm/agent-secret.tf` and `litellm-secret.tf`: both use the same master key.
- `src/agentic_platform/service/memory_gateway/api/caller_identity.py`: returns 403 unless `auth.type == "user"`.
- `src/agentic_platform/mcp_server/bedrock_kb_mcp_server/server.py`: defaults to `stdio`.
