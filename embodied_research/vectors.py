"""Local Qwen embedding encoder for catalogue classification and retrieval."""

from .core import config


class Encoder:
    def __init__(self, device="auto"):
        import torch
        from transformers import AutoModel, AutoTokenizer

        cfg = config()
        torch.set_num_threads(cfg["embedding_threads"])
        if device == "auto":
            device = (
                "cuda"
                if torch.cuda.is_available()
                and torch.cuda.mem_get_info()[0] > 4 * 2**30
                else "cpu"
            )
        self.device = device
        self.torch = torch
        self.batch_size = cfg["embedding_batch"]
        self.tokenizer = AutoTokenizer.from_pretrained(
            cfg["embedding_model"], padding_side="left", local_files_only=True
        )
        self.model = (
            AutoModel.from_pretrained(
                cfg["embedding_model"],
                dtype=torch.bfloat16 if device == "cuda" else torch.float32,
                local_files_only=True,
            )
            .to(device)
            .eval()
        )

    def encode(self, texts, query=False):
        import numpy as np

        if query:
            texts = [
                "Instruct: Retrieve scientific paper evidence about robotics, vision language action models and learned world dynamics.\nQuery: "
                + x
                for x in texts
            ]
        results = []
        batch_size = self.batch_size
        for start in range(0, len(texts), batch_size):
            batch = self.tokenizer(
                texts[start : start + batch_size],
                padding=True,
                truncation=True,
                max_length=768,
                return_tensors="pt",
            ).to(self.device)
            with self.torch.inference_mode():
                hidden = self.model(**batch, use_cache=False).last_hidden_state[:, -1]
                normalized = self.torch.nn.functional.normalize(
                    hidden.float(), p=2, dim=1
                )
                results.append(normalized.cpu().numpy())
        return (
            np.concatenate(results).astype("float32")
            if results
            else np.empty((0, 1024), dtype="float32")
        )
