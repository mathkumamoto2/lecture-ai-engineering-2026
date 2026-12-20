"""公開済みの検索語のみを埋め込む。配布教材や回答の読み込みは不要。"""

import argparse
import asyncio
import json
import math
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def queries():
    records = (HERE / "retrieval.jsonl").read_text(encoding="utf-8").splitlines()
    return sorted({
        query
        for line in records
        for name, query, _ in json.loads(line)["calls"]
        if name == "vector_search"
    })


def validate(vectors):
    if sorted(vectors) != queries() or any(
        len(v) != 768 or not all(math.isfinite(x) for x in v) or not any(v)
        for v in vectors.values()
    ):
        raise ValueError("検索語が異なるか、埋め込みの次元・値が不正です")


async def generate(quri, output):
    sys.path.insert(0, str(quri.resolve() / "apps/demo-api"))
    from google import genai
    from src.infrastructure.embeddings import GeminiEmbedder

    texts = queries()
    if len(texts) != 8:
        raise ValueError("想定した8件と検索語数が異なります")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    try:
        embedder = GeminiEmbedder(client)
        vectors = {text: await embedder.embed(text) for text in texts}
    finally:
        await client.aio.aclose()
        client.close()
    validate(vectors)
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(vectors, ensure_ascii=False), encoding="utf-8")
    print(f"{embedder.model.name} / {len(vectors)} queries / 768 dimensions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quri", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    asyncio.run(generate(args.quri, args.output))
