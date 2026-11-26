# Model & effort lineup

## Default lineup

| Role | Agent | Model ref | Display name | Effort |
| ---- | ----- | --------- | ------------ | ------ |
| Main auditor | `main-auditor` | `anthropic/claude-fable-5-2#high` | Claude Fable 5.2 | high |
| Verifier 1 | `verifier-glm` | `openrouter/~z-ai/glm-latest#max` | GLM Latest | max |
| Verifier 2 | `verifier-deepseek` | `openrouter/~deepseek/deepseek-pro-latest#max` | DeepSeek Pro Latest | max |

The main auditor runs on Anthropic's own `anthropic` provider; the two verifiers are reached through the `openrouter` provider. All three are chat models. "Effort" is the OpenCode model **variant**, written as the `#suffix` on the model ref (`…#high`, `…#max`).

## Why this lineup

- The **main auditor** does the deep, high-context analysis and synthesis: Claude Fable 5.2 at `high` effort — strong reasoning at a moderate cost point (`low`/`medium` undercut quality, `xhigh`/`max` cost roughly the same output tokens for little measured gain on audit workloads).
- The **verifiers** are deliberately *different model families* from the auditor and from each other. Cross-checking findings on GLM Latest (`max`) and DeepSeek Pro Latest (`max`) catches both auditor blind spots and single-model failure modes. Do not "helpfully" downgrade them to cheaper variants — verification quality is the point of the two-model design.

## Overrides

1. The orchestrator asks the lineup question at startup (see `SKILL.md` Step 0). The user's answer — including "use the defaults" — **is** an explicit model request and may be passed as the `model` argument when spawning subagents.
2. If the user names a model, resolve it to an exact `provider/model#variant` with the models tool. Never guess an ID; never silently substitute a different model.
3. Record the final lineup in `audit-report/audit-context.md` before spawning anything.
4. If a requested model or variant is unavailable in this environment, tell the user what is missing and ask them to pick from what exists before continuing.

## Notes

- Subagents use their configured model (the agent file default) unless the spawn explicitly overrides it. The session model never changes what a subagent runs on.
- Verifiers must never run on the same model as the main auditor — that would collapse the independent second opinion into a echo.