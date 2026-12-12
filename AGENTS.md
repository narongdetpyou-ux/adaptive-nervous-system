# Working on ANS

Read [CONTRIBUTING.md](CONTRIBUTING.md) before starting a work round. Its owner-collaboration section governs decisions, evidence and the Thai handoff. Use the [pull request template](.github/PULL_REQUEST_TEMPLATE.md) when preparing a change.

When the owner invokes “ทีม ANS”, load [the Codex team workflow](docs/ANS_CODEX_TEAM_TH.md) and coordinate `ans_protocol`, `ans_developer`, `ans_reviewer`, and `ans_expert` according to the task as the primary Codex session. Give each agent the task, current base or head commit, allowed scope, and expected handoff. For code, evidence integrity, or CI reviews, use `ans_reviewer`. For a request to assess scientific claims, alternative explanations, or experimental design, route the question and the prespecified protocol to [`ans_expert`](.codex/agents/ans_expert.toml). For mixed reviews, give both agents the same revision and keep their findings distinct.

`ans_expert` is a read-only AI evaluator. Keep reserved seeds sealed. The evaluator reports what the cited evidence supports, competing explanations, remaining uncertainties, and a proposed discriminating test to the lead. It cannot change files, post to GitHub, run CI, merge, change criteria, or select new settings.
