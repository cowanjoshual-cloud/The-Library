# Managing model assignments

The Librarian owns the inventory and chooses among real test results. Keep the main model and quantization in the host service environment. Leave production memory under LIBRARY_HOME. Provider credentials never belong in a folio or a source file.

## Follow one assignment

1. With LIBRARY_MODEL_AUDIT=1 the worker looks for changes hourly when idle. It screens up to four pending models at a time, yields between requests, checks for more after ten minutes and retests after twelve hours. A manual refresh uses the same cache. The recorded next check is the earliest eligible time. Pause idle work to pause scheduled checks.
2. Google pricing and supported methods, OpenRouter and Nous model pricing, Ollama inventory, configured accounts and private room presence feed a local catalog. A failed source is marked stale. OpenRouter reads the shared daily balance from /key and deducts attempts between checks. Headers and retry delays are recorded when supplied. Per-account limits remain unknown when the service doesn't provide them.
3. Every probe is a synthetic JSON test with five independently checked answers. Three correct answers and a pass for the intended role are required. This measures basic instruction following and simple reasoning. It cannot establish real-world coding or research quality. Do not treat the Librarian's explanation as measured data. Read the recorded results.
4. Qwen selects assignments from passing candidates using the scores, time and available quota. Only a tested, in-date candidate for that role can be selected. Invalid choices leave the panel local. Unknown rates are explicitly marked. A limited or failing route is suspended and the next audit can reassign it.
5. The Librarian writes a standalone public_task when it wants a provider to work on a public subproblem. That text is sent to the selected provider. Treat it as a disclosure to that provider. Instructions and simple secret checks reduce accidental disclosure but do not guarantee confidentiality. Never forward the whole notebook. For private work omit public_task. Local actions still use the host. Specialist proposals, failed calls, tool results and the Librarian's acceptance decision go in the folio. An appearance request can send visual settings directly. A remote reviewer receives only the supplied brief.
6. See library/providers.json for the inventory, assignments and test results. The desktop API uses GET /api/jarvis/models and POST queues a refresh. The legacy panel editor sets the local execution model. Use the catalog for the separate external assignments.

## Accounts and limits

Use a protected provider file named by LIBRARY_PROVIDER_ENV or individual environment variables. A free model listing does not prove that billing is disabled on a project. Use a project without paid billing for Google. Jarvis uses GEMINI_API_KEY for Gemini 4 Live. There is no switch to a CPU chat model or a paid model. A quota failure leaves direct work and status commands available. Microphone recognition runs on the desktop, Google returns conversational speech, and local reports can be spoken without sending their content to Google.

| Route | Requirements |
|---|---|
| Google | Jarvis only (gemini-live-1, free tier). Check [pricing](https://aistudio.google.com/docs/pricing) and [limits](https://aistudio.google.com/docs/rate-limits). Gemma is documented on the no-charge tier. Set LIBRARY_GOOGLE_FREE_PROJECT=1 only for a confirmed free project to admit additional listed text models. |
| Nvidia NIM | Library lane. nvidia/* ids route through OpenRouter with OPENROUTER_API_KEY; rate limits are per-model, so rotate across the nemotron family (config/models.json `nvidia_rotating`). Per-model free quotas: `:free` ids are zero-price. |
| OpenRouter | OPENROUTER_API_KEY. Require explicit :free identifiers and zero input, output and request prices. Submit a zero price ceiling. See [account limits](https://openrouter.ai/docs/api/reference/limits). |
| Nous | NOUS_API_KEY for the direct [Portal](https://portal.nousresearch.com/docs) endpoint. Only zero-price :free models qualify. Hermes login tokens are never copied. |
| Ollama | The local service lists installed models. Benchmark resident local models to avoid resource contention during a load. Cloud is separate. |
| Groq, Cerebras, Mistral, Ollama Cloud | Use GROQ_API_KEY, CEREBRAS_API_KEY, MISTRAL_API_KEY or OLLAMA_API_KEY. Confirm free-only accounts before declaring their comma-separated provider IDs in LIBRARY_FREE_ACCOUNTS. IDs are groq, cerebras, mistral and ollama-cloud. The operator must keep paid billing disabled on these accounts. |
| ChatGPT Work and GitHub Copilot | Direct mesh tool with the exact online peer name. Work needs an active turn. Copilot uses the CLI agent on its machine. Neither connection establishes free API entitlement. Keep these available for explicitly requested peer tasks. |

An installed provider, online agent, successful probe and selected model are four different facts. The service never upgrades an account or changes billing.
