"""Etapa 2: extracción de entidades (números, fechas y nombres de los catálogos)."""
import re
from datetime import date

from rapidfuzz import fuzz, process
from spacy.lang.es.stop_words import STOP_WORDS

from app.nlp import normalize

THRESHOLD = 85  # fuzz.ratio: tolera 1-2 erratas en nombres largos, casi exacto en cortos
AMBIGUITY_GAP = 5  # puntos
MAX_NGRAM = 6
MAX_LIMIT = 100

_DOMAIN = (
    "ventas venta vendio vendieron vendido vendidas vendidos vender canciones cancion albumes "
    "album factura facturas cliente clientes artista artistas genero generos pais paises mes "
    "meses ingresos agente agentes soporte top mas detalle ano anos total cada por"
)
_NOISE = {normalize(w) for w in STOP_WORDS} | set(_DOMAIN.split())

MONTHS = {}
for _i, _names in enumerate(
    ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
     "septiembre setiembre", "octubre", "noviembre", "diciembre"], 1
):
    MONTHS.update({n: _i for n in _names.split()})
MONTH_LABEL = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]

_CONN = {"y", "a", "al", "hasta"}


def _is_range(before, conn):
    """'entre X y Y' o 'de/desde X a/hasta Y'; 'de X y Y' son dos valores, no un rango."""
    return (before == "entre" and conn == "y") or (
        before in ("de", "del", "desde") and conn in ("a", "al", "hasta"))
_RELATIVE = re.compile(
    r"\b(mes pasado|este mes|ultimo mes|ultimos \d+ meses|este ano|ano pasado|ultimo ano|"
    r"ayer|hoy|ultimo trimestre|esta semana|semana pasada|recientemente|recientes?)\b"
)

COUNTRY_ALIASES = {
    "Germany": "alemania", "USA": "estados unidos|eeuu|ee uu", "Brazil": "brasil",
    "United Kingdom": "reino unido|inglaterra", "Spain": "espana", "France": "francia",
    "Italy": "italia", "Netherlands": "paises bajos|holanda", "Norway": "noruega",
    "Sweden": "suecia", "Denmark": "dinamarca", "Finland": "finlandia", "Poland": "polonia",
    "Hungary": "hungria", "Czech Republic": "republica checa", "Belgium": "belgica",
    "Ireland": "irlanda", "Canada": "canada",
}
GENRE_ALIASES = {
    "Classical": "clasica|musica clasica", "Opera": "opera", "Latin": "latina|latino",
    "Comedy": "comedia", "Alternative": "alternativo",
    "Electronica/Dance": "electronica", "Soundtrack": "banda sonora|bandas sonoras",
    "Hip Hop/Rap": "rap|hip hop", "Science Fiction": "ciencia ficcion",
}


def _add(keys, key, value, label):
    if key:
        keys.setdefault(key, {})[value] = label


def build_index(catalogs: dict) -> dict:
    """Por catálogo: {clave normalizada: {valor: etiqueta}}."""
    idx = {"artist": {}, "genre": {}, "country": {}, "customer": {}}
    for i, name in catalogs["artists"]:
        _add(idx["artist"], normalize(name), i, name)
    for i, name in catalogs["genres"]:
        _add(idx["genre"], normalize(name), i, name)
        for a in GENRE_ALIASES.get(name, "").split("|"):
            _add(idx["genre"], a, i, name)
    for name in catalogs["countries"]:
        _add(idx["country"], normalize(name), name, name)
        for a in COUNTRY_ALIASES.get(name, "").split("|"):
            _add(idx["country"], a, name, name)
    for i, name in catalogs["customers"]:
        first, *rest = name.split()
        _add(idx["customer"], normalize(name), i, name)
        for part in (first, " ".join(rest)):  # nombre y apellido sueltos (>= 4 letras)
            if len(normalize(part)) >= 4:
                _add(idx["customer"], normalize(part), i, name)
    return idx


_last = (None, None)


def _index(catalogs):
    global _last
    if _last[0] is not catalogs:  # ponytail: un solo catálogo en caché; basta para la app
        _last = (catalogs, build_index(catalogs))
    return _last[1]


def _numbers(t, used, out, notes):
    n = len(t)
    for i, x in enumerate(t):  # invoice_id
        m = re.fullmatch(r"#(\d{1,9})", x)  # tope: cabe en INTEGER y en el esquema
        if m and int(m[1]) > 0:
            out["invoice_id"] = int(m[1])
            notes.append("invoice_hash")
            used.add(i)
            break
        if x in ("factura", "facturas"):
            j = i + 1 + (i + 1 < n and t[i + 1] in ("numero", "no", "nro", "num", "n"))
            if j < n and re.fullmatch(r"\d{1,9}", t[j]) and int(t[j]) > 0:
                out["invoice_id"] = int(t[j])
                used.add(j)
                break
    for i, x in enumerate(t):  # limit
        if i in used or not re.fullmatch(r"\d+", x) or int(x) <= 0:
            continue
        nxt = t[i + 1] if i + 1 < n else ""
        if nxt in ("canciones", "cancion", "temas") and i + 2 < n and t[i + 2] == "mas":
            nxt = "mas"  # "las 10 canciones mas vendidas"
        if (i and t[i - 1] == "top") or nxt in ("mas", "primeros", "primeras", "mejores"):
            out["limit"] = min(int(x), MAX_LIMIT)
            if int(x) > MAX_LIMIT:
                notes.append("limit_capped")
            used.add(i)
            break


def _period(start, end, label, out):
    """start/end = (año, mes); end es inclusivo. Rango semiabierto [inicio, fin)."""
    (y1, m1), (y2, m2) = start, end
    ye, me = (y2 + 1, 1) if m2 == 12 else (y2, m2 + 1)
    out["period"] = {"value": [date(y1, m1, 1).isoformat(), date(ye, me, 1).isoformat()],
                     "label": label}
    if y1 == y2:
        out["year"] = y1


def _dates(t, used, out, notes):
    n = len(t)

    def is_year(i):
        return i not in used and re.fullmatch(r"(19|20)\d\d", t[i])

    years = [i for i in range(n) if is_year(i)]
    months = [i for i in range(n) if i not in used and t[i] in MONTHS]
    used.update(months)
    if months:
        m1 = months[0]
        two = (
            len(months) > 1 and months[1] - m1 == 2 and t[m1 + 1] in _CONN
            and m1 and _is_range(t[m1 - 1], t[m1 + 1])
        )
        if len(months) > 1 + two:
            notes.append("multiple_period")
            return
        last = months[1] if two else m1
        j = last + 1 + (last + 1 < n and t[last + 1] in ("de", "del"))
        if j < n and is_year(j):
            y = int(t[j])
        elif len(years) == 1:
            y, j = int(t[years[0]]), years[0]
        else:
            notes.append("period_needs_year")
            return
        used.add(j)
        a, b = MONTHS[t[m1]], MONTHS[t[last]]
        label = f"{MONTH_LABEL[a]}{' a ' + MONTH_LABEL[b] if two else ''} de {y}"
        _period((y, a), (y + (b < a), b), label, out)
        return
    if not years:
        return
    i = years[0]
    y1 = y2 = int(t[i])
    used.add(i)
    if i + 2 < n and t[i + 1] in _CONN and is_year(i + 2) and i and _is_range(t[i - 1], t[i + 1]):
        y1, y2 = sorted((y1, int(t[i + 2])))
        used.add(i + 2)
    if any(is_year(j) for j in years):
        notes.append("multiple_period")
        return
    _period((y1, 1), (y2, 12), str(y1) if y1 == y2 else f"{y1} a {y2}", out)


def _candidates(gram, keys):
    """Entradas del catálogo con puntaje >= umbral: {valor: (puntaje, etiqueta)}."""
    hits = process.extract(gram, list(keys), scorer=fuzz.ratio, score_cutoff=THRESHOLD, limit=None)
    found = {}
    for key, score, _ in hits:
        for value, label in keys[key].items():
            if value not in found or score > found[value][0]:
                found[value] = (score, label)
    return found


def _resolve(found):
    ranked = sorted(found.items(), key=lambda kv: -kv[1][0])
    top = ranked[0][1][0]
    close = [(v, s, lb) for v, (s, lb) in ranked if top - s <= AMBIGUITY_GAP]
    items = [{"value": v, "label": lb, "match": round(s / 100, 2)} for v, s, lb in close[:5]]
    return items[0] if len(items) == 1 else {"candidates": items}


def _fuzzy(t, used, idx, out, notes):
    n = len(t)
    hits = []  # (largo, puntaje, tipo, inicio, candidatos)
    for kind, keys in idx.items():
        longest = min(max(len(k.split()) for k in keys), MAX_NGRAM)
        for size in range(1, longest + 1):
            for s in range(n - size + 1):
                if any(i in used for i in range(s, s + size)):
                    continue
                words = t[s:s + size]
                gram = " ".join(words)
                if all(w in _NOISE for w in words):
                    continue
                # los bordes con palabras vacías solo valen si el nombre es exacto
                if (words[0] in _NOISE or words[-1] in _NOISE) and gram not in keys:
                    continue
                found = _candidates(gram, keys)
                if size == 1 and len(gram) < 4:  # nombres cortos (U2, JET): solo exactos
                    found = {v: x for v, x in found.items() if x[0] == 100}
                if found:
                    hits.append((size, max(x[0] for x in found.values()), kind, s, found))
    taken = set()
    for size, _, kind, s, found in sorted(hits, key=lambda h: (-h[0], -h[1])):
        span = set(range(s, s + size))
        if span & taken:
            continue
        res = _resolve(found)
        taken |= span
        if kind not in out:
            out[kind] = res
        elif res.get("value", res) != out[kind].get("value") and f"multiple_{kind}" not in notes:
            notes.append(f"multiple_{kind}")  # no se descarta en silencio el segundo valor


def extract(question: str, catalogs: dict) -> dict:
    norm = normalize(question)
    t = norm.split()
    out, notes, used = {}, [], set()
    _numbers(t, used, out, notes)
    _dates(t, used, out, notes)
    if _RELATIVE.search(norm):
        notes.append("relative_date")
    _fuzzy(t, used, _index(catalogs), out, notes)
    out["notes"] = notes
    return out
