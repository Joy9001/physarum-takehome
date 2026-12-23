# Take-home: agent platforms and background coding agents

Physarum Software | Final round | One assignment, about 3 to 4 hours | Take-home, discussed on the call

## Background coding agents

A background coding agent is a coding assistant that works without you watching. You hand it a task such as "add a health-check endpoint to the orders service". It starts a clean, isolated environment, clones the repository, edits code, runs tests and lint, and opens a pull request. A person reviews it. Nobody sits in an IDE while it runs.

The engineering is in everything around the agent: how tasks arrive, how work is queued and tracked, how the environment is kept safe, how cost is limited, and how we know the pull request is any good.

Task sources (Slack, Jira, CLI, webhook) → Orchestrator (admit, queue, track state) → Isolated runtime (clone, edit, test, lint) → Pull request (with test results) → Human review (merge or revise). Policies, budgets and memory of past runs sit alongside the flow.

*Figure 1. Flow of one background coding task (simplified)*

## Agent platforms

An AI agent uses a language model to decide what to do next, call tools (search, look up a record, call an API) and answer a user. A *platform* lets a company run many agents safely: who can call them, how they reach models and data, how conversations are remembered, what each call costs, and how we know an answer was good. In the second repository below, an agent never talks to the model or the database directly. It uses shared gateways. That choice drives much of its design.

Client (app or user) → Agent server (FastAPI, /invocations, JWT) → LLM gateway (one door to models), Memory gateway (conversation history), Retrieval gateway (knowledge base search), Language models, Session store, Knowledge base, Tool servers (MCP: search, lookup, actions)

*Figure 2. One agent call on an agent platform (simplified, check it against the code)*

## What we are trying to do, and why

We build software with fleets of agents, on platforms we run ourselves. The engineer we want can read an unfamiliar platform quickly, explain how a request flows through its services, decide where a new capability belongs, use developer tools well, and tell whether a solution written by an AI tool is sound. A short call cannot show this. This take-home lets you work at your own pace with your own tools, and the call becomes a conversation about your thinking. There is no single right answer.

## Links

- Repository 1, ABCA (background coding agents on AWS): https://github.com/aws-samples/sample-autonomous-cloud-coding-agents
- Repository 2, agentic platform (pinned commit, please use exactly this one): https://github.com/aws-samples/sample-agentic-platform/tree/d94cc2fe58f530e47a1c51e032fa30f269690198
- ABCA docs site: https://aws-samples.github.io/sample-autonomous-cloud-coding-agents/
- ABCA agent guide: https://github.com/aws-samples/sample-autonomous-cloud-coding-agents/blob/main/AGENTS.md
  Design docs in the repo: `docs/design/ARCHITECTURE.md` and `docs/design/ORCHESTRATOR.md`.
- Agentic platform agent guide: https://github.com/aws-samples/sample-agentic-platform/blob/d94cc2fe58f530e47a1c51e032fa30f269690198/AGENTS.md
  Also `src/agentic_platform/AGENTS.md` in the repo.

You do not need an AWS account and you do not need to deploy anything.

## Time, tools and what to send

- About 3 to 4 hours of work, spread as you like before [deadline date and time, IST]. Short, specific answers beat long essays.
- Use GPT, Claude, Cursor or any tool you like.
- Send three short updates by replying to the invitation email, as you go. Send each when it is ready.
- Code is optional. A clear plan with real file paths beats a half-finished patch.

## How it is organised

| Update | What you answer | Rough time |
|---|---|---|
| 1. Understand | U1, U2, U3 (all required) | about 1 hour, including reading |
| 2. Extend | E1 (required), plus one of E2 to E6, plus one of P1, P2, D1, D2 | about 1.5 hours |
| 3. Judge AI work | J1 (required), plus one of J2 or J3, then a short reflection | about 45 minutes |

## Part 1. Understand the platforms (Update 1)

### U1. Follow one background coding task (ABCA)

**What we are trying to achieve.** A developer runs the CLI with "fix the typo in the README of repo X". Walk us through what happens until a pull request exists.

Think about:

- Which component receives it, what is checked before any compute is spent, and which stages follow. Name the files that own each stage (start with `agent/src/pipeline.py` and `cdk/src/handlers/`).
- Where task state is kept, and what happens if the runtime crashes halfway.
- What limits exist (budgets, concurrency, policy rules, isolation) and where each is enforced.

### U2. Follow one chat message (agentic platform)

**What we are trying to achieve.** A user asks the chat agent, "Summarise what we discussed yesterday." Walk us through every service and file the request touches until the answer streams back.

Think about:

- Which layer is a thin server, which holds business logic, and which holds the agent (start with `src/agentic_platform/agent/agentic_chat/`).
- Where identity enters, where history is read and written, and what is sent to the model.
- Why agents here do not hold cloud credentials and call gateways instead. What does that gain, and what does it cost?

### U3. Put the two together

**What we are trying to achieve.** Imagine one company runs both: a fleet of background coding agents and a set of chat agents. They should not each build their own model access, memory, tools and cost tracking.

Think about:

- Sketch (a box diagram is fine) which parts you would share between the two and which stay separate.
- What would the coding agent gain from the gateways in Figure 2? What would be hard?
- Name the two biggest risks of sharing.

## Part 2. Extend the platforms (Update 2)

Answer E1, then one of E2 to E6, then one of P1, P2, D1, D2. For each: where it plugs in (files and interfaces), what changes in data and API shapes, tests you would add, and what can go wrong.

### E1. Required: run agents one after another, with dependencies

**What we are trying to achieve.** Task B ("add an API endpoint that uses the new column") needs task A ("add the column") to be finished first, and B must start from A's branch. Today, sub-issues of a Linear or Jira ticket are released in order. We want this for any task.

Think about:

- How is a dependency captured: in the task record, in a separate table, or in the ticket? What are the tradeoffs?
- What does "A is finished" mean: PR opened, tests green, or merged? Does it change what B starts from?
- What if A fails, is abandoned, or two tasks depend on each other? How do you avoid starting B twice?

Then pick one:

### E2. Add GitLab as another source of tasks

**What we are trying to achieve.** A team on GitLab labels an issue "agent" and expects a merge request back. Today a task is a GitHub repository plus a description, and the result is a pull request.

Think about:

- What changes at intake, repository access and credentials, the publish step, and the job that checks whether a pull request was merged?
- What new fields do records need, and what happens to old records?
- What common interface do you build so a third provider is cheap?

### E3. Work across more than one repository, and extend the schema

**What we are trying to achieve.** One change needs a service repository and a client library to change together. The user submits one task and expects two linked pull requests, each with an acceptance checklist.

Think about:

- What does the task record look like if it names several repositories? Which shared types must stay in sync (see `cdk/src/handlers/shared/types.ts` and its mirrors)?
- If one repository succeeds and the other fails, what is the final status?
- How do old tasks keep working after the schema change?

### E4. Capture more metrics

**What we are trying to achieve.** We want: share of agent PRs merged with no human edits, cost per merged PR, tokens per user and per agent per week, and time from submit to first PR.

Think about:

- What do you record, where, and at which step? Is the right place the agent, the orchestrator or a gateway?
- How do you avoid counting a retried task twice, or a PR merged after the sweep that looks for it?
- Which of these numbers could mislead us, and what would you add beside cost to judge value?

### E5. Ask a human before a risky action

**What we are trying to achieve.** A refund agent drafts a refund, then waits for a person to approve before it calls the payment API. The same pattern applies to a coding agent that wants to change a CI workflow file.

Think about:

- How do you pause a task or conversation and resume it later, maybe on another server?
- What state is stored, where, and what happens if nobody ever approves?
- How is the approval tied to the exact change that was reviewed, so it cannot be reused for a different one?

### E6. Add a new tool through a tool server (MCP)

**What we are trying to achieve.** An agent needs a read-only tool `get_invoice(invoice_id)` that calls an internal billing API and must not be able to change anything.

Think about:

- Where does the tool live, how does the agent discover it, and how is it authenticated?
- What happens when it is slow, fails, or returns something huge?
- How do you stop the model calling it with another customer's id?

Then pick one platform or developer-tools question:

### P1. Many teams, one platform

**What we are trying to achieve.** Ten teams share the platform. One team's agents must not read another team's memory, and one team must not be able to spend the whole budget.

Think about:

- Where do tenant identity, quotas and budgets live, and where are they enforced?
- What breaks first at ten times the traffic: models, queues, storage or humans?

### P2. See one request across services

**What we are trying to achieve.** A user says "the agent gave a wrong answer at 3:10 pm yesterday." You have to find out why.

Think about:

- What would you record on each hop (identifiers, inputs, tool calls, versions, cost) so the full path can be rebuilt?
- What do the repositories already provide (look for telemetry, progress events and watch commands), and what is missing?
- How would you replay a failed run safely?

### D1. The developer loop

**What we are trying to achieve.** A new engineer joins and has to change the platform on day one.

Think about:

- What is the fastest path to run it locally and run its tests? Read `mise.toml` and the `Makefile`, and tell us what you would change to shorten it.
- How does a developer follow a running agent task and debug a failed one? What tool would you add?

### D2. Quality gates for human and agent code

**What we are trying to achieve.** Both repositories ship an `AGENTS.md` file and run lint, tests and security scans before merge.

Think about:

- What is `AGENTS.md` for, and what would you put in it (and keep out of it) so a coding agent behaves well in your repository?
- Which checks must run before an agent's pull request is trusted, and which run only before merge? What would you add?

## Part 3. Judge solutions written by AI tools (Update 3)

An AI tool will often give you a confident answer. Your job is to know if it is right. Answer J1, then one of J2 or J3. Treat each snippet as if a tool gave it to you in answer to the question above it.

### J1. The AI solution for E1 (dependencies)

**What we are trying to achieve.** The tool answers: "Add a `depends_on` list to each task. Run a scheduled function every minute that scans all tasks and starts any whose dependencies are COMPLETED."

Think about:

- What is right and what is risky? Think about scale, two scans starting the same task, and what COMPLETED means (PR open is not merged, and merged is not accepted).
- Write the three tests you would ask for before trusting it.
- What would you change and what would you keep?

### J2. The AI solution for a tool (E6 or E2)

**What we are trying to achieve.** The tool writes code that builds the API URL from a value the model passes in, uses a shared admin key from a `.env` file in the repository, stores the user's token in the task record, and logs request headers when a call fails.

Think about:

- List every problem you can find and say how bad each is.
- How should access and data scope be handled instead?

### J3. "All 40 tests pass"

**What we are trying to achieve.** An agent opens a pull request and says "added metrics, all 40 tests pass, lint is clean". The tests mock the database, the clock and the language model.

Think about:

- What do you still not know after reading that?
- What would you check yourself, in what order, and what would make you reject it?
- Who should check an agent's work: the same agent, another agent, or a person? Say when each is enough.

## Finish

Finish with a short reflection (5 lines at most): what did you learn while working that would change one of your earlier answers?

## Share your AI chats

If you use GPT, Claude or a similar tool for any part of this, share the chat threads (use the tool's share link) or paste the prompts and replies, unedited, for all three updates. We are not grading how little you used AI. We want to see what you asked, what you checked yourself in the code, what you rejected, and where the tool was wrong. Add a short note per update: "what I verified myself". Do not paste secrets or personal data into a chat you share.

## What we look at

- Accuracy: file paths, names and flows match the repository, not a guess.
- Depth: you followed the code, not only the README.
- Design judgment: tradeoffs, failure cases, data changes and tests are thought through.
- Reasoning with AI: good questions, checking its answers, changing your mind when a new fact appears.
- Clear writing: another engineer could act on your notes.

## The call

The final conversation is about what you sent. Expect questions such as: why this design, what breaks at 100 times the load, and what you would do if a reviewer pushed back on one part. No slides needed. Bring your notes and your chats.

Questions about the task are welcome. Reply to the invitation email.
