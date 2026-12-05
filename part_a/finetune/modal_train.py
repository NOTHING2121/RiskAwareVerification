"""LoRA SFT of Qwen/Qwen3.5-4B on Modal (Research Plan A2: train once, thinking disabled).

- Loss only on the assistant answer (the JSON verdict); prompt tokens are masked.
- Chat template with enable_thinking=False, identical to inference.
- LoRA on the language model's linear layers only (vision tower untouched).
- The adapter is saved to the Modal volume "qwen-diagnostic" under adapters/<run_name>.

Usage (from the repo root):
  .venv-modal/bin/modal run part_a/finetune/modal_train.py --run-name q1-lora-v1
"""

from __future__ import annotations

import modal

APP = "qwen-diagnostic-train"
BASE_MODEL = "Qwen/Qwen3.5-4B"
VOL = modal.Volume.from_name("qwen-diagnostic", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch", "transformers", "peft", "accelerate", "datasets")
    .env({"HF_HOME": "/vol/hf"})
    .add_local_file("part_a/finetune/data/train.jsonl", "/data/train.jsonl")
)
app = modal.App(APP, image=image)


@app.function(gpu="L40S", volumes={"/vol": VOL}, timeout=3 * 3600)
def train(run_name: str, epochs: float = 3.0, lr: float = 1e-4, rank: int = 16, max_len: int = 4096,
          eval_frac: float = 0.1, seed: int = 20261205) -> dict:
    import json
    import random

    import torch
    import transformers
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForImageTextToText, AutoTokenizer, Trainer, TrainingArguments

    tok = AutoTokenizer.from_pretrained(BASE_MODEL)
    model = AutoModelForImageTextToText.from_pretrained(BASE_MODEL, torch_dtype=torch.bfloat16, device_map="cuda")
    model.config.use_cache = False

    # LoRA targets: every nn.Linear in the language model (not the vision tower, not lm_head)
    targets = sorted({n for n, m in model.named_modules()
                      if isinstance(m, torch.nn.Linear) and "visual" not in n and "vision" not in n
                      and not n.endswith("lm_head")})
    model = get_peft_model(model, LoraConfig(r=rank, lora_alpha=2 * rank, lora_dropout=0.05,
                                             target_modules=targets, task_type="CAUSAL_LM"))
    model.print_trainable_parameters()
    model.enable_input_require_grads()

    rows = [json.loads(l) for l in open("/data/train.jsonl")]

    def encode(r):
        prompt = tok.apply_chat_template(r["messages"][:2], tokenize=False, add_generation_prompt=True,
                                         enable_thinking=False)
        answer = r["messages"][2]["content"] + "<|im_end|>\n"
        p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
        a_ids = tok(answer, add_special_tokens=False)["input_ids"]
        ids = (p_ids + a_ids)[-max_len:]
        labels = ([-100] * len(p_ids) + a_ids)[-max_len:]
        return {"input_ids": ids, "labels": labels}

    random.Random(seed).shuffle(rows)
    n_eval = max(1, int(len(rows) * eval_frac))
    enc = [encode(r) for r in rows]
    train_ds, eval_ds = enc[n_eval:], enc[:n_eval]
    longest = max(len(e["input_ids"]) for e in enc)

    def collate(batch):
        L = max(len(b["input_ids"]) for b in batch)
        pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
        ids = torch.tensor([b["input_ids"] + [pad] * (L - len(b["input_ids"])) for b in batch])
        lab = torch.tensor([b["labels"] + [-100] * (L - len(b["labels"])) for b in batch])
        att = torch.tensor([[1] * len(b["input_ids"]) + [0] * (L - len(b["input_ids"])) for b in batch])
        return {"input_ids": ids, "labels": lab, "attention_mask": att}

    out_dir = f"/vol/adapters/{run_name}"
    total_steps = max(1, int(len(train_ds) / 16 * epochs))
    args = TrainingArguments(
        output_dir=f"/vol/checkpoints/{run_name}", num_train_epochs=epochs, learning_rate=lr,
        per_device_train_batch_size=2, per_device_eval_batch_size=2, gradient_accumulation_steps=8,
        lr_scheduler_type="cosine", warmup_steps=max(1, int(0.05 * total_steps)), bf16=True, logging_steps=5,
        eval_strategy="epoch", save_strategy="no", report_to=[], seed=seed,
        gradient_checkpointing=True, gradient_checkpointing_kwargs={"use_reentrant": False},
        remove_unused_columns=False)
    trainer = Trainer(model=model, args=args, train_dataset=train_ds, eval_dataset=eval_ds, data_collator=collate)
    result = trainer.train()
    metrics = trainer.evaluate()
    model.save_pretrained(out_dir)
    tok.save_pretrained(out_dir)
    info = {"run_name": run_name, "base_model": BASE_MODEL, "n_train": len(train_ds), "n_eval": len(eval_ds),
            "longest_tokens": longest, "epochs": epochs, "lr": lr, "rank": rank, "max_len": max_len,
            "train_loss": result.training_loss, "eval": metrics, "transformers": transformers.__version__,
            "log": trainer.state.log_history}
    with open(f"{out_dir}/train_info.json", "w") as f:
        json.dump(info, f, indent=1)
    VOL.commit()
    return info


@app.local_entrypoint()
def main(run_name: str = "q1-lora-v1", epochs: float = 3.0, lr: float = 1e-4, rank: int = 16):
    import json
    from pathlib import Path
    info = train.remote(run_name, epochs=epochs, lr=lr, rank=rank)
    Path("part_a/finetune/runs").mkdir(parents=True, exist_ok=True)
    Path(f"part_a/finetune/runs/{run_name}_train_info.json").write_text(json.dumps(info, indent=1, default=str))
    print(json.dumps({k: v for k, v in info.items() if k != "log"}, indent=1, default=str))
