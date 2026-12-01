"""Re-embed every knowledge base chunk with the embedding model from your settings.

Run this after changing EMBED_PROVIDER, EMBED_MODEL or EMBED_DIM:   python -m scripts.reindex
If the vector size changed, the column is resized first (old vectors are dropped, because
vectors from different models cannot be compared).
"""
from app.core.config import settings
from app.core.db import connect
from app.llm import embed

BATCH_SIZE = 32


def main():
    with connect() as db:
        # What size is the column right now?
        current_size = db.execute(
            "SELECT atttypmod AS size FROM pg_attribute "
            "WHERE attrelid = 'kb_chunks'::regclass AND attname = 'embedding'"
        ).fetchone()["size"]
        if current_size != settings.embed_dim:
            print(f"Resizing the embedding column from {current_size} to {settings.embed_dim}")
            db.execute(f"ALTER TABLE kb_chunks ALTER COLUMN embedding TYPE vector({int(settings.embed_dim)}) USING NULL")
            db.commit()

        chunks = db.execute("SELECT id, content FROM kb_chunks ORDER BY id").fetchall()
        print(f"Embedding {len(chunks)} chunks with {settings.embed_provider}:{settings.embed_model}")

        for start in range(0, len(chunks), BATCH_SIZE):
            batch = chunks[start : start + BATCH_SIZE]
            vectors = embed([chunk["content"] for chunk in batch])
            for chunk, vector in zip(batch, vectors, strict=False):
                db.execute("UPDATE kb_chunks SET embedding = %s::vector WHERE id = %s", [str(vector), chunk["id"]])
            db.commit()
            print(f"  {start + len(batch)}/{len(chunks)}")
        print("Done.")


if __name__ == "__main__":
    main()
