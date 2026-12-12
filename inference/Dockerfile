# Self-hosted open-weight model behind an OpenAI-compatible API (llama.cpp server), sized for Cloud Run CPU.
# The GGUF weights are downloaded at build time and baked into the image, so a cold start needs no
# extra download. Pin MODEL_URL to a specific file; swap it to change the model.
FROM ghcr.io/ggml-org/llama.cpp:server

ARG MODEL_URL=https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/main/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf
ARG MODEL_ALIAS=qwen2.5-coder-1.5b-instruct
ADD ${MODEL_URL} /models/model.gguf

# llama-server reads its flags from LLAMA_ARG_* variables. LLAMA_API_KEY is injected at deploy time
# from Secret Manager, never baked into the image.
ENV LLAMA_ARG_MODEL=/models/model.gguf \
    LLAMA_ARG_ALIAS=${MODEL_ALIAS} \
    LLAMA_ARG_HOST=0.0.0.0 \
    LLAMA_ARG_PORT=8080 \
    LLAMA_ARG_CTX_SIZE=4096 \
    LLAMA_ARG_N_PARALLEL=1 \
    LLAMA_ARG_THREADS=4

EXPOSE 8080
