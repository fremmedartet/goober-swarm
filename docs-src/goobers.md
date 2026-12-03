Each Goober is one CLI with a name, a provider, a default model and talents. The list below is generated from
`orchestrator/agents.py`, so it's always current. Free tiers and model line-ups change often: use **Ping** to see
what works right now.

## Roster {#roster}

{{roster}}

## Model overrides {#model-overrides}

Set `<NAME>_MODEL` in the keys panel (for example `SPLAT_MODEL=opencode/hy4-flash-free`) to give a Goober a different
model. If an OpenCode free model rotates out of the pool, the Goober automatically falls back to the next free one.

## Adding a Goober {#adding}

See [Development](development.html#add-goober).
