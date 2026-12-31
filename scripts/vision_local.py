"""Optional, isolated process. Reads pre-staged local checkpoints ONLY."""

import base64
import io
import json
import os
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
import torch
from PIL import Image
from transformers import AutoProcessor, AutoModelForImageTextToText

request = json.load(sys.stdin)
path = sys.argv[1]
task = request["task"]
image = Image.open(io.BytesIO(base64.b64decode(request["data"]))).convert("RGB")
device = "cuda" if torch.cuda.is_available() else "cpu"
processor = AutoProcessor.from_pretrained(
    path, local_files_only=True, trust_remote_code=False
)
model = (
    AutoModelForImageTextToText.from_pretrained(
        path,
        local_files_only=True,
        trust_remote_code=False,
        torch_dtype=torch.bfloat16 if device == "cuda" else torch.float32,
    )
    .to(device)
    .eval()
)
prompt = {
    "printed": "OCR:",
    "handwritten": "انسخ النص العربي المخطوط كما هو دون شرح.",
    "svg": "Convert this figure into valid SVG code.",
}[task]
messages = [
    {
        "role": "user",
        "content": [
            {"type": "image", "image": image},
            {"type": "text", "text": prompt},
        ],
    }
]
if task == "svg":
    chat = processor.tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True
    )
    inputs = processor(text=[chat], images=[image], return_tensors="pt")
else:
    opts = (
        {
            "images_kwargs": {
                "size": {
                    "shortest_edge": processor.image_processor.min_pixels,
                    "longest_edge": 1280 * 28 * 28,
                }
            }
        }
        if task == "printed"
        else {}
    )
    inputs = processor.apply_chat_template(
        messages,
        add_generation_prompt=True,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
        **opts
    )
with torch.inference_mode():
    output = model.generate(
        **inputs.to(device),
        max_new_tokens=8192 if task == "svg" else 4096,
        do_sample=False
    )
tokens = output[0][inputs["input_ids"].shape[-1] :]
if len(tokens) >= (8192 if task == "svg" else 4096):
    raise ValueError("Incomplete inference")
text = processor.decode(tokens, skip_special_tokens=True)
if task == "svg":
    text = text[text.index("<svg") : text.rindex("</svg>") + 6]
print(json.dumps({"svg" if task == "svg" else "text": text}))
