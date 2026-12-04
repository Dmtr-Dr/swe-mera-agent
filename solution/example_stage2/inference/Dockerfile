# Stage 2 v9 Model: v8 harness with Qwen3.8, explicitly non-thinking.
FROM vllm/vllm-openai:v0.31.0@sha256:c1c9f6fd5c109ba7f0546a59f5b2f15fb87f64c77782e90a27b648b42a8e67c3
ENV FLASHINFER_CUDA_ARCH_LIST=12.0a HF_HOME=/opt/huggingface
RUN python3 -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Qwen/Qwen3.8-27B-FP8', revision='017b9c7af6b5689d5dd426a76e0bc077eb5ca20a', local_dir='/models/Qwen3.8-27B-FP8')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
EXPOSE 8000
ENTRYPOINT ["vllm", "serve"]
CMD ["/models/Qwen3.8-27B-FP8", "--host", "0.0.0.0", "--port", "8000", "--api-key", "dummy", "--enable-prefix-caching", "--enable-prompt-tokens-details", "--kv-cache-dtype", "fp8", "--max-model-len", "131072", "--max-num-seqs", "10", "--max-num-batched-tokens", "8192", "--gpu-memory-utilization", "0.90", "--enable-chunked-prefill", "--attention-backend", "flashinfer", "--block-size", "256", "--language-model-only", "--reasoning-parser", "qwen3", "--enable-auto-tool-choice", "--tool-call-parser", "qwen3_coder", "--served-model-name", "qwen38-27b-chat", "--data-parallel-size", "2", "--tensor-parallel-size", "1", "--default-chat-template-kwargs", "{\"enable_thinking\":false,\"preserve_thinking\":false}", "--speculative-config", "{\"method\":\"mtp\",\"num_speculative_tokens\":3}"]
