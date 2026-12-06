"""Private Modal service for the frozen q1 adapter when the Part A volume is unavailable."""

import json
import os
import subprocess
import time
from pathlib import Path

import modal

APP_NAME = "risk-aware-part-b-q1"
REVISION = "4a90b53a45f29148a38940d4c865c65b1f5ba1c3"
BASE_REVISION = "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"
app = modal.App(APP_NAME)
cache = modal.Volume.from_name("risk-aware-part-b-models", create_if_missing=True)
image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("vllm==0.34.0")
    .env({"HF_HOME": "/vol/hf"})
)


@app.cls(
    image=image,
    gpu="L40S",
    volumes={"/vol": cache},
    timeout=1800,
    startup_timeout=1800,
    scaledown_window=60,
    max_containers=1,
)
@modal.concurrent(max_inputs=16)
class Diagnostic:
    @modal.enter()
    def start(self):
        import httpx
        from huggingface_hub import snapshot_download

        self.started = time.time()
        adapter = snapshot_download(
            "yuntianbi/qwen3.5-4b-diag-lora-q1",
            revision=REVISION,
            allow_patterns=["adapter_config.json", "adapter_model.safetensors"],
        )
        self.proc = subprocess.Popen(
            [
                "vllm",
                "serve",
                "Qwen/Qwen3.5-4B",
                "--revision",
                BASE_REVISION,
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--max-model-len",
                "8192",
                "--gpu-memory-utilization",
                "0.90",
                "--dtype",
                "bfloat16",
                "--limit-mm-per-prompt",
                '{"image":0,"video":0}',
                "--enable-lora",
                "--max-lora-rank",
                "64",
                "--lora-modules",
                f"q1-lora-v1={adapter}",
            ]
        )
        while self.proc.poll() is None:
            try:
                if httpx.get("http://127.0.0.1:8000/health").is_success:
                    return
            except httpx.ConnectError:
                pass
            time.sleep(2)
        raise RuntimeError(f"vLLM startup exited {self.proc.returncode}")

    @modal.method()
    async def complete(self, messages):
        import httpx

        async with httpx.AsyncClient(timeout=600) as client:
            r = await client.post(
                "http://127.0.0.1:8000/v1/chat/completions",
                json=dict(
                    model="q1-lora-v1",
                    messages=messages,
                    temperature=0,
                    max_tokens=512,
                    chat_template_kwargs={"enable_thinking": False},
                ),
            )
            r.raise_for_status()
            return r.json()

    @modal.exit()
    def stop(self):
        start = getattr(self, "started", None)
        if start:
            path = Path("/vol/usage")
            path.mkdir(exist_ok=True)
            (
                path / f"{os.environ.get('MODAL_TASK_ID', 'gpu')}-{start}.json"
            ).write_text(
                json.dumps({"enter": start, "exit": time.time(), "gpu": "L40S"})
            )
            cache.commit()
