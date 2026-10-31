"""Suggest published agreement items for a repair description. Suggestions only: a person always chooses."""
import re

from backend.ingestion.unified_prices import SYNONYMS

TOKEN = re.compile(r'[A-Za-z]+\d*[A-Za-z]*|\d+(?:\.\d+)?')
CJK = re.compile(r'[一-鿿]+')


def _expand(text):
    text = str(text or '')
    for group in SYNONYMS:
        if any(word in text for word in group):
            text += ' ' + ' '.join(group)
    return text


def _terms(text):
    """Latin / digit tokens (e.g. DN20) and Chinese character pairs."""
    text = _expand(text)
    latin = {t.lower() for t in TOKEN.findall(text) if len(t) >= 2}
    pairs = set()
    for run in CJK.findall(text):
        pairs.update(run[i:i + 2] for i in range(len(run) - 1))
    return latin, pairs


def recommend(publications, description, limit=8):
    """Top published items for the description: [{'publication', 'score', 'matched'}], best first.

    Score = exact size/spec tokens (3 each) + shared Chinese word pairs (1 each) + the whole item name appearing in the text (5).
    """
    want_latin, want_pairs = _terms(description)
    plain = str(description or '')
    if not want_latin and not want_pairs:
        return []
    ranked = []
    for pub in publications:
        price = pub.price
        label = f'{price.name_raw} {price.specification_raw}'
        have_latin, have_pairs = _terms(label)
        latin_hit = want_latin & have_latin
        pair_hit = want_pairs & have_pairs
        score = 3 * len(latin_hit) + len(pair_hit) + (5 if price.name_raw and price.name_raw in plain else 0)
        if score <= 0 or not (pair_hit or latin_hit):
            continue
        matched = sorted(latin_hit) + sorted(pair_hit)[:6]
        ranked.append({'publication': pub, 'score': score, 'matched': matched})
    ranked.sort(key=lambda r: (-r['score'], r['publication'].price.name_raw))
    return ranked[:limit]
