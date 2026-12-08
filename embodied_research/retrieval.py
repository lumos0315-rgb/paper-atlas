"""Local Qwen reranking for topic prototype grounding and paper search."""

from .core import config


class Reranker:
    def __init__(self, device="auto"):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        if device == "auto":
            device = (
                "cuda"
                if torch.cuda.is_available()
                and torch.cuda.mem_get_info()[0] > 3 * 2**30
                else "cpu"
            )
        self.device = device
        path = config()["reranker_model"]
        self.tokenizer = AutoTokenizer.from_pretrained(
            path, padding_side="left", local_files_only=True
        )
        self.model = (
            AutoModelForCausalLM.from_pretrained(
                path,
                dtype=torch.bfloat16 if device == "cuda" else torch.float32,
                local_files_only=True,
            )
            .to(device)
            .eval()
        )
        self.yes = self.tokenizer.convert_tokens_to_ids("yes")
        self.no = self.tokenizer.convert_tokens_to_ids("no")
        prefix = "<|im_start|>system\nJudge if Document satisfies Query and Instruct. Reply with exactly yes or no.<|im_end|>\n<|im_start|>user\n"
        suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        self.prefix = self.tokenizer.encode(prefix, add_special_tokens=False)
        self.suffix = self.tokenizer.encode(suffix, add_special_tokens=False)

    def score(self, query, documents):
        # The reranker is trained on these tagged inputs, not ordinary chat questions.
        prompts = [
            "<Instruct>: Retrieve scientific passages that answer the research question.\n<Query>: "
            + query
            + "\n<Document>: "
            + doc
            for doc in documents
        ]
        scores = []
        for start in range(0, len(prompts), 4):
            encoded = self.tokenizer(
                prompts[start : start + 4],
                padding=False,
                truncation=True,
                max_length=1024 - len(self.prefix) - len(self.suffix),
                add_special_tokens=False,
                return_attention_mask=False,
            )
            inputs = self.tokenizer.pad(
                {
                    "input_ids": [
                        self.prefix + x + self.suffix for x in encoded["input_ids"]
                    ]
                },
                padding=True,
                return_tensors="pt",
            ).to(self.device)
            with self.torch.inference_mode():
                logits = (
                    self.model(**inputs, logits_to_keep=1)
                    .logits[:, -1, [self.no, self.yes]]
                    .float()
                )
                scores.extend(logits.softmax(dim=-1)[:, 1].cpu().tolist())
        return scores
