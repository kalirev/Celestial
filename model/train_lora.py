"""
LoRA fine-tune for the two domain models (Celestial pilot, D/Xcan analyst) on the 3070 laptop (8 GB).

Data: JSONL, one conversation per line, OpenAI-style:
  {"tools": [...optional MCP tool schemas...],
   "messages": [{"role": "system", ...}, {"role": "user", ...},
                {"role": "assistant", "tool_calls": [...]},
                {"role": "tool", "name": "...", "content": "..."},
                {"role": "assistant", "content": "..."}]}

Usage:
  python train_lora.py --domain celestial
  python train_lora.py --domain dxcan --base unsloth/Qwen3.5-4B --qlora   # 4B only fits in 4-bit
Check against the current Unsloth Qwen3.5 notebook if the loader API has moved.
"""
import argparse
import json
from pathlib import Path

from unsloth import FastModel  # import before transformers/trl
from datasets import load_dataset
from trl import SFTConfig, SFTTrainer
from unsloth.chat_templates import train_on_responses_only

p = argparse.ArgumentParser()
p.add_argument("--domain", required=True, help="folder under data/ holding train.jsonl + eval.jsonl, e.g. astro_calc, celestial, dxcan")
p.add_argument("--base", default="unsloth/Qwen3.5-2B")
p.add_argument("--qlora", action="store_true", help="4-bit base; needed for 4B on 8 GB, worse quality on Qwen3.5")
p.add_argument("--seq", type=int, default=4096)
p.add_argument("--epochs", type=float, default=2)
p.add_argument("--rank", type=int, default=16)
p.add_argument("--batch", type=int, default=1, help="examples per step on the GPU; short data (calc) fits 8+")
p.add_argument("--accum", type=int, default=8, help="steps to accumulate; effective batch = batch x accum")
args = p.parse_args()

data_dir = Path("data") / args.domain
out_dir = Path("runs") / f"{args.domain}-{args.base.split('/')[-1]}"

model, tokenizer = FastModel.from_pretrained(
    model_name=args.base,
    max_seq_length=args.seq,
    load_in_4bit=args.qlora,
    full_finetuning=False,
)
model = FastModel.get_peft_model(
    model,
    r=args.rank,
    lora_alpha=args.rank * 2,
    lora_dropout=0,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    use_gradient_checkpointing="unsloth",  # the main VRAM saver on 8 GB
    random_state=42,
)

ds = load_dataset("json", data_files={"train": str(data_dir / "train.jsonl"),
                                      "eval": str(data_dir / "eval.jsonl")})


def render(ex):
    tools = ex.get("tools")
    if isinstance(tools, str):
        tools = json.loads(tools)
    msgs = ex["messages"]
    if isinstance(msgs, str):  # tool-call data is stored as a JSON string
        msgs = json.loads(msgs)
    text = tokenizer.apply_chat_template(msgs, tools=tools or None, tokenize=False)
    return {"text": text}


ds = ds.map(render, remove_columns=ds["train"].column_names)
print("\n===== first training example as the model sees it =====\n" + ds["train"][0]["text"][:2500] + "\n=====\n", flush=True)

trainer = SFTTrainer(
    model=model,
    tokenizer=tokenizer,
    train_dataset=ds["train"],
    eval_dataset=ds["eval"],
    args=SFTConfig(
        dataset_text_field="text",
        max_seq_length=args.seq,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        num_train_epochs=args.epochs,
        learning_rate=1e-4,
        lr_scheduler_type="cosine",
        warmup_steps=10,
        bf16=True,  # Ampere has bf16
        logging_steps=5,
        eval_strategy="epoch",
        save_strategy="epoch",
        output_dir=str(out_dir),
        report_to="none",
        seed=42,
    ),
)
# Loss only on what the model says/calls, not on prompts or tool outputs.
trainer = train_on_responses_only(
    trainer,
    instruction_part="<|im_start|>user\n",
    response_part="<|im_start|>assistant\n",
)
trainer.train()

model.save_pretrained(out_dir / "lora")
tokenizer.save_pretrained(out_dir / "lora")
# GGUF for Ollama / llama.cpp; q4_k_m keeps a 2B tiny and a 4B under 3 GB.
model.save_pretrained_gguf(str(out_dir / "gguf"), tokenizer, quantization_method="q4_k_m")
print(f"done → {out_dir}")
