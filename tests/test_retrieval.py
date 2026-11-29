# BM25 + 벡터 하이브리드 검색 테스트 (임베딩은 가짜)
from src.retrieval import bigrams, bm25_scores, select_hybrid
from src.schemas import Chunk, Source


def _c(i: str, text: str) -> Chunk:
    return Chunk(chunk_id=i, text=text, source=Source(filename="a.pdf", file_type="pdf"))


def test_korean_bigrams():
    assert bigrams("입찰 참가") == ["입찰", "찰참", "참가"]


def test_bm25_ranks_matching_chunk_first():
    docs = [bigrams("납품 장소는 부산"), bigrams("입찰참가자격 소기업 확인서"), bigrams("가격 산정")]
    s = bm25_scores(bigrams("입찰참가자격"), docs)
    assert s.index(max(s)) == 1


def test_hybrid_returns_top_k_in_rank_order():
    chunks = [_c("a", "납품 장소는 부산"), _c("b", "입찰참가자격 소기업 확인서 제출"), _c("c", "가격 산정 방법")]
    fake_embed = lambda texts: [[1.0, 0.0] if "입찰참가자격" in t else [0.0, 1.0] for t in texts]  # noqa: E731
    out = select_hybrid(chunks, "입찰참가자격 제출서류", k=2, embed=fake_embed)
    assert [c.chunk_id for c in out][0] == "b" and len(out) == 2


def test_k_larger_than_corpus_returns_all():
    chunks = [_c("a", "하나"), _c("b", "둘")]
    out = select_hybrid(chunks, "하나", k=10, embed=lambda t: [[1.0, 0.0]] * len(t))
    assert len(out) == 2
