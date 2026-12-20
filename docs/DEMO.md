# Demo script (about 5 minutes)

A walkthrough for interviews and recorded demos. It shows the platform end to end: multi-agent
execution, MCP tool calls, RAG, human approval and the evidence a run produces.

## Before the demo (10 minutes ahead)

1. Start everything: `./scripts/dev.sh`, then open http://localhost:4300.
2. Check the header: the model chip and all three MCP chips (playwright, filesystem, github) are green.
3. In **Requirements library**, make sure `reelseat-requirements.md` is uploaded
   (from `demo-cinema/requirements/`). Upload it if not.
4. **Pick a backup run.** Runs take 5–15 minutes on the local 3B model and do not always finish
   their tests. In **History**, find a finished demo-store run whose **Test results** show a
   *Failed* cart test (Total: $50.00 instead of $105.00). You will replay it if the live run is slow.
5. Start the live run now (step 3 below), so it is well under way when the demo begins.

## The walkthrough

| Time | Show | Say |
|---|---|---|
| 0:00 | Dashboard overview | "A QA platform where AI agents test a website the way a tester would: explore it, plan tests, run them in a real browser, investigate failures and report. Everything you see comes from real execution events, nothing is simulated." |
| 0:30 | **New test session** form | Website `http://127.0.0.1:8091/book.html?movie=neon-tide`, mode **Requirements-based testing (RAG)**, `reelseat-requirements.md` ticked, instructions below. "Only allowlisted sites can be tested; the URL is checked for SSRF before anything runs." |
| 1:00 | **Story** view | Read the stage cards left to right. "Seven stages in plain English. Each sentence is written from the run's data by fixed templates, not by the model, so the summary can never contradict what happened." |
| 1:45 | Click the **Plan** card | The graph opens, zoomed to the planner. Click the **RAG retrieval** node, then a **Vector search** node. "The planner searched the requirements document. Here are the passages and their similarity scores; the tests cite these requirement IDs." |
| 2:30 | **Graph** → **Show everything** | Click an **MCP tool** node. "Every browser action is an MCP call to Microsoft's Playwright server: arguments, result, timing, retries. Each agent only sees the tools it is registered for." |
| 3:00 | **Test results** tab | Scenario table, traceability ring, screenshot gallery. Click a screenshot. "Every verdict has evidence. A test that can't be proven is marked blocked: never a false pass or a made-up defect." |
| 3:45 | **Approval** card / approval panel | "Nothing leaves the machine without a person. Issue drafts wait here; only approved ones are filed in GitHub, in one pinned repo, create-only." Approve or reject live. |
| 4:15 | **Report** tab → **Full screen** | "The Reporting Agent's report, exported through the Filesystem MCP server. Print or save as PDF for stakeholders." |
| 4:40 | Wrap-up | "LangGraph supervisor and five specialist agents, three off-the-shelf MCP servers, local RAG, and a harness of budgets, guardrails and approval checkpoints around a small local model." |

**Instructions for the live run:**

```
Check the order total rule: click the 2:00 PM showtime, type 2 into Adult tickets and 1 into
Child tickets, click Continue to checkout and verify the total.
```

The planted bug: child tickets are charged at the adult price, so the page shows **Total: $46.50**
where requirement REQ-PRC-04 says **$41.50**.

## If something goes wrong

| Problem | What to do |
|---|---|
| The live run is slow or its tests end *blocked* | Open the backup run and press **Replay**. Say: "On a 3B model running on a laptop CPU the agents often can't finish multi-step flows; the harness marks those blocked instead of guessing. A hosted model fixes this with a one-line config change." |
| An MCP chip is red | Restart with `./scripts/dev.sh`. Playwright shows *available* until a run starts; that is normal. |
| The approval times out | Nothing is filed; the report says "not reviewed (approval timed out)". That is the safe default, so it is worth pointing out. |

## Questions to expect

- **Why not let the model decide pass or fail?** It is asked for a verdict, but deterministic
  checks must agree: the expected text has to be on the page, or the result is *blocked*.
- **How do you stop prompt injection?** Website text, tool output and documents are untrusted:
  they are fenced as data in prompts, scanned for injection patterns, and the agents' tools are
  restricted, so even a fooled model can't do anything outside its permissions.
- **How would this scale?** Today it is one process with SQLite and an in-memory LangGraph
  checkpointer. Scaling means Postgres, a persistent checkpointer and a worker queue for runs
  (Phase 5).
