# Agents and access

```bash
av driver agent create trainer                 # prints a token once; the agent sends AV_AGENT_TOKEN
av driver access allow trainer --mount train-v3 --mode overlay
av driver access deny trainer --mount eval-frozen
```

Agents get nothing unless a rule allows it, a deny wins, and a frozen repository never becomes writable. An improver's agent
writes only where its tool manifest allows. See the limit in [security](security.md).
