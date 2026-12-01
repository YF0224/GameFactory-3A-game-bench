# Engine environment for generation and refinement

First read the repository's `agent_skills/setting_overview.md`, then consult the skill and context
that match the current game engine.
Engine builds, runs, asset imports, and playtests use the public entry points of the current
`engine_adapters/<engine>/`.
Install locations and recording-tool paths come from the local environment or task configuration;
do not carry over absolute paths from another machine.
Only modify this round's candidate project; the original project, the dataset, and the formal
evaluation code stay read-only.
Record playtest errors and unverified items faithfully in repair_report.md; never pass off a static
check as a successful run.
