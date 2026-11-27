# Model & effort lineup

## Default lineup

| Role | Agent | Model ref | Display name | Effort |
| ---- | ----- | --------- | ------------ | ------ |
| Main auditor | `main-auditor` | `openrouter/~z-ai/glm-latest#high` | GLM Latest | high |
| Reviewer 1 | `reviewer1` | `openrouter/~deepseek/deepseek-pro-latest#high` | DeepSeek Pro Latest | high |
| Reviewer 2 | `reviewer2` | `openrouter/qwen/qwen3.8-flash#high` | Qwen3.8 Flash | high |

All three are chat models, reached through the `openrouter` provider in this environment. "Effort" is the OpenCode model **variant**, written as the `#suffix` on the model ref (`…#high`, `…#max`).

## Why this lineup

- The **main auditor** does the deep, high-context analysis and synthesis: GLM Latest at `high` effort.
- The **reviewers** are deliberately *different model families* from the auditor and from each other: DeepSeek Pro Latest (`high`) and Qwen3.8 Flash (`high`). Cross-checking the audit's conclusions on two independent families catches both auditor blind spots and single-model failure modes. Do not "helpfully" swap models or efforts mid-audit — the lineup was confirmed by the user at startup.

## Overrides

1. The orchestrator asks the lineup question at startup (see `SKILL.md` Step 0). The user's answer — including "use the defaults" — **is** an explicit model request and may be passed as the `model` argument when spawning subagents.
2. If the user names a model, resolve it to an exact `provider/model#variant` with the models tool. Never guess an ID; never silently substitute a different model.
3. Record the final lineup in `audit-report/audit-context.md` before spawning anything.
4. If a requested model or variant is unavailable in this environment, tell the user what is missing and ask them to pick from what exists before continuing.

## Notes

- Subagents use their configured model (the agent file default) unless the spawn explicitly overrides it. The session model never changes what a subagent runs on.
- Reviewers must never run on the same model as the main auditor — that would collapse the independent second opinion into an echo.