Each Goober is one CLI with a name, a provider, a default model and talents. The list below is generated from
`orchestrator/agents.py`, so it's always current. Free tiers and model line-ups change often: use **Ping** to see
what works right now.

## Free or paid {#cost}

Most Goobers cost nothing. A few CLIs have **no free tier at all**: they're in the roster because they're good, but
they only join once you sign in with a paid plan (or save a paid API key). Until then they show as *needs sign-in* and
the swarm never picks them. Once signed in, the **Paid Goobers** setting (⚙) decides how they're used: by default
**only when no free Goober fits**, so your subscription isn't spent on what a free model could do. Conversations
(chat) only include paid Goobers if you set it to *like any other Goober*.

{{cost}}

Free tiers change often (this list was checked in December 2026). The provider's own page is what counts.

## Roster {#roster}

{{roster}}

## Model overrides {#model-overrides}

Set `<NAME>_MODEL` in the keys panel (for example `SPLAT_MODEL=opencode/hy4-flash-free`) to give a Goober a different
model. If an OpenCode free model rotates out of the pool, the Goober automatically falls back to the next free one.

## Adding a Goober {#adding}

See [Development](development.html#add-goober).
