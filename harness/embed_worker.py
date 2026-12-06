"""在 embeddinggemma-2 的虛擬環境裏運行的向量工作進程（由 embed.py 啟動）。
stdin/stdout 每行一個 JSON：{"id":1,"texts":[...],"task":"Document"} -> {"id":1,"vectors":[[...]]}
"""
import json
import os
import sys

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def main():
    model_dir, device, dims = sys.argv[1], sys.argv[2], int(sys.argv[3])
    import torch
    from sentence_transformers import SentenceTransformer
    if device == "cuda" and not torch.cuda.is_available():
        device = "cpu"
    dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
    model = SentenceTransformer(model_dir, device=device, local_files_only=True, trust_remote_code=False,
                                model_kwargs={"dtype": dtype},
                                config_kwargs={"vision_config": None, "audio_config": None})
    model.max_seq_length = 2048
    sys.stdout.write(json.dumps({"ready": True, "device": device}) + "\n")
    sys.stdout.flush()
    for line in sys.stdin:
        try:
            req = json.loads(line)
            v = model.encode(req["texts"], prompt_name=req.get("task", "Document"), normalize_embeddings=True,
                             truncate_dim=dims, show_progress_bar=False, batch_size=4)
            out = {"id": req["id"], "vectors": [[round(float(x), 6) for x in row] for row in v]}
        except Exception as e:  # noqa: BLE001
            out = {"id": req.get("id") if isinstance(req, dict) else None, "error": str(e)}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
