# Memory evaluation

The runner defaults to fictional workshop cases checked against a repository-owned source file. The test suite needs neither personal memory files nor a model endpoint.

For a personal comparison, use a private copy of the case file and a separate copy of the memory store. Paired mode defaults to local Qwen at `http://127.0.0.1:8888/v1`.

```sh
python evals/gold_eval.py --mode paired --cases /path/to/private-cases.json --storage /path/to/private-memory-copy
```

A remote paired run requires an explicit `--allow-remote`, an HTTPS `GOLD_EVAL_BASE_URL`, and a `GOLD_EVAL_MODEL`. Use `GOLD_EVAL_API_KEY` only if that endpoint needs it. Paired runs can send case questions, retrieved memory, answer keys, and model answers to the selected endpoint. The runner doesn't switch endpoints when the selected model is unavailable. Keep personal case files, inputs, and result artifacts outside the checkout.
