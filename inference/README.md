# Self-hosted inference (optional)

The app talks to any OpenAI-compatible endpoint, so this folder is only needed when you want to run
the model yourself instead of using a hosted open-weight provider.

| Piece | Choice | Why |
|---|---|---|
| Server | llama.cpp `llama-server` | OpenAI-compatible, CPU friendly, one small binary |
| Model | Qwen2.5-Coder-1.5B-Instruct, GGUF Q4_K_M (about 1.1 GB, Apache-2.0) | Strong at SQL for its size, runs on CPU |
| Weights | Baked into the container image (Artifact Registry) | No download on cold start, about $0.10 per GB-month |
| Host | Cloud Run, 4 vCPU / 8 GiB, min 0, max 1 instance | Scales to zero, so you pay only while it answers |

Bigger model: set `MODEL_URL` to the 7B GGUF and deploy on a Cloud Run L4 GPU (needs GPU quota, about
$0.67 an hour while an instance is awake, no free tier).

## Run locally

```bash
docker build -t sqlchat-llm inference/
docker run --rm -p 8080:8080 -e LLAMA_API_KEY=local-dev-key sqlchat-llm
# then in .env: LLM_BASE_URL=http://localhost:8080/v1  LLM_API_KEY=local-dev-key
```

## Deploy to Cloud Run (GitHub Actions, manual)

`.github/workflows/deploy-inference.yml` uses the same Workload Identity Federation setup as the
kyb-tool-mcp repo. One-time setup, done by you in GCP and GitHub:

1. Add the repo secrets `GCP_WIF_PROVIDER`, `GCP_SERVICE_ACCOUNT` and `GCP_PROJECT_ID` (same values as
   kyb-tool-mcp) and allow this repo in the WIF provider's attribute condition.
2. Create a Secret Manager secret named `sqlchat-llm-api-key` holding a long random string, and grant the
   Cloud Run runtime service account `roles/secretmanager.secretAccessor` on it.
3. Run the workflow from the Actions tab. It prints the service URL.
4. In Vercel set `LLM_BASE_URL=<service URL>/v1`, `LLM_MODEL=qwen2.5-coder-1.5b-instruct` and
   `LLM_API_KEY=<the same secret value>`.
