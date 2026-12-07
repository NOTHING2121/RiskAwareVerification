"""Serve Qwen/Qwen3.5-4B (+ optional LoRA adapter) with vLLM on Modal, OpenAI-compatible.

The same server answers for the base model ("Qwen/Qwen3.5-4B") and for each LoRA adapter
listed in LORAS (model name = adapter name), so A4 compares base vs LoRA under identical
decoding. Requests must pass extra_body={"chat_template_kwargs": {"enable_thinking": False}}.

Usage:
  .venv-modal/bin/modal deploy part_a/finetune/modal_serve.py      # prints the URL
  .venv-modal/bin/modal app stop qwen-diagnostic-serve             # stop billing when done
"""

from __future__ import annotations

import os
import subprocess

import modal

APP = "qwen-diagnostic-serve"
BASE_MODEL = "Qwen/Qwen3.5-4B"
LORAS = [s for s in os.environ.get("DIAG_LORAS", "").split(",") if s]  # e.g. "q1-lora-v1"
VOL = modal.Volume.from_name("qwen-diagnostic", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("vllm")
    .env({"HF_HOME": "/vol/hf", "DIAG_LORAS": ",".join(LORAS)})
)
app = modal.App(APP, image=image)


@app.function(gpu="L40S", volumes={"/vol": VOL}, timeout=3600, scaledown_window=300, max_containers=1)
@modal.concurrent(max_inputs=16)
@modal.web_server(port=8000, startup_timeout=900)
def serve():
    loras = [s for s in os.environ.get("DIAG_LORAS", "").split(",") if s]
    cmd = ["vllm", "serve", BASE_MODEL, "--host", "0.0.0.0", "--port", "8000",
           "--max-model-len", "8192", "--gpu-memory-utilization", "0.90", "--dtype", "bfloat16",
           "--limit-mm-per-prompt", '{"image": 0, "video": 0}']
    if loras:
        cmd += ["--enable-lora", "--max-lora-rank", "64", "--lora-modules"]
        cmd += [f"{name}=/vol/adapters/{name}" for name in loras]
    subprocess.Popen(cmd)
