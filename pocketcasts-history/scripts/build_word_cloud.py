#!/usr/bin/env python3
"""Build word-cloud.json from episode titles + full transcripts.

Output is English-only: non-English surface forms are translated (Argos PT/ES→EN)
and merged. Multi-word concepts stay intact via a bilingual concept lexicon plus
high-PMI collocations mined from the corpus.

Episode indices match tables/episodes.json. Client re-ranks under filters using
episode duration for the Hours metric.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "tables"
TRANSCRIPTS = ROOT / "transcripts"
DB_PATH = TRANSCRIPTS / "full.sqlite"
OUT_PATH = TABLES / "word-cloud.json"
CACHE_PATH = TABLES / "word-cloud-translation-cache.json"

TOKEN_RE = re.compile(r"[^\W\d_]+(?:[''][^\W\d_]+)?", re.UNICODE)
WS_RE = re.compile(r"\s+")

# ---------------------------------------------------------------------------
# Stopwords (EN + PT + ES) — keep content signal only
# ---------------------------------------------------------------------------
STOP: frozenset[str] = frozenset(
    {
        # English
        "a", "an", "the", "and", "or", "but", "if", "then", "else", "when", "while",
        "of", "at", "by", "for", "with", "about", "against", "between", "into",
        "through", "during", "before", "after", "above", "below", "to", "from",
        "up", "down", "in", "out", "on", "off", "over", "under", "again", "further",
        "once", "here", "there", "all", "any", "both", "each", "few", "more",
        "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same",
        "so", "than", "too", "very", "can", "will", "just", "don", "should", "now",
        "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
        "having", "do", "does", "did", "doing", "would", "could", "should", "may",
        "might", "must", "shall", "i", "me", "my", "myself", "we", "our", "ours",
        "ourselves", "you", "your", "yours", "yourself", "yourselves", "he", "him",
        "his", "himself", "she", "her", "hers", "herself", "it", "its", "itself",
        "they", "them", "their", "theirs", "themselves", "what", "which", "who",
        "whom", "this", "that", "these", "those", "am", "as", "also", "how", "why",
        "where", "because", "until", "unless", "although", "though", "whether",
        "episode", "podcast", "show", "host", "today", "yesterday", "tomorrow",
        "week", "year", "day", "new", "news", "says", "said", "like", "get", "got",
        "one", "two", "three", "first", "second", "last", "next", "back", "still",
        "even", "well", "much", "many", "way", "thing", "things", "something",
        "everything", "nothing", "someone", "everyone", "anyone", "people", "time",
        "times", "make", "made", "know", "think", "see", "look", "come", "came",
        "go", "going", "went", "want", "need", "take", "tell", "told", "ask",
        "right", "left", "good", "bad", "big", "little", "old", "long", "great",
        "really", "actually", "maybe", "perhaps", "kind", "sort", "lot", "bit",
        "part", "percent", "number", "yes", "yeah", "okay", "ok", "please", "thanks",
        "thank", "hello", "hi", "hey", "welcome", "listen", "listening", "subscribe",
        "follow", "share", "support", "patreon", "sponsor", "advertisement", "ad",
        "break", "music", "soundbite", "transcript", "copyright", "reserved",
        # Contractions English speech leftovers
        "it's", "i'm", "that's", "there's", "they're", "we're", "you're", "he's",
        "she's", "who's", "what's", "where's", "how's", "let's", "don't", "doesn't",
        "didn't", "can't", "couldn't", "won't", "wouldn't", "shouldn't", "isn't",
        "aren't", "wasn't", "weren't", "haven't", "hasn't", "hadn't", "i've",
        "we've", "they've", "you've", "i'll", "we'll", "they'll", "you'll",
        "i'd", "we'd", "they'd", "you'd", "gonna", "wanna", "gotta", "kinda",
        "sorta", "yeah", "yep", "nope", "ok", "okay", "hmm", "uh", "um", "ah",
        "oh", "wow", "right", "well", "mean", "means", "say", "says", "said",
        "saying", "know", "knows", "knew", "knowing", "think", "thinks", "thought",
        "look", "looks", "looking", "looked", "come", "comes", "coming", "came",
        "go", "goes", "going", "went", "gone", "get", "gets", "getting", "got",
        "gotten", "make", "makes", "making", "made", "take", "takes", "taking",
        "took", "taken", "give", "gives", "giving", "gave", "given", "tell",
        "tells", "telling", "told", "ask", "asks", "asking", "asked", "want",
        "wants", "wanted", "need", "needs", "needed", "try", "tries", "trying",
        "tried", "use", "uses", "using", "used", "seem", "seems", "seemed",
        "around", "really", "actually", "basically", "literally", "maybe",
        "perhaps", "probably", "certainly", "definitely", "absolutely", "quite",
        "rather", "already", "still", "even", "also", "just", "only", "almost",
        "always", "never", "often", "sometimes", "usually", "ever", "else",
        "something", "anything", "everything", "nothing", "someone", "anyone",
        "everyone", "somebody", "anybody", "everybody", "thing", "things",
        "stuff", "lot", "lots", "bit", "bits", "kind", "kinds", "sort", "sorts",
        "part", "parts", "way", "ways", "point", "points", "fact", "facts",
        "case", "cases", "example", "examples", "question", "questions",
        "answer", "answers", "idea", "ideas", "problem", "problems", "issue",
        "issues", "place", "places", "number", "numbers", "percent", "percentage",
        "year", "years", "month", "months", "week", "weeks", "day", "days",
        "hour", "hours", "minute", "minutes", "today", "tonight", "tomorrow",
        "yesterday", "morning", "afternoon", "evening", "night", "weekend",
        "start", "started", "starting", "begin", "began", "beginning", "end",
        "ended", "ending", "continue", "continued", "put", "puts", "putting",
        "keep", "keeps", "keeping", "kept", "let", "lets", "letting", "leave",
        "leaves", "leaving", "left", "call", "calls", "calling", "called",
        "talk", "talks", "talking", "talked", "speak", "speaks", "speaking",
        "spoke", "hear", "hears", "hearing", "heard", "listen", "listens",
        "listening", "listened", "show", "shows", "showing", "showed", "shown",
        "happen", "happens", "happening", "happened", "become", "becomes",
        "becoming", "became", "remain", "remains", "remaining", "remained",
        "include", "includes", "including", "included", "according", "across",
        "among", "within", "without", "through", "throughout", "toward",
        "towards", "upon", "via", "per", "versus", "vs", "etc", "mr", "mrs",
        "ms", "dr", "prof", "sir", "guys", "folks", "thanks", "thank", "please",
        "sorry", "hello", "welcome", "goodbye", "bye", "cheers",
        "country", "countries", "people", "world", "public", "national",
        "state", "states", "house", "white", "american", "americans",
        # Portuguese
        "o", "os", "as", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos",
        "em", "no", "na", "nos", "nas", "ao", "aos", "à", "às", "pelo", "pela",
        "pelos", "pelas", "por", "para", "pra", "com", "sem", "sob", "sobre", "entre",
        "até", "ate", "após", "apos", "antes", "depois", "durante", "como", "mais",
        "menos", "muito", "muita", "muitos", "muitas", "pouco", "pouca", "já", "ja",
        "ainda", "também", "tambem", "só", "so", "não", "nao", "sim", "ou", "mas",
        "porém", "porem", "porque", "quando", "onde", "quem", "qual", "quais",
        "que", "se", "ser", "estar", "ter", "haver", "fazer", "foi", "era", "são",
        "sao", "está", "esta", "estão", "estao", "tem", "têm", "temos", "eu", "você",
        "voce", "vocês", "voces", "ele", "ela", "eles", "elas", "nós", "nos", "meu",
        "minha", "seu", "sua", "seus", "suas", "esse", "essa", "esses", "essas",
        "este", "esta", "isto", "isso", "aqui", "ali", "lá", "la", "hoje", "ontem",
        "amanhã", "amanha", "agora", "então", "entao", "assim", "bem", "mal",
        "tudo", "nada", "alguém", "alguem", "ninguém", "ninguem", "outro", "outra",
        "outros", "outras", "mesmo", "mesma", "cada", "todo", "toda", "todos",
        "todas", "qualquer", "ep", "programa", "podcast", "áudio", "audio", "olá",
        "ola", "oi", "vamos", "vai", "vou", "pode", "podem", "deve", "devem",
        "havia", "havia", "há", "ha", "são", "fala", "falou", "disse", "diz",
        "ver", "vê", "ve", "saber", "quero", "quer", "precisa", "mesmo",
        # Spanish
        "el", "los", "las", "un", "una", "unos", "unas", "del", "al", "y", "e",
        "pero", "porque", "cuando", "donde", "quién", "quien", "cual", "qué", "que",
        "es", "son", "está", "estan", "están", "hay", "tiene", "tienen", "fue",
        "ser", "estar", "hacer", "tiene", "muy", "más", "mas", "menos", "ya",
        "también", "tambien", "sí", "si", "no", "como", "sobre", "entre", "hasta",
        "desde", "durante", "antes", "después", "despues", "hoy", "ayer", "mañana",
        "manana", "ahora", "aquí", "aqui", "allí", "alli", "todo", "nada", "algo",
        "alguien", "nadie", "otro", "otra", "otros", "otras", "este", "esta",
        "estos", "estas", "ese", "esa", "esos", "esas", "aquel", "aquella",
        "nosotros", "vosotros", "ustedes", "ellos", "ellas", "mi", "tu", "su",
        "nuestro", "nuestra", "sus",
    }
)

# Surface forms (any language) → English display concept. Longer phrases win.
CONCEPT_SURFACES: dict[str, str] = {
    # Climate / environment
    "climate change": "Climate Change",
    "mudanças climáticas": "Climate Change",
    "mudancas climaticas": "Climate Change",
    "mudança climática": "Climate Change",
    "mudanca climatica": "Climate Change",
    "cambio climático": "Climate Change",
    "cambio climatico": "Climate Change",
    "global warming": "Climate Change",
    "aquecimento global": "Climate Change",
    "net zero": "Net Zero",
    "renewable energy": "Renewable Energy",
    "energia renovável": "Renewable Energy",
    "energia renovavel": "Renewable Energy",
    "fossil fuels": "Fossil Fuels",
    "combustíveis fósseis": "Fossil Fuels",
    "combustiveis fosseis": "Fossil Fuels",
    # AI / tech
    "artificial intelligence": "Artificial Intelligence",
    "inteligência artificial": "Artificial Intelligence",
    "inteligencia artificial": "Artificial Intelligence",
    "machine learning": "Machine Learning",
    "aprendizado de máquina": "Machine Learning",
    "aprendizado de maquina": "Machine Learning",
    "social media": "Social Media",
    "redes sociais": "Social Media",
    "big tech": "Big Tech",
    # Places / geopolitics
    "united states": "United States",
    "estados unidos": "United States",
    "estados unidos da américa": "United States",
    "estados unidos da america": "United States",
    "white house": "White House",
    "casa branca": "White House",
    "supreme court": "Supreme Court",
    "supremo tribunal federal": "Supreme Court",
    "corte suprema": "Supreme Court",
    "united kingdom": "United Kingdom",
    "reino unido": "United Kingdom",
    "european union": "European Union",
    "união europeia": "European Union",
    "uniao europeia": "European Union",
    "unión europea": "European Union",
    "middle east": "Middle East",
    "oriente médio": "Middle East",
    "oriente medio": "Middle East",
    "south china sea": "South China Sea",
    "mar do sul da china": "South China Sea",
    "west bank": "West Bank",
    "cisjordânia": "West Bank",
    "cisjordania": "West Bank",
    "hong kong": "Hong Kong",
    "north korea": "North Korea",
    "coreia do norte": "North Korea",
    "south korea": "South Korea",
    "coreia do sul": "South Korea",
    "saudi arabia": "Saudi Arabia",
    "arábia saudita": "Saudi Arabia",
    "arabia saudita": "Saudi Arabia",
    "new zealand": "New Zealand",
    "nova zelândia": "New Zealand",
    "nova zelandia": "New Zealand",
    "latin america": "Latin America",
    "américa latina": "Latin America",
    "america latina": "Latin America",
    "southeast asia": "Southeast Asia",
    "sudeste asiático": "Southeast Asia",
    "sudeste asiatico": "Southeast Asia",
    "indo-pacific": "Indo-Pacific",
    "indo pacific": "Indo-Pacific",
    "índico-pacífico": "Indo-Pacific",
    # Conflicts / politics
    "ukraine war": "Ukraine War",
    "guerra na ucrânia": "Ukraine War",
    "guerra na ucrania": "Ukraine War",
    "guerra de ucrania": "Ukraine War",
    "human rights": "Human Rights",
    "direitos humanos": "Human Rights",
    "derechos humanos": "Human Rights",
    "foreign policy": "Foreign Policy",
    "política externa": "Foreign Policy",
    "politica externa": "Foreign Policy",
    "national security": "National Security",
    "segurança nacional": "National Security",
    "seguranca nacional": "National Security",
    "interest rates": "Interest Rates",
    "taxa de juros": "Interest Rates",
    "taxas de juros": "Interest Rates",
    "central bank": "Central Bank",
    "banco central": "Central Bank",
    "cost of living": "Cost of Living",
    "custo de vida": "Cost of Living",
    "health care": "Health Care",
    "healthcare": "Health Care",
    "saúde pública": "Health Care",
    "saude publica": "Health Care",
    "public health": "Public Health",
    "climate crisis": "Climate Crisis",
    "crise climática": "Climate Crisis",
    "crise climatica": "Climate Crisis",
    "prime minister": "Prime Minister",
    "primeiro ministro": "Prime Minister",
    "primeira ministra": "Prime Minister",
    "attorney general": "Attorney General",
    "federal reserve": "Federal Reserve",
    "house of representatives": "House of Representatives",
    "câmara dos deputados": "House of Representatives",
    "camara dos deputados": "House of Representatives",
    "senado federal": "Federal Senate",
    "congresso nacional": "National Congress",
    "criminal investigation": "Criminal Investigation",
    "investigação criminal": "Criminal Investigation",
    "fake news": "Fake News",
    "deepfake": "Deepfake",
    "supply chain": "Supply Chain",
    "cadeia de suprimentos": "Supply Chain",
    "nuclear weapons": "Nuclear Weapons",
    "armas nucleares": "Nuclear Weapons",
    "civil war": "Civil War",
    "guerra civil": "Civil War",
    "world war": "World War",
    "segunda guerra": "World War",
    "cold war": "Cold War",
    "guerra fria": "Cold War",
    "trade war": "Trade War",
    "guerra comercial": "Trade War",
    "stock market": "Stock Market",
    "mercado de ações": "Stock Market",
    "mercado de acoes": "Stock Market",
    "real estate": "Real Estate",
    "mercado imobiliário": "Real Estate",
    "mercado imobiliario": "Real Estate",
    "mental health": "Mental Health",
    "saúde mental": "Mental Health",
    "saude mental": "Mental Health",
    "minimum wage": "Minimum Wage",
    "salário mínimo": "Minimum Wage",
    "salario minimo": "Minimum Wage",
    "income tax": "Income Tax",
    "imposto de renda": "Income Tax",
    "social security": "Social Security",
    "previdência social": "Social Security",
    "previdencia social": "Social Security",
    "due process": "Due Process",
    "freedom of speech": "Freedom of Speech",
    "liberdade de expressão": "Freedom of Speech",
    "liberdade de expressao": "Freedom of Speech",
    "rule of law": "Rule of Law",
    "estado de direito": "Rule of Law",
    "organized crime": "Organized Crime",
    "crime organizado": "Organized Crime",
    "money laundering": "Money Laundering",
    "lavagem de dinheiro": "Money Laundering",
    "campaign finance": "Campaign Finance",
    "free trade": "Free Trade",
    "livre comércio": "Free Trade",
    "livre comercio": "Free Trade",
    "human trafficking": "Human Trafficking",
    "tráfico de pessoas": "Human Trafficking",
    "trafico de pessoas": "Human Trafficking",
    "death penalty": "Death Penalty",
    "pena de morte": "Death Penalty",
    "gun control": "Gun Control",
    "controle de armas": "Gun Control",
    "border security": "Border Security",
    "segurança nas fronteiras": "Border Security",
    "asylum seekers": "Asylum Seekers",
    "pedidos de asilo": "Asylum Seekers",
    "climate policy": "Climate Policy",
    "política climática": "Climate Policy",
    "politica climatica": "Climate Policy",
    "energy policy": "Energy Policy",
    "política energética": "Energy Policy",
    "politica energetica": "Energy Policy",
    "foreign affairs": "Foreign Affairs",
    "relações exteriores": "Foreign Affairs",
    "relacoes exteriores": "Foreign Affairs",
    "department of justice": "Department of Justice",
    "department of state": "Department of State",
    "department of defense": "Department of Defense",
    "national guard": "National Guard",
    "space force": "Space Force",
    "red sea": "Red Sea",
    "mar vermelho": "Red Sea",
    "black sea": "Black Sea",
    "mar negro": "Black Sea",
    "gaza strip": "Gaza Strip",
    "faixa de gaza": "Gaza Strip",
    "west africa": "West Africa",
    "áfrica ocidental": "West Africa",
    "africa ocidental": "West Africa",
    "central bank": "Central Bank",
    "interest rate": "Interest Rates",
    "far right": "Far Right",
    "extrema direita": "Far Right",
    "far-right": "Far Right",
    "governo lula": "Lula Government",
    "lula government": "Lula Government",
    "governo bolsonaro": "Bolsonaro Government",
    "bolsonaro government": "Bolsonaro Government",
    "flávio bolsonaro": "Flavio Bolsonaro",
    "flavio bolsonaro": "Flavio Bolsonaro",
    "alexandre de moraes": "Alexandre de Moraes",
    "reserve bank": "Reserve Bank",
    "tax cuts": "Tax Cuts",
    "tax reform": "Tax Reform",
    "presidential election": "Presidential Election",
    "eleição presidencial": "Presidential Election",
    "eleicao presidencial": "Presidential Election",
    "party room": "Party Room",
    "liberal party": "Liberal Party",
    "labor party": "Labor Party",
    "labour party": "Labor Party",
    "partido dos trabalhadores": "Workers Party",
    "free speech": "Free Speech",
    "war crimes": "War Crimes",
    "crimes de guerra": "War Crimes",
    "federal budget": "Federal Budget",
    "orçamento federal": "Federal Budget",
    "orcamento federal": "Federal Budget",
    "government shutdown": "Government Shutdown",
    "aged care": "Aged Care",
    "abortion rights": "Abortion Rights",
    "critical minerals": "Critical Minerals",
    "royal commission": "Royal Commission",
    "inside politics": "Inside Politics",
    "donald trump": "Donald Trump",
    "joe biden": "Joe Biden",
    "kamala harris": "Kamala Harris",
    "anthony albanese": "Anthony Albanese",
    "peter dutton": "Peter Dutton",
    "scott morrison": "Scott Morrison",
    "penny wong": "Penny Wong",
    "jim chalmers": "Jim Chalmers",
    "kevin rudd": "Kevin Rudd",
    "pauline hanson": "Pauline Hanson",
    "barnaby joyce": "Barnaby Joyce",
    "jeffrey epstein": "Jeffrey Epstein",
    "elon musk": "Elon Musk",
}

# Post-translation display fixes (Argos quirks, casing, merges)
DISPLAY_ALIASES: dict[str, str] = {
    "squid government": "Lula Government",  # PT "lula" = squid
    "flavius bolognaro": "Flavio Bolsonaro",
    "extrema direita": "Far Right",
    "interest rate": "Interest Rates",
    "brasil": "Brazil",
    "brazil": "Brazil",
    "ukraine": "Ukraine",
    "russia": "Russia",
    "china": "China",
    "israel": "Israel",
    "iran": "Iran",
    "australia": "Australia",
    "trump": "Trump",
    "biden": "Biden",
    "bolsonaro": "Bolsonaro",
    "lula": "Lula",
    "putin": "Putin",
    "gaza": "Gaza",
    "covid": "COVID",
    "coronavirus": "COVID",
}

UNIGRAM_BLOCK: frozenset[str] = frozenset(
    {
        "bate", "papo", "xadrez", "verbal", "extratos", "contra", "semana",
        "invest", "nova", "novo", "saturday", "sunday", "story", "report",
        "inside", "cast", "curtin", "guardian", "essential", "folha",
        "assunto", "foro", "teresina", "petit", "journal", "boletim",
        "hora", "durma", "essa", "grattan", "politics", "political",
        "government", "president", "policy", "power", "future", "deal",
        "plan", "attack", "global", "australia's", "trump's", "american",
        "australian", "anos", "presidente", "conversation", "live",
        "minister", "nation", "fight", "economic", "health",
        "director's", "chair",
    }
)


def norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.casefold().replace("'", "'").replace("'", "'")
    s = WS_RE.sub(" ", s).strip()
    return s


def strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


def tokenize(text: str) -> list[str]:
    return [m.group(0).casefold() for m in TOKEN_RE.finditer(text or "")]


def looks_non_english(term: str) -> bool:
    """Heuristic: diacritics or Portuguese/Spanish function morphology."""
    if any(ord(c) > 127 for c in term):
        return True
    # Common PT/ES content tokens without accents that still need translation
    markers = (
        "ção", "são", "ões", "nh", "lh", "ção", "mente", "ção",
    )
    # already casefolded
    if any(m in term for m in ("ção", "ões", "ã", "õ", "ñ", "ü")):
        return True
    words = term.split()
    pt_hints = {
        "brasil", "governo", "política", "politica", "eleições", "eleicoes",
        "presidente", "congresso", "senado", "partido", "eleicao", "eleição",
        "economia", "mercado", "guerra", "ucrânia", "ucrania", "israel",
        "justiça", "justica", "segurança", "seguranca", "saúde", "saude",
        "educação", "educacao", "imigração", "imigracao", "corrupção",
        "corrupcao", "democracia", "ditadura", "bolsonaro", "lula", "stf",
        "tse", "planalto", "ministro", "ministério", "ministerio", "camara",
        "câmara", "deputado", "senador", "prefeito", "governador", "aliados",
        "oposição", "oposicao", "campanha", "votação", "votacao", "urnas",
        "fraude", "golpe", "anistia", "prisão", "prisao", "cadeia", "pf",
        "receita", "imposto", "inflação", "inflacao", "juros", "dólar", "dolar",
        "petróleo", "petroleo", "amazônia", "amazonia", "desmatamento",
        "energia", "elétrica", "eletrica", "nuclear", "clima", "ambiente",
        "crise", "acordo", "tratado", "aliança", "alianca", "otan", "onu",
        "china", "rússia", "russia", "ucraniano", "palestina", "hamas",
        "irã", "ira", "venezuela", "argentina", "méxico", "mexico", "cuba",
        "fronteira", "refugiados", "asilo", "terrorismo", "ataque", "míssil",
        "missil", "exército", "exercito", "marinha", "aérea", "aerea",
    }
    translate_unigrams = {
            "governo", "política", "politica", "eleições", "eleicoes", "eleicao",
            "eleição", "congresso", "senado", "economia", "mercado", "guerra",
            "justiça", "justica", "segurança", "seguranca", "saúde", "saude",
            "educação", "educacao", "corrupção", "corrupcao", "democracia",
            "ditadura", "campanha", "votação", "votacao", "golpe", "anistia",
            "prisão", "prisao", "inflação", "inflacao", "desmatamento", "crise",
            "acordo", "fronteira", "refugiados", "terrorismo", "ataque",
            "exército", "exercito", "ministro", "ministério", "ministerio",
            "deputado", "senador", "prefeito", "governador", "oposição",
            "oposicao", "imposto", "juros", "petróleo", "petroleo", "energia",
            "vacina", "mundo", "pandemia", "caso", "pede", "plano", "anuncia",
            "ataques", "futuro", "eleitoral", "fogo", "supremo", "queda",
            "maior", "dias", "militares", "protestos", "risco", "brasileiros",
            "volta", "quarentena",
    }
    if len(words) == 1 and words[0] in translate_unigrams:
        return True
    if any(w in pt_hints for w in words):
        # Single known proper-ish tokens that are already international may stay;
        # still translate multi-word PT phrases and clearly PT lemmas.
        if len(words) > 1:
            return True
        if words[0] in translate_unigrams:
            return True
    return False


def load_scrub_patterns():
    try:
        # Reuse theme scrubbers when available
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from rebuild_theme_hierarchy import scrub_theme_text  # type: ignore

        return scrub_theme_text
    except Exception:  # noqa: BLE001
        return lambda t: t


def load_translation_cache() -> dict[str, str]:
    if not CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        cache = {str(k): str(v) for k, v in (data or {}).items()}
    except Exception:  # noqa: BLE001
        return {}
    # Drop failed identity translations left by a broken Argos run.
    return {
        key: value
        for key, value in cache.items()
        if not (looks_non_english(key) and norm_key(value) == norm_key(key))
    }


def _allow_stanza_checkpoints() -> None:
    """Stanza checkpoints used by Argos fail under PyTorch 2.6 weights_only=True."""
    try:
        import torch
    except ImportError:
        return
    if getattr(torch.load, "_listening_log_weights_only_patched", False):
        return
    original = torch.load

    def _load(*args, **kwargs):
        kwargs["weights_only"] = False
        return original(*args, **kwargs)

    _load._listening_log_weights_only_patched = True  # type: ignore[attr-defined]
    torch.load = _load  # type: ignore[assignment]


def ensure_translator_runtime() -> None:
    """Install Argos models if needed and prove PT→EN translation works."""
    _allow_stanza_checkpoints()
    try:
        import argostranslate.package as argos_package
        import argostranslate.translate as argos_translate
    except ImportError:
        print("installing argostranslate…", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "argostranslate"])
        import argostranslate.package as argos_package
        import argostranslate.translate as argos_translate

    installed = {
        (pkg.from_code, pkg.to_code) for pkg in argos_package.get_installed_packages()
    }
    needed = {("pt", "en"), ("es", "en")}
    if not needed.issubset(installed):
        print("installing Argos pt→en / es→en packages…", flush=True)
        argos_package.update_package_index()
        for pkg in argos_package.get_available_packages():
            if (pkg.from_code, pkg.to_code) in needed:
                argos_package.install_from_path(pkg.download())
    _allow_stanza_checkpoints()
    probe = argos_translate.translate("eleições", "pt", "en")
    if not probe or norm_key(probe) == "eleições":
        raise SystemExit(f"Argos PT→EN probe failed: {probe!r}")
    print(f"translator ready: eleições → {probe}", flush=True)


def save_translation_cache(cache: dict[str, str]) -> None:
    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def make_translator(cache: dict[str, str]):
    ensure_translator_runtime()
    import argostranslate.translate  # noqa: WPS433

    def translate_term(term: str) -> str:
        key = norm_key(term)
        if key in cache:
            return cache[key]
        if not looks_non_english(term):
            # Title-case multiword English; keep short tokens lowercase for cloud
            if " " in term:
                out = " ".join(w.capitalize() if w not in {"of", "the", "and"} else w for w in term.split())
            else:
                out = term
            cache[key] = out
            return out
        # Prefer Portuguese model; fall back to Spanish. A broken Argos/Stanza
        # install must not leak untranslated Portuguese/Spanish into the cloud.
        out = None
        errors: list[str] = []
        translated = False
        for src in ("pt", "es"):
            try:
                candidate = argostranslate.translate.translate(term, src, "en")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{src}: {exc}")
                continue
            translated = True
            if candidate and norm_key(candidate) and norm_key(candidate) != key:
                out = candidate
                break
            if candidate and not out:
                # Proper names and already-English spellings can come back unchanged.
                out = candidate
        if not translated or not out:
            raise SystemExit(
                "argostranslate failed for "
                f"{term!r}; refusing to ship untranslated terms. "
                + ("; ".join(errors) if errors else "no translation returned")
            )
        out = WS_RE.sub(" ", out).strip()
        # Normalize casing
        if " " in out:
            out = " ".join(
                w.capitalize() if w.casefold() not in {"of", "the", "and", "for", "to"} else w.casefold()
                for w in out.split()
            )
            out = out[0].upper() + out[1:] if out else out
        else:
            out = out.casefold()
        cache[key] = out
        return out

    return translate_term


PHRASE_BLOCKLIST: frozenset[str] = frozenset(
    {
        "boletim folha",
        "folha de",
        "natuza nery",
        "chave pix",
        "patrocínios palestras",
        "patrocinios palestras",
        "aulas gratuitas",
        "gratuitas acesse",
        "parcerias contato",
        "conhecer nossos",
        "apple podcasts",
        "google podcasts",
        "pocket casts",
        "outros apps",
        "available on",
        "listen on",
        "inscreva-se",
        "deixe seu",
        "rede social",
        "redes sociais",  # kept as concept via lexicon; block auto if noisy
        "comentários",
        "comente",
        "curtir",
        "compartilhe",
        "telegram",
        "whatsapp",
        "instagram",
        "youtube",
        "facebook",
        "twitter",
        "linkedIn",
        "soundbite of",
        "theme music",
        "all rights",
        "rights reserved",
        "produced by",
        "presented by",
        "supported by",
        "brought to",
        "stay with",
        "coming up",
        "up first",
        "the daily",
        "morning edition",
        "abc news",
        "xadrez verbal",
        "petit journal",
        "foro de",
        "o assunto",
        "politics now",
        "michelle grattan",
        "bate papo",
        "petit invest",
        "lowy institute",
        "cessar fogo",
        "curtin's cast",
        "curtins cast",
        "essential report",
        "guardian essential",
        "sunday story",
        "bigger picture",
        "primeira vez",
        "director's chair",
        "directors chair",
    }
)


class PhraseTrie:
    """Longest-match multiword phrase trie over token sequences."""

    __slots__ = ("root",)

    def __init__(self) -> None:
        self.root: dict = {}

    def add(self, parts: list[str], surface: str) -> None:
        node = self.root
        for p in parts:
            node = node.setdefault(p, {})
        node["$"] = surface

    def extract(self, tokens: list[str]) -> tuple[set[str], list[bool]]:
        n = len(tokens)
        used = [False] * n
        found: set[str] = set()
        i = 0
        while i < n:
            node = self.root
            last_surface = None
            last_j = i
            j = i
            while j < n and tokens[j] in node:
                node = node[tokens[j]]
                j += 1
                if "$" in node:
                    last_surface = node["$"]
                    last_j = j
            if last_surface is not None:
                found.add(last_surface)
                for k in range(i, last_j):
                    used[k] = True
                i = last_j
            else:
                i += 1
        return found, used


def build_phrase_trie(extra_phrases: list[str]) -> tuple[PhraseTrie, dict[str, str]]:
    """Trie + surface→display map."""
    pairs: dict[str, str] = {}
    for surface, english in CONCEPT_SURFACES.items():
        pairs[norm_key(surface)] = english
        pairs[norm_key(strip_accents(surface))] = english
    for phrase in extra_phrases:
        nk = norm_key(phrase)
        if len(nk) < 5 or " " not in nk:
            continue
        if nk in PHRASE_BLOCKLIST or any(b in nk for b in PHRASE_BLOCKLIST):
            continue
        if nk not in pairs:
            pairs[nk] = phrase
    trie = PhraseTrie()
    for surface, display in pairs.items():
        parts = surface.split()
        if len(parts) < 2:
            continue
        trie.add(parts, surface)
        # Also index accent-stripped token path for PT matching variance
        stripped = norm_key(strip_accents(surface)).split()
        if stripped != parts:
            trie.add(stripped, surface)
    return trie, pairs


def extract_terms_from_tokens(
    tokens: list[str],
    trie: PhraseTrie,
    *,
    include_unigrams: bool,
) -> set[str]:
    """Longest-match concepts via trie; optional leftover content unigrams.

    Unigrams from full transcripts are mostly speech filler, so callers should
    enable them for titles only. Transcripts still contribute multi-word concepts.
    """
    found, used = trie.extract(tokens)
    if not include_unigrams:
        return found
    for i, tok in enumerate(tokens):
        if used[i]:
            continue
        if len(tok) < 4 or tok in STOP or tok in UNIGRAM_BLOCK or tok.isdigit():
            continue
        found.add(tok)
    return found


def mine_collocations(
    docs_tokens: list[list[str]],
    *,
    min_df: int,
    max_phrases: int,
) -> list[str]:
    """PMI bigrams/trigrams that look like single concepts (titles-heavy)."""
    uni = Counter()
    bi = Counter()
    bi_df = Counter()
    for toks in docs_tokens:
        if not toks:
            continue
        seen_bi: set[str] = set()
        for t in toks:
            if t not in STOP and len(t) >= 3:
                uni[t] += 1
        for i in range(len(toks) - 1):
            a, b = toks[i], toks[i + 1]
            if a in STOP or b in STOP or len(a) < 3 or len(b) < 3:
                continue
            key = f"{a} {b}"
            if key in PHRASE_BLOCKLIST:
                continue
            bi[key] += 1
            seen_bi.add(key)
        for k in seen_bi:
            bi_df[k] += 1

    total_uni = sum(uni.values()) or 1
    scored: list[tuple[float, str]] = []
    for key, cnt in bi.items():
        df = bi_df[key]
        if df < min_df or cnt < min_df:
            continue
        a, b = key.split()
        # Avoid promo / CTA-ish tails
        if b in {"com", "contato", "acesse", "clique", "link", "http", "www"}:
            continue
        if a in {"ouça", "ouve", "assine", "inscreva", "siga", "conheça", "conheca"}:
            continue
        pmi = math.log2((cnt * total_uni) / (uni[a] * uni[b] + 1e-9))
        if pmi < 4.0:
            continue
        scored.append((pmi * math.log2(df + 1), key))

    scored.sort(reverse=True)
    out: list[str] = []
    seen: set[str] = set()
    for _, phrase in scored:
        if phrase in seen or phrase in PHRASE_BLOCKLIST:
            continue
        seen.add(phrase)
        out.append(phrase)
        if len(out) >= max_phrases:
            break
    return out


def load_transcript_map(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    trust = {"youtube": 3, "transcript": 3, "stt": 2, "show-notes": 1}
    best: dict[tuple[str, str], tuple[int, int, str]] = {}
    for podcast, episode, src, chars, text in conn.execute(
        "SELECT podcast, episode, src, chars, text FROM transcripts"
    ):
        key = (norm_key(podcast), norm_key(episode))
        score = (trust.get(src or "", 0), int(chars or 0))
        prev = best.get(key)
        if prev is None or score > (prev[0], prev[1]):
            best[key] = (score[0], score[1], text or "")
    return {k: v[2] for k, v in best.items()}


# Fold near-duplicate cloud labels into one canonical term.
# Person surnames collapse into a single full name. Bolsonaro stays separate
# from Flavio Bolsonaro because those are different people in this corpus.
PERSON_CANON: dict[str, str] = {
    "trump": "donald trump",
    "biden": "joe biden",
    "biden's": "joe biden",
    "albanese": "anthony albanese",
    "dutton": "peter dutton",
    "harris": "kamala harris",
    "chalmers": "jim chalmers",
    "morrison": "scott morrison",
    "wong": "penny wong",
    "rudd": "kevin rudd",
    "hanson": "pauline hanson",
    "joyce": "barnaby joyce",
    "musk": "elon musk",
    "epstein": "jeffrey epstein",
    "moraes": "alexandre de moraes",
}
TERM_ALIASES: dict[str, str] = {
    "america": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s": "united states",
    "uk": "united kingdom",
    "britain": "united kingdom",
    "covid-19": "covid",
    "coronavirus": "covid",
    "ai": "artificial intelligence",
    "climate": "climate change",
    "gaza": "gaza strip",
    "supreme": "supreme court",
    "chinese": "china",
    "australian": "australia",
    "australians": "australia",
    "brazilian": "brazil",
    "malaysian": "malaysia",
    "russian": "russia",
    "ukrainian": "ukraine",
    "israeli": "israel",
    "iranian": "iran",
    "american": "united states",
    "china's": "china",
    "australia's": "australia",
    "trump's": "donald trump",
}
PLURAL_CANON: dict[str, str] = {
    "elections": "election",
    "prices": "price",
    "protests": "protest",
    "attacks": "attack",
    "voters": "voter",
    "tariffs": "tariff",
}


def _strip_possessive(key: str) -> str:
    for suffix in ("'s", "’s"):
        if key.endswith(suffix) and len(key) > len(suffix) + 1:
            return key[: -len(suffix)]
    return key


def canonical_term_key(label: str, available: set[str] | None = None) -> str:
    key = _strip_possessive(norm_key(label))
    key = TERM_ALIASES.get(key, key)
    key = PERSON_CANON.get(key, key)
    plural = PLURAL_CANON.get(key)
    if plural and (available is None or plural in available or key in available):
        key = plural
    return key


def collapse_duplicate_terms(
    merged: dict[str, set[int]],
    display_for: dict[str, str],
) -> tuple[dict[str, set[int]], dict[str, str]]:
    """Union episode hits for labels that name the same person, place, or topic."""
    available = set(merged)
    collapsed: dict[str, set[int]] = defaultdict(set)
    displays: dict[str, str] = {}
    for key, eps_set in merged.items():
        label = display_for.get(key, key)
        canon = canonical_term_key(label, available | set(PERSON_CANON.values()) | set(TERM_ALIASES.values()))
        # Only fold onto a canonical label that already exists or is a known canon.
        if canon not in available and canon not in PERSON_CANON.values() and canon not in TERM_ALIASES.values() and canon not in PLURAL_CANON.values():
            canon = key
        collapsed[canon] |= set(eps_set)
        prev = displays.get(canon)
        canon_display = display_for.get(canon, label)
        if canon in PERSON_CANON.values() or canon in TERM_ALIASES.values():
            canon_display = " ".join(
                part.upper() if part in {"covid", "ai", "uk", "usa"} else part.capitalize()
                for part in canon.split()
            )
            if canon == "covid":
                canon_display = "COVID"
            elif canon == "united states":
                canon_display = "United States"
            elif canon == "united kingdom":
                canon_display = "United Kingdom"
            elif canon == "artificial intelligence":
                canon_display = "Artificial Intelligence"
            elif canon == "climate change":
                canon_display = "Climate Change"
            elif canon == "gaza strip":
                canon_display = "Gaza Strip"
            elif canon == "supreme court":
                canon_display = "Supreme Court"
            elif canon == "donald trump":
                canon_display = "Donald Trump"
            elif canon == "joe biden":
                canon_display = "Joe Biden"
        if prev is None or (" " in canon_display and " " not in prev):
            displays[canon] = canon_display
        elif prev is None:
            displays[canon] = label
    return collapsed, displays


def collapse_word_cloud_doc(doc: dict) -> dict:
    merged: dict[str, set[int]] = {}
    display_for: dict[str, str] = {}
    for term in doc.get("terms") or []:
        key = norm_key(term.get("w") or "")
        if not key:
            continue
        merged.setdefault(key, set()).update(int(i) for i in (term.get("i") or []) if isinstance(i, int))
        display_for[key] = term.get("w") or key
    collapsed, displays = collapse_duplicate_terms(merged, display_for)
    terms = []
    for key, eps_set in collapsed.items():
        idxs = sorted(eps_set)
        terms.append({"w": displays.get(key, key), "eps": len(idxs), "i": idxs})
    terms.sort(key=lambda t: (-(1 if " " in t["w"] else 0), -t["eps"], t["w"].casefold()))
    meta = dict(doc.get("meta") or {})
    meta["termCount"] = len(terms)
    meta["dedupedAt"] = datetime.now(timezone.utc).isoformat()
    return {"meta": meta, "terms": terms}


def attach_uncovered_title_terms(doc: dict, episodes: list[dict]) -> dict:
    """Index titles for episodes missing from a remapped cloud.

    Full rebuilds need Argos. Until that runs, attach new episode indexes to
    existing vocabulary when the title already contains that phrase, so a
    Last 7 days filter is not an empty cloud.
    """
    terms = list(doc.get("terms") or [])
    covered: set[int] = set()
    for term in terms:
        covered.update(int(i) for i in (term.get("i") or []) if isinstance(i, int))
    vocab = [(norm_key(term.get("w") or ""), term) for term in terms]
    added = 0
    for i, ep in enumerate(episodes):
        if i in covered:
            continue
        title = ep.get("e") or ""
        title_key = norm_key(title)
        title_toks = set(tokenize(title))
        hit_any = False
        for key, term in vocab:
            if not key:
                continue
            words = key.split()
            if len(words) == 1:
                hit = words[0] in title_toks and words[0] not in STOP and len(words[0]) >= 3
            else:
                hit = key in title_key or all(w in title_toks for w in words)
            if not hit:
                continue
            idxs = set(int(x) for x in (term.get("i") or []) if isinstance(x, int))
            if i not in idxs:
                idxs.add(i)
                term["i"] = sorted(idxs)
                term["eps"] = len(idxs)
                added += 1
                hit_any = True
        if hit_any:
            covered.add(i)
    meta = dict(doc.get("meta") or {})
    meta["titlePatchAdded"] = added
    meta["titlePatchAt"] = datetime.now(timezone.utc).isoformat()
    return {"meta": meta, "terms": terms}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--min-df", type=int, default=12, help="Min episodes for a term")
    ap.add_argument("--top", type=int, default=280, help="Max terms to ship")
    ap.add_argument("--max-chars", type=int, default=60000, help="Cap transcript chars/ep")
    ap.add_argument("--skip-translate", action="store_true")
    ap.add_argument(
        "--collapse-existing",
        action="store_true",
        help="Deduplicate an existing word-cloud.json without rebuilding terms",
    )
    args = ap.parse_args()
    if args.collapse_existing:
        doc = json.loads(OUT_PATH.read_text(encoding="utf-8"))
        collapsed = collapse_word_cloud_doc(doc)
        OUT_PATH.write_text(
            json.dumps(collapsed, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        print(
            f"collapsed {OUT_PATH} ({len(doc.get('terms') or [])} → {len(collapsed['terms'])} terms)",
            flush=True,
        )
        return

    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    notes = {}
    notes_path = TABLES / "notes.json"
    if notes_path.exists():
        notes = json.loads(notes_path.read_text(encoding="utf-8"))

    scrub = load_scrub_patterns()
    tx_map: dict[tuple[str, str], str] = {}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from transcript_store import active_db_path, content_digest, ensure_sqlite_materialized

    db_path = active_db_path()
    transcript_digest = ""
    if ensure_sqlite_materialized(db_path):
        transcript_digest = content_digest(db_path)
        conn = sqlite3.connect(db_path)
        try:
            tx_map = load_transcript_map(conn)
        finally:
            conn.close()
        print(f"transcript identities: {len(tx_map)}", flush=True)
    else:
        print("warning: full.sqlite missing — titles + notes snippets only", flush=True)

    # ---- Pass A: collocations from titles only (cleaner than show-note promo) ----
    print("mining collocations from titles…", flush=True)
    mine_docs: list[list[str]] = []
    for ep in episodes:
        mine_docs.append(tokenize(scrub(ep.get("e") or "")))
    auto_phrases = mine_collocations(
        mine_docs, min_df=max(10, args.min_df // 2), max_phrases=180
    )
    print(f"auto phrases: {len(auto_phrases)} (e.g. {auto_phrases[:8]})", flush=True)

    trie, surface_display = build_phrase_trie(auto_phrases)

    # ---- Pass B: extract term presence per episode ----
    # Titles → phrases + topical unigrams. Transcripts → multi-word concepts only
    # (full-transcript unigrams drown the cloud in speech filler).
    print("extracting terms per episode…", flush=True)
    term_episodes: dict[str, set[int]] = defaultdict(set)
    with_text = 0
    for i, ep in enumerate(episodes):
        title = scrub(ep.get("e") or "")
        body = ""
        key = (norm_key(ep.get("p")), norm_key(ep.get("e")))
        if key in tx_map:
            body = tx_map[key]
        elif str(i) in notes:
            body = (notes[str(i)] or {}).get("text") or ""
        if body:
            with_text += 1
            body = scrub(body)[: args.max_chars]

        title_toks = tokenize(title.casefold())
        surfaces = extract_terms_from_tokens(title_toks, trie, include_unigrams=True)
        if body:
            body_toks = tokenize(body.casefold())
            surfaces |= extract_terms_from_tokens(
                body_toks, trie, include_unigrams=False
            )
        for s in surfaces:
            term_episodes[s].add(i)
        if (i + 1) % 4000 == 0:
            print(f"  …{i + 1}/{len(episodes)}", flush=True)

    # Drop rare terms and ultra-generic terms early (appear in most of the corpus)
    max_df = max(args.min_df + 1, int(len(episodes) * 0.28))
    term_episodes = {
        t: eps
        for t, eps in term_episodes.items()
        if args.min_df <= len(eps) <= max_df and t not in STOP and norm_key(t) not in STOP
    }
    print(
        f"terms with {args.min_df}<=df<={max_df}: {len(term_episodes)}",
        flush=True,
    )

    # ---- Translate + merge ----
    cache = load_translation_cache()
    translate_term = (lambda t: t) if args.skip_translate else make_translator(cache)

    print("translating / merging to English…", flush=True)
    merged: dict[str, set[int]] = defaultdict(set)
    display_for: dict[str, str] = {}

    known_english = {norm_key(v): v for v in CONCEPT_SURFACES.values()}
    concept_by_surface: dict[str, str] = {}
    for k, v in CONCEPT_SURFACES.items():
        concept_by_surface[norm_key(k)] = v
        concept_by_surface[norm_key(strip_accents(k))] = v

    for surface, eps_set in term_episodes.items():
        disp = concept_by_surface.get(surface)
        if disp:
            mk = norm_key(disp)
            merged[mk] |= eps_set
            display_for[mk] = disp
            continue

        provisional = surface_display.get(surface, surface)
        english = provisional if args.skip_translate else translate_term(provisional)
        eng_key = norm_key(english)
        if eng_key in DISPLAY_ALIASES:
            english = DISPLAY_ALIASES[eng_key]
            eng_key = norm_key(english)
        if not eng_key or eng_key in STOP or eng_key in UNIGRAM_BLOCK:
            continue
        if " " not in eng_key and eng_key in UNIGRAM_BLOCK:
            continue
        if all(w in STOP or len(w) < 3 for w in eng_key.split()):
            continue
        if eng_key in known_english:
            english = known_english[eng_key]
            eng_key = norm_key(english)
        # Drop leftover non-English displays that failed translation
        if looks_non_english(english) and " " in english:
            continue
        merged[eng_key] |= eps_set
        prev = display_for.get(eng_key)
        if prev is None or (" " in english and " " not in prev) or (
            english[:1].isupper() and prev[:1].islower()
        ):
            display_for[eng_key] = english

    merged, display_for = collapse_duplicate_terms(merged, display_for)

    if not args.skip_translate:
        save_translation_cache(cache)
        print(f"translation cache: {len(cache)} entries", flush=True)

    def rank_key(kv: tuple[str, set[int]]) -> tuple:
        key, eps_set = kv
        disp = display_for.get(key, key)
        multi = 1 if " " in disp else 0
        # Prefer multi-word concepts, then episode coverage
        return (-multi, -len(eps_set), key)

    # Take a wider pool then interleave phrases + strong unigrams for the cloud
    eligible = [(k, v) for k, v in merged.items() if len(v) >= args.min_df]
    phrases = sorted(
        [(k, v) for k, v in eligible if " " in display_for.get(k, k)],
        key=lambda kv: (-len(kv[1]), kv[0]),
    )
    unigrams = sorted(
        [(k, v) for k, v in eligible if " " not in display_for.get(k, k)],
        key=lambda kv: (-len(kv[1]), kv[0]),
    )
    # Aim ~35% phrases when available
    phrase_budget = min(len(phrases), max(40, args.top // 3))
    uni_budget = args.top - phrase_budget
    ranked = phrases[:phrase_budget] + unigrams[:uni_budget]
    ranked = sorted(ranked, key=rank_key)

    terms_out = []
    for key, eps_set in ranked:
        idxs = sorted(eps_set)
        terms_out.append(
            {
                "w": display_for.get(key, key),
                "eps": len(idxs),
                "i": idxs,
            }
        )

    try:
        from episode_index_align import episode_digest
    except ImportError:  # pragma: no cover
        episode_digest = None
    digest = episode_digest(episodes) if episode_digest else ""
    payload = {
        "meta": {
            "builtAt": datetime.now(timezone.utc).isoformat(),
            "episodeCount": len(episodes),
            "episodeDigest": digest,
            "indexedEpisodeDigest": digest,
            "needsFullRebuild": False,
            "transcriptDigest": transcript_digest,
            "episodesWithText": with_text,
            "termCount": len(terms_out),
            "minDf": args.min_df,
            "sources": ["title", "transcript"],
            "translation": "argos-pt-es-en" if not args.skip_translate else "none",
            "note": (
                "Terms are English; non-English title/transcript forms were translated "
                "and merged. Multi-word concepts kept via lexicon + collocations. "
                "`i` are episode indexes into episodes.json for filter-aware re-ranking."
            ),
        },
        "terms": terms_out,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    size_kb = OUT_PATH.stat().st_size // 1024
    print(f"wrote {OUT_PATH} ({size_kb} KB, {len(terms_out)} terms)", flush=True)
    print("top 15:", ", ".join(f"{t['w']}({t['eps']})" for t in terms_out[:15]), flush=True)


if __name__ == "__main__":
    main()
