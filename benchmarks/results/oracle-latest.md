### oracle (model=oracle, cache=memory)

| Slice | Runs | Accuracy | p50 ms | p95 ms | mean ms | LLM p50 ms | DB p50 ms |
|---|---|---|---|---|---|---|---|
| all (cache miss) | 21 | 21/21 | 11 | 14 | 12 | 0 | 10 |
| easy | 5 | 5/5 | 11 | 29 | 14 | 0 | 10 |
| medium | 5 | 5/5 | 11 | 13 | 11 | 0 | 10 |
| hard | 5 | 5/5 | 12 | 14 | 12 | 0 | 11 |
| edge | 6 | 6/6 | 10 | 11 | 10 | 0 | 10 |
| cache hit | 15 | 15/15 | 0 | 0 | 0 | - | - |
