The web app talks to the orchestrator over this HTTP API on **http://127.0.0.1:5700**, and you can too. Request bodies
are JSON. Generated from the routes in `orchestrator/main.py`.

```bash
curl -X POST http://127.0.0.1:5700/api/tasks -H 'Content-Type: application/json' \
     -d '{"goal": "Add a /health endpoint with a test"}'
```

## Endpoints {#endpoints}

{{http_api}}
