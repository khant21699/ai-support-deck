import logging

from fastapi import APIRouter, Depends, HTTPException

from app.core.db import get_db
from app.core.deps import get_current_user, require_admin
from app.llm import LLMError, embed
from app.schemas import KbArticleIn, KbArticleOut
from app.services.chunking import chunk_text

log = logging.getLogger(__name__)
router = APIRouter(prefix="/kb/articles", tags=["knowledge base"])


def save_chunks(db, article_id: int, title: str, body: str):
    """Split the article into chunks and embed them so they can be searched. Replaces any old chunks."""
    pieces = chunk_text(f"{title}\n\n{body}")
    try:
        vectors = embed(pieces)
    except LLMError:
        log.warning("Saving '%s' without embeddings (it will not show up in search until `make reindex`)", title)
        vectors = [None] * len(pieces)

    db.execute("DELETE FROM kb_chunks WHERE article_id = %s", [article_id])
    for number, (piece, vector) in enumerate(zip(pieces, vectors, strict=False)):
        db.execute(
            "INSERT INTO kb_chunks (article_id, ordinal, content, embedding) VALUES (%s, %s, %s, %s::vector)",
            [article_id, number, piece, str(vector) if vector else None],
        )


@router.get("", response_model=list[KbArticleOut])
def list_articles(db=Depends(get_db), _=Depends(get_current_user)):
    return db.execute("SELECT * FROM kb_articles ORDER BY updated_at DESC").fetchall()


@router.post("", response_model=KbArticleOut, status_code=201)
def create_article(data: KbArticleIn, db=Depends(get_db), _=Depends(require_admin)):
    article = db.execute(
        "INSERT INTO kb_articles (title, body) VALUES (%s, %s) RETURNING *", [data.title, data.body]
    ).fetchone()
    save_chunks(db, article["id"], data.title, data.body)
    db.commit()
    return article


@router.put("/{article_id}", response_model=KbArticleOut)
def update_article(article_id: int, data: KbArticleIn, db=Depends(get_db), _=Depends(require_admin)):
    article = db.execute(
        "UPDATE kb_articles SET title = %s, body = %s, updated_at = now() WHERE id = %s RETURNING *",
        [data.title, data.body, article_id],
    ).fetchone()
    if not article:
        raise HTTPException(404, "Article not found")
    save_chunks(db, article_id, data.title, data.body)
    db.commit()
    return article


@router.delete("/{article_id}", status_code=204)
def delete_article(article_id: int, db=Depends(get_db), _=Depends(require_admin)):
    # Its chunks are deleted by the database (ON DELETE CASCADE in table.sql).
    deleted = db.execute("DELETE FROM kb_articles WHERE id = %s RETURNING id", [article_id]).fetchone()
    if not deleted:
        raise HTTPException(404, "Article not found")
    db.commit()
