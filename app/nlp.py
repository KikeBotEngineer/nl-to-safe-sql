import re
import unicodedata
from functools import cache

_EXTRA = str.maketrans({"ø": "o", "ł": "l", "ß": "ss", "đ": "d"})


def normalize(text: str) -> str:
    """Minúsculas, sin acentos, puntuación (salvo '#') como espacio, espacios colapsados."""
    text = unicodedata.normalize("NFKD", text.lower().translate(_EXTRA))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w#\s]|_", " ", text).split())


@cache
def _nlp():
    import spacy

    return spacy.load("es_core_news_sm")


def lemmas(text: str) -> list[str]:
    out = (normalize(t.lemma_) for t in _nlp()(text) if not t.is_punct and not t.is_space)
    return [x for x in out if x]
