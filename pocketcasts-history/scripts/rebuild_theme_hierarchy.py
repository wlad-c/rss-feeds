#!/usr/bin/env python3
"""Rebuild themes.json + episode-themes.json — flat ~100-theme taxonomy.

Evidence priority per episode (strict):
  1. Full transcript (transcript / stt / youtube store)
  2. Episode notes / show notes
  3. Title + show name
  Topic matching uses the best available source only (not a noisy blend).

Other rules:
  - Flat, one click; no parent/child.
  - Local themes are always specific (never bare countries).
  - Geo cues + title actors still come from title/show (and show priors).
  - Theme min_hits is honored on short *and* long text (a lone "Spotify" in
    show-notes must not light Music). Long transcripts also scale the floor.
  - Scrub production/platform boilerplate before matching (NPR
    "(SOUNDBITE OF MUSIC)", STT "[music]" beds, Apple/Spotify distribution
    footers, licensing collective lines).
  - Hard-news shows are NOT banned from Music/Film/etc. Body text can tag
    them when there is *substance* (album, Grammys, Emmys, musician, …).
    Bare leftover "music" / weak tokens alone are not enough — so NPR covering
    the Emmys tags Film & TV, and Music only when the episode is actually
    covering music news (Grammys, album, music industry…), not soundbite beds.
  - Theme *hours* are time-shares within each episode (transcript hit density;
    equal split when only title/notes), not full duration × every tag.
  - Show priors baseline known coverage (A Hora → BR politics; Braincast → tech/culture).
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "tables"

# ---------------------------------------------------------------------------
# Geo cues — title / show, plus a long transcript when a place is discussed
# often enough to clear the length-scaled hit floor.
# ---------------------------------------------------------------------------
GEO: dict[str, list[str]] = {
    "br": [
        r"\bbrasil\b", r"\bbrazil\b", r"\bbrasileir", r"\bbolsonar",
        r"\blula\b", r"\blulinha\b", r"\bstf\b", r"\btse\b", r"\bstj\b",
        r"\bplanalto\b", r"\bbras[ií]lia\b", r"\bmoraes\b", r"\bxand[aã]o\b",
        r"\bfachin\b", r"\btoffoli\b", r"\bkassio\b", r"\bgilmar\b",
        r"\btarc[ií]sio\b", r"\bhaddad\b", r"\bhugo motta\b", r"\balcolumbre\b",
        r"\bdatafolha\b", r"\bfl[aá]vio\b", r"\bpetismo\b", r"\bantipetismo\b",
        r"\bcongresso nacional\b", r"\bc[aâ]mara dos deputados\b",
        r"\bsenado federal\b", r"\bsupremo\b",
    ],
    "au": [
        r"\baustralia\b", r"\baustralian\b", r"\balbanese\b", r"\balbo\b",
        r"\bdutton\b", r"\bcanberra\b", r"\bqueensland\b", r"\bnsw\b",
        r"\bvictoria\b", r"\bsydney\b", r"\bmelbourne\b", r"\bone nation\b",
        r"\bpauline hanson\b", r"\baustralian politics\b", r"\bpolitics now\b",
        r"\babc news\b", r"\brobodebt\b", r"\bnacc\b", r"\bpenny wong\b",
    ],
    "us": [
        r"\bunited states\b", r"\bestados unidos\b", r"\bu\.s\.a\.\b", r"\bu\.s\.\b", r"\btrump\b",
        r"\bbiden\b", r"\bharris\b", r"\bkamala\b", r"\bobama\b",
        r"\bwhite house\b", r"\bwashington\b", r"\bcongress\b", r"\bscotus\b",
        r"\bmaga\b", r"\bgop\b", r"\bpentagon\b", r"\bcapitol\b",
        r"\bcapit[oó]lio\b", r"\bfbi\b", r"\bvance\b", r"\bhegseth\b",
    ],
    "eu": [
        r"\beurope\b", r"\beuropean\b", r"\beuropa\b", r"\beuropeu",
        r"\beu\b", r"\bfrance\b", r"\bfran[cç]a\b",
        r"\bmacron\b", r"\bgermany\b", r"\balemanha\b", r"\bscholz\b",
        r"\bmerkel\b", r"\buk\b", r"\bbritain\b", r"\bunited kingdom\b",
        r"\breino unido\b", r"\bbrexit\b", r"\bstarmer\b", r"\bspain\b", r"\bespanha\b",
        r"\bitaly\b", r"\bitalia\b", r"\bit[aá]lia\b", r"\bmeloni\b",
        r"\bnetherlands\b", r"\bholanda\b", r"\bsweden\b", r"\bsu[eé]cia\b",
        r"\bpoland\b", r"\bpol[oô]nia\b", r"\bhungary\b", r"\bhungria\b",
        r"\borb[aá]n\b", r"\bportugal\b", r"\bbrussels\b", r"\bruxelas\b", r"\bafd\b",
        r"\ble pen\b",
    ],
    "my": [
        r"\bmalaysia\b", r"\bmalaysian\b", r"\banwar\b", r"\bkuala lumpur\b",
        r"\bputrajaya\b", r"\bumno\b", r"\bpakatan\b",
    ],
    "sg": [
        r"\bsingapore\b", r"\bsingaporean\b", r"\blee hsien loong\b",
        r"\blawrence wong\b",
    ],
    "id": [
        r"\bindonesia\b", r"\bindonesian\b", r"\bjakarta\b", r"\bjokowi\b",
        r"\bprabowo\b", r"\bgibran\b", r"\bsubianto\b",
    ],
    "th": [
        r"\bthailand\b", r"\bthai\b", r"\bbangkok\b", r"\bprayut\b",
        r"\bpaetongtarn\b", r"\bthaksin\b",
    ],
    "ph": [
        r"\bphilippines\b", r"\bfilipino\b", r"\bmanila\b", r"\bmarcos\b",
        r"\bduterte\b",
    ],
    "vn": [
        r"\bvietnam\b", r"\bvietnamese\b", r"\bhanoi\b", r"\bho chi minh\b",
    ],
    "mm": [
        r"\bmyanmar\b", r"\bmianmar\b", r"\bburma\b", r"\bburmese\b",
        r"\bbirm[aâ]nia\b", r"\bbirman[eê]s",
        r"\baung san suu kyi\b", r"\btatmadaw\b",
    ],
    "pk": [
        r"\bpakistan\b", r"\bpakistani\b", r"\bislamabad\b", r"\bimran khan\b",
    ],
    "jp": [
        r"\bjapan\b", r"\bjapanese\b", r"\bjap[aã]o\b", r"\bjapon[eê]s",
        r"\btokyo\b", r"\bt[oó]quio\b", r"\bkishida\b",
        r"\bishiba\b",
    ],
    "kr": [
        r"\bkorea\b", r"\bkorean\b", r"\bcoreia\b", r"\bcorean[oa]s?\b",
        r"\bseoul\b", r"\bseul\b", r"\bkim jong\b",
        r"\bnorth korea\b", r"\bsouth korea\b", r"\bpyongyang\b",
        r"\bcoreia do norte\b", r"\bcoreia do sul\b",
    ],
    "sea": [
        r"\basean\b", r"\bsoutheast asia\b", r"\bsouth[- ]east asia\b",
        r"\basia[- ]pacific\b", r"\bbangladesh\b", r"\bcambodia\b",
        r"\blaos\b", r"\bpapua new guinea\b", r"\bnew zealand\b",
        r"\btimor[- ]?leste\b", r"\beast timor\b",
    ],
    "india": [
        r"\bindia\b", r"\bindian\b", r"\bmodi\b", r"\bdelhi\b", r"\bbjp\b",
        r"\bkongress\b", r"\bkashmir\b",
    ],
    "jp_kr": [
        r"\bjapan\b", r"\bjapanese\b", r"\bjap[aã]o\b", r"\btokyo\b",
        r"\bkorea\b", r"\bkorean\b", r"\bcoreia\b", r"\bseoul\b", r"\bseul\b",
        r"\bkim jong\b", r"\bnorth korea\b", r"\bcoreia do norte\b",
    ],
    "cn_tw": [
        r"\bchina\b", r"\bchinese\b", r"\bchin[eê]s", r"\bbeijing\b",
        r"\bpequim\b", r"\bxi jinping\b",
        r"\btaiwan\b", r"\btaipei\b", r"\bhong kong\b",
    ],
    "indopac": [
        r"\bindo[- ]pacific\b", r"\baukus\b", r"\bquad\b",
        r"\bsouth china sea\b", r"\bfreedom of navigation\b",
    ],
    "israel_gaza": [
        r"\bisrael\b", r"\bisraeli\b", r"\bisraelense", r"\bgaza\b",
        r"\bpalestinian\b", r"\bpalestin", r"\bpalestina\b", r"\bhamas\b",
        r"\bnetanyahu\b", r"\bwest bank\b", r"\bcisjord[aâ]nia\b",
        r"\bidf\b", r"\bhezbollah\b", r"\blebanon\b", r"\bl[ií]bano\b",
    ],
    "iran": [
        r"\biran\b", r"\bir[aã]\b", r"\biranian", r"\btehran\b", r"\bteer[aã]\b",
        r"\bkhamenei\b", r"\birgc\b",
    ],
    "me_other": [
        r"\bsaudi\b", r"\bar[aá]bia saudita\b", r"\bmiddle east\b",
        r"\boriente m[eé]dio\b", r"\bqatar\b", r"\bcater\b", r"\bsyria\b",
        r"\bs[ií]ria\b", r"\byemen\b", r"\bi[eê]men\b", r"\bhouthis\b",
        r"\biraq\b", r"\biraque\b",
    ],
    "ukraine": [
        r"\bukraine\b", r"\bukrainian\b", r"\bucr[aâ]nia\b", r"\bucranian",
        r"\bzelensky\b", r"\bkyiv\b", r"\bkiev\b", r"\bdonbas\b",
        r"\bcrimea\b", r"\bcrimeia\b",
    ],
    "russia": [
        r"\brussia\b", r"\brussian\b", r"\br[uú]ssia\b", r"\bruss[oa]",
        r"\bputin\b", r"\bmoscow\b", r"\bmoscou\b", r"\bkremlin\b",
    ],
    "latam": [
        r"\bargentina\b", r"\bchile\b", r"\bcol[oó]mbia\b", r"\bvenezuela\b",
        r"\bmexico\b", r"\bm[eé]xico\b", r"\bperu\b", r"\bper[uú]\b",
        r"\bbolivia\b", r"\bbol[ií]via\b",
        r"\becuador\b", r"\bequador\b", r"\buruguay\b", r"\buruguai\b",
        r"\bparaguay\b", r"\bparaguai\b", r"\bcuba\b", r"\bhonduras\b",
        r"\bmaduro\b", r"\bmilei\b", r"\bboric\b", r"\bpetro\b",
        r"\bamlo\b", r"\blatin america\b", r"\bam[eé]rica latina\b",
    ],
    "af": [
        r"\bafrica\b", r"\bafrican\b", r"\b[aá]frica\b", r"\bnigeria\b",
        r"\bnig[eé]ria\b", r"\bkenya\b", r"\bqu[eê]nia\b",
        r"\bsouth africa\b", r"\b[aá]frica do sul\b", r"\bethiopia\b",
        r"\beti[oó]pia\b", r"\bsahel\b", r"\bsudan\b", r"\bsud[aã]o\b",
    ],
}

# Topic pattern banks
ELEC = [
    r"\beleições\b", r"\beleição\b", r"\beleic[oõ]es\b", r"\beleic[aã]o\b",
    r"\belection\b", r"\belectoral\b", r"\bvoto\b", r"\bvota[cç]",
    r"\bvoting\b", r"\bballot\b", r"\burnas\b", r"\bcandidato\b",
    r"\bcandidate\b", r"\bcampanha\b", r"\bcampaign\b", r"\bprim[aá]rias\b",
    r"\bprimary\b", r"\brunoff\b", r"\bsegundo turno\b", r"\bpolls?\b",
    r"\bpesquisa(s)?\b", r"\bindecisos\b", r"\beleitor",
]
GOV = [
    r"\bgoverno\b", r"\bgovernment\b", r"\bminist[eé]rio\b", r"\bministros?\b",
    r"\bminister\b", r"\bcabinet\b", r"\bcongresso\b", r"\bparliament\b",
    r"\bsenado\b", r"\bsenate\b", r"\bc[aâ]mara\b", r"\bplanalto\b",
    r"\bexecutivo\b", r"\bcasa branca\b", r"\bwhite house\b", r"\blegislat",
    r"\bemendas?\b", r"\bcentr[aã]o\b", r"\baren[aã]o\b",
]
COURT = [
    r"\bstf\b", r"\btse\b", r"\bstj\b", r"\bsupremo\b", r"\bsupreme court\b",
    r"\bscotus\b", r"\bjudici[aá]rio\b", r"\bjudiciary\b", r"\btribunal\b",
    r"\bcourt\b", r"\binqu[eé]rito\b", r"\bimpeachment\b", r"\bfachin\b",
    r"\btoffoli\b", r"\bmoraes\b", r"\bkassio\b", r"\bgilmar\b",
    r"\bdelação\b", r"\bdelatores?\b",
]
MEDIA = [
    r"\bm[ií]dia\b", r"\bmedia\b", r"\bimprensa\b", r"\bpress\b",
    r"\bjornalismo\b", r"\bjournalis", r"\brede social\b", r"\bsocial media\b",
    r"\btwitter\b", r"\bfacebook\b", r"\bmeta\b", r"\bcensura\b",
    r"\bcensorship\b", r"\bdesinforma", r"\bdisinfo", r"\bfake news\b",
    r"\bdeep ?fake\b", r"\bbig techs?\b",
]
ECON = [
    r"\beconomia\b", r"\beconomy\b", r"\binfla[cç]", r"\binflation\b",
    r"\bjuros\b", r"\binterest rate\b", r"\bmercado\b", r"\bmarkets\b",
    r"\bgdp\b", r"\bpib\b", r"\bbolsa\b", r"\bstocks\b", r"\btarifa\b",
    r"\btariff\b", r"\bcom[eé]rcio\b", r"\btrade\b", r"\bdesemprego\b",
    r"\bunemployment\b", r"\bbanco central\b", r"\bfederal reserve\b",
    r"\brecess", r"\bor[cç]amento\b", r"\bbudget\b", r"\bd[oó]lares?\b",
]
CRIME = [
    r"\bcrime\b", r"\bpol[ií]cia\b", r"\bpolice\b", r"\bhomic[ií]dio\b",
    r"\bmurder\b", r"\btr[aá]fico\b", r"\bcorrup[cç]", r"\bcorruption\b",
    r"\bpris[aã]o\b", r"\bprison\b", r"\btiroteio\b", r"\bviol[eê]ncia\b",
    r"\bpf\b", r"\bpol[ií]cia federal\b",
]
DEF = [
    r"\bguerra\b", r"\bwars?\b", r"\bmilitary\b", r"\bmilitar\b",
    r"\bdefence\b", r"\bdefense\b", r"\bnato\b", r"\botan\b",
    r"\bmissile\b", r"\bairstrike\b", r"\bfor[cç]as armadas\b",
    r"\bpentagon\b", r"\bsoldiers?\b", r"\bfuzis?\b", r"\bmetralhadora\b",
    r"\barmed forces\b", r"\bbattlefield\b", r"\binvasion\b",
]
CLIM = [
    r"\bclima\b", r"\bclimate\b", r"\baquecimento global\b",
    r"\bglobal warming\b", r"\bcarbon\b", r"\bemiss[oõ]es\b", r"\bemissions\b",
    r"\bpetr[oó]leo\b", r"\boil\b", r"\bcarv[aã]o\b", r"\bcoal\b",
    r"\brenov[aá]vel\b", r"\brenewable\b", r"\bamaz[oô]nia\b",
    r"\bdesmatamento\b",
]
MIG = [
    r"\bimigra", r"\bmigra[cç]", r"\bmigration\b", r"\brefugiad",
    r"\brefugee\b", r"\basylum\b", r"\bfronteira\b", r"\bborder\b",
    r"\bdeport", r"\bvisto\b", r"\bvisa\b", r"\bice\b",
]
DIPL = [
    r"\bdiplomacia\b", r"\bdiplomacy\b", r"\bforeign policy\b",
    r"\bpol[ií]tica externa\b", r"\bonu\b", r"\bg20\b", r"\bembaixad",
    r"\bambassador\b", r"\bsanctions\b", r"\bsan[cç][oõ]es\b",
]
WAR = [
    r"\bguerra\b", r"\bwar\b", r"\binvasion\b", r"\binvas[aã]o\b",
    r"\boffensive\b", r"\bbattlefield\b", r"\bairstrike\b", r"\bmissile\b",
    r"\bceasefire\b", r"\btr[eé]gua\b", r"\bstrait\b",
]
AI = [
    r"\bai\b", r"\bartificial intelligence\b", r"\bintelig[eê]ncia artificial\b",
    r"\bchatgpt\b", r"\bopenai\b", r"\bmachine learning\b", r"\bllm\b",
    r"\balgoritmo\b", r"\balgorithm\b", r"\bagentes? aut[oô]nom",
]
PLATFORMS = [
    r"\btwitter\b", r"\bfacebook\b", r"\binstagram\b", r"\btiktok\b",
    r"\brede social\b", r"\bsocial media\b", r"\bdiscord\b", r"\bwhatsapp\b",
    r"\bmeta\b", r"\byoutube\b", r"\bbig techs?\b", r"\bplataforma",
]
ADVERTISING = [
    r"\bpublicidade\b", r"\badvertis", r"\bag[eê]ncia\b", r"\bmarketing\b",
    r"\bbranding\b", r"\ban[uú]ncio\b", r"\badtech\b", r"\bmarcas?\b",
]
HOUSING = [
    r"\bhousing\b", r"\baluguel\b", r"\bmortgage\b", r"\bimobili",
    r"\bcost of living\b", r"\bcusto de vida\b", r"\brenda\b",
]
LABOR = [
    r"\bsindicato\b", r"\bunion\b", r"\bstrike\b", r"\bgreve\b",
    r"\bwage\b", r"\bsal[aá]rio\b", r"\btrabalhista\b", r"\b6\s*x\s*1\b",
    r"\b6 por 1\b",
]
NUCLEAR = [r"\bnuclear\b", r"\buranium\b", r"\biaea\b"]
CYBER = [
    r"\bcyber\b", r"\bhacker\b", r"\bransomware\b", r"\bespionage\b",
    r"\bespionagem\b",
]
PANDEMIC = [
    r"\bcovid\b", r"\bpandemia\b", r"\bpandemic\b", r"\bvacina\b",
    r"\bvaccine\b",
]
FILM = [
    r"\bfilme\b", r"\bfilm\b", r"\bcinema\b", r"\boscar(?:s|es)?\b",
    r"\bemmys?\b", r"\bacademy awards?\b", r"\bgolden globes?\b",
    r"\bbaftas?\b", r"\bnetflix\b", r"\bs[eé]rie\b", r"\btv show\b",
    r"\bgame of thrones\b", r"\bhollywood director\b", r"\bfilm director\b",
    r"\bawards (?:show|season|night|ceremony)\b",
]
# Substance-only film cues for hard-news body text (excludes noisy bare "série").
FILM_SUBSTANCE = [
    r"\bfilme\b", r"\bfilm\b", r"\bcinema\b", r"\boscar(?:s|es)?\b",
    r"\bemmys?\b", r"\bacademy awards?\b", r"\bgolden globes?\b",
    r"\bbaftas?\b", r"\bnetflix\b", r"\btv show\b", r"\bgame of thrones\b",
    r"\bfilm directors?\b", r"\bmovie directors?\b",
    r"\bawards (?:show|season|night|ceremony)\b",
]
# Strong beat anchors for hard-news body: repeated awards cues are enough on
# their own (NPR Emmys recap) without a second unrelated token.
FILM_ANCHORS = [
    r"\boscar(?:s|es)?\b",
    r"\bemmys?\b", r"\bacademy awards?\b", r"\bgolden globes?\b",
    r"\bbaftas?\b",
    r"\bawards (?:show|season|night|ceremony)\b",
]
# Intentionally omit bare "spotify" — almost every show-notes footer lists
# Spotify as a podcast app, which flooded Music with news/politics episodes.
MUSIC_SUBSTANCE = [
    r"\bmusic industry\b", r"\bmusic scene\b", r"\bpop music\b",
    r"\blive music\b", r"\bmusic festival\b", r"\bmusic awards?\b",
    r"\bmusician\b", r"\bmusicians\b", r"\balbum\b", r"\bsongwriter\b",
    r"\bcantor\b", r"\bcantora\b", r"\bconcert\b", r"\bshow musical\b",
    r"\bdiscografia\b", r"\bdiscography\b", r"\bhip-?hop\b", r"\brapper\b",
    r"\borchestra\b", r"\bsinf[oô]nica\b", r"\bplaylist\b",
    r"\bgrammys?\b",
    # "billboard" alone matches political ad boards; require chart/magazine cue.
    r"\bbillboard (?:charts?|hot ?100|200|magazine|music)\b",
    r"\bchart[- ]topping\b",
    r"\bsingle (?:release|chart)\b", r"\bstudio album\b",
]
# Industry / awards anchors — not weak tokens like bare "concert" / "playlist".
MUSIC_ANCHORS = [
    r"\bmusic industry\b", r"\bmusic scene\b", r"\bpop music\b",
    r"\blive music\b", r"\bmusic festival\b", r"\bmusic awards?\b",
    r"\bsongwriter\b", r"\bshow musical\b",
    r"\bdiscografia\b", r"\bdiscography\b", r"\bhip-?hop\b", r"\brapper\b",
    r"\bgrammys?\b",
    r"\bbillboard (?:charts?|hot ?100|200|magazine|music)\b",
    r"\bchart[- ]topping\b",
    r"\bsingle (?:release|chart)\b", r"\bstudio album\b",
]
MUSIC = [
    r"\bm[uú]sica\b",
    # Bare "music" kept for culture/music shows; hard-news body matching
    # requires MUSIC_SUBSTANCE (or a title hit) so soundbites never suffice.
    r"\bmusic\b",
    *MUSIC_SUBSTANCE,
]
# Sport/football substance for hard-news body (avoid "games"/"copa" digressions
# lighting entertainment without real coverage — title can still unlock).
FOOTBALL_SUBSTANCE = [
    r"\bfutebol\b", r"\bfootball\b", r"\bsoccer\b", r"\bpremier league\b",
    r"\bworld cup\b", r"\bcopa do mundo\b", r"\bfifa\b",
]
SPORT_SUBSTANCE = [
    r"\bolimp[ií]", r"\bolympic", r"\bnba\b", r"\bnfl\b", r"\btennis\b",
    r"\bformula ?1\b", r"\besporte\b",
]
CULTURE_SUBSTANCE = [
    r"\bentertainment\b", r"\bcelebridade\b", r"\bfandom\b",
    r"\bvideogame\b", r"\bcultura pop\b", r"\bpop culture\b",
]
FOOTBALL = [
    r"\bfutebol\b", r"\bfootball\b", r"\bsoccer\b", r"\bcopa\b",
    r"\bworld cup\b", r"\bpremier league\b", r"\bmundial\b",
]
PHILOSOPHY = [
    r"\bfilosofia\b", r"\bphilosophy\b", r"\b[eé]tica\b", r"\bethics\b",
]
PSYCH = [
    r"\bpsicologia\b", r"\bpsychology\b", r"\bmental health\b",
    r"\bsa[uú]de mental\b", r"\bcomportamento\b", r"\bbehaviou?r\b",
]

# Title actors → local themes. Each rule is (geo_key|None, pattern, theme_ids).
# geo_key required in title/show (or Brazilian/US/AU politics show) before firing —
# prevents “segundo turno” in Ecuador or “Lula na ONU” becoming Brazilian elections.
TITLE_ACTORS: list[tuple[str | None, str, list[str]]] = [
    # Brazil — elections (campaign language; not bare Lula)
    (
        "br",
        r"\b(bolsonar|fl[aá]vio bolsonar|tarc[ií]sio|haddad|candidato|"
        r"campanha|pesquisa(s)?|eleitor|indecisos|petismo|antipetismo|"
        r"segundo turno|elei[cç])\b",
        ["br-elections", "br-government"],
    ),
    # Brazil — Lula alone is government/politics, not automatically elections
    ("br", r"\b(lula|lulinha)\b", ["br-government"]),
    # Brazil — courts
    (
        "br",
        r"\b(stf|tse|stj|supremo|fachin|toffoli|moraes|kassio|gilmar|"
        r"xand[aã]o|delação|inqu[eé]rito)\b",
        ["br-courts", "br-government"],
    ),
    # Brazil — congress / executive
    (
        "br",
        r"\b(ministros?|congresso|senado|c[aâ]mara|planalto|hugo motta|"
        r"alcolumbre|emendas?|centr[aã]o|aren[aã]o|governo|"
        r"(?<![a-z])pl(?![a-z])|(?<![a-z])pt(?![a-z]))\b",
        ["br-government"],
    ),
    # US
    (
        "us",
        r"\b(trump|biden|harris|kamala|maga|vance|hegseth)\b",
        ["us-elections", "us-government"],
    ),
    (
        "us",
        r"\b(scotus|supreme court|white house|capitol|capit[oó]lio)\b",
        ["us-government", "us-courts"],
    ),
    # Australia
    (
        "au",
        r"\b(albanese|albo|dutton|one nation|pauline hanson)\b",
        ["au-elections", "au-government"],
    ),
    # Asia-Pacific country actors
    ("my", r"\b(anwar|umno|pakatan)\b", ["my-elections", "my-government"]),
    ("id", r"\b(jokowi|prabowo|gibran|subianto)\b", ["id-elections", "id-government"]),
    ("sg", r"\b(lee hsien loong|lawrence wong)\b", ["sg-government"]),
    ("ph", r"\b(marcos|duterte)\b", ["ph-government"]),
    ("th", r"\b(thaksin|prayut|paetongtarn)\b", ["th-government"]),
    ("mm", r"\b(aung san suu kyi|tatmadaw)\b", ["mm-government"]),
    ("pk", r"\b(imran khan)\b", ["pk-government"]),
    ("jp", r"\b(kishida|ishiba)\b", ["jp-government"]),
    ("kr", r"\b(kim jong|yoon suk|pyongyang)\b", ["kr-government"]),
    # Portuguese/Spanish title cues common on Xadrez Verbal / Petit Journal
    (
        "br",
        r"\b(pol[ií]tica externa brasileira|elei[cç][oõ]es no brasil|"
        r"elei[cç][oõ]es.*brasil)\b",
        ["br-elections", "br-government"],
    ),
    (
        "latam",
        r"\b(am[eé]rica latina|col[oó]mbia|argentina|venezuela|peru|"
        r"chile|m[eé]xico|bol[ií]via)\b",
        ["latam-government"],
    ),
    (
        "latam",
        r"\b(elei[cç]|turno|urna).{0,40}(col[oó]mbia|argentina|peru|chile|"
        r"m[eé]xico|venezuela|am[eé]rica latina)|"
        r"(col[oó]mbia|argentina|peru|chile|m[eé]xico|venezuela).{0,40}"
        r"(elei[cç]|turno)\b",
        ["latam-elections", "latam-government"],
    ),
    (
        "eu",
        r"\b(protestos? na espanha|elei[cç].*espanha|espanha)\b",
        ["spain-politics", "eu-government"],
    ),
    (
        "sea",
        r"\b(timor[- ]?leste|east timor).{0,40}(elei[cç]|turno)|"
        r"(elei[cç]|turno).{0,40}(timor[- ]?leste|east timor)\b",
        ["sea-elections", "sea-government"],
    ),
]

# Shows that imply a geo even when the title is witty / actor-only
SHOW_GEO: dict[str, str] = {
    "beyond the ballot box": "my",
    "bridget's kerusi panas": "my",
    "are we ok?": "my",
    "a hora": "br",
    "foro de teresina": "br",
    "o assunto": "br",
    "boletim folha": "br",
    "durma com essa": "br",
    "australian politics": "au",
    "politics now": "au",
    "democracy sausage with mark kenny": "au",
    "7am": "au",
    "abc news daily": "au",
    "the morning edition": "au",
    "up first from npr": "us",
    "the daily": "us",
}

# Show baselines — applied to every episode of that show (title-first world).
# Keys matched case-insensitively against podcast name.
SHOW_DEFAULTS: dict[str, list[str]] = {
    "a hora": ["br-government", "br-elections"],
    "foro de teresina": ["br-government", "br-elections"],
    "o assunto": ["br-government"],
    "boletim folha": ["br-government"],
    "durma com essa": ["br-government"],
    "braincast": ["digital-culture", "ai-technology", "advertising-marketing"],
    "nerdcast": ["culture-entertainment", "digital-culture"],
    "cinemático": ["film-tv"],
    "cinematico": ["film-tv"],
    "hidden brain": ["psychology-behaviour", "ideas-society"],
    "the ezra klein show": ["ideas-society", "us-government"],
    "australian politics": ["au-government", "au-elections"],
    "politics now": ["au-government", "au-elections"],
    "democracy sausage with mark kenny": ["au-government", "au-elections"],
    "7am": ["au-government"],
    "abc news daily": ["au-government"],
    "the morning edition": ["au-government"],
    "up first from npr": ["us-government"],
    "the daily": ["us-government"],
    "xadrez verbal": ["diplomacy", "international-affairs"],
    "petit journal": ["international-affairs", "diplomacy"],
    "lowy institute": ["diplomacy", "indo-pacific-security"],
    "the national security podcast": ["defence-war", "indo-pacific-security"],
    "aspi podcast: policy, guns & money": ["defence-war", "indo-pacific-security"],
    "asia geopolitics": ["indo-pacific-security", "diplomacy"],
    "beyond the ballot box": ["my-government"],
    "bridget's kerusi panas": ["my-elections", "my-government"],
    "straight talk southeast asia": ["diplomacy"],
    "are we ok?": ["my-government"],
    "cna correspondent": ["diplomacy", "international-affairs"],
    "global roaming with geraldine doogue and hamish macdonald": [
        "international-affairs",
        "diplomacy",
    ],
    "australia in the world": ["diplomacy", "international-affairs"],
    "policy forum pod": ["diplomacy", "au-government"],
}

# Daily/policy news — entertainment domains need substance (or a title cue),
# not production beds / app-store footers / a bare leftover "music".
HARD_NEWS_SHOWS: frozenset[str] = frozenset(
    {
        "a hora",
        "foro de teresina",
        "o assunto",
        "boletim folha",
        "durma com essa",
        "australian politics",
        "politics now",
        "democracy sausage with mark kenny",
        "7am",
        "abc news daily",
        "the morning edition",
        "up first from npr",
        "the daily",
        "the run-up",
        "xadrez verbal",
        "petit journal",
        "lowy institute",
        "the national security podcast",
        "aspi podcast: policy, guns & money",
        "asia geopolitics",
        "beyond the ballot box",
        "bridget's kerusi panas",
        "straight talk southeast asia",
        "are we ok?",
        "cna correspondent",
        "global roaming with geraldine doogue and hamish macdonald",
        "australia in the world",
        "policy forum pod",
        "the ezra klein show",
    }
)
ENTERTAINMENT_DOMAIN_IDS: frozenset[str] = frozenset(
    {
        "music",
        "film-tv",
        "football",
        "sport",
        "culture-entertainment",
    }
)

# Production / distribution noise that previously lit Music/Film on every news ep.
_SCRUB_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\(SOUNDBITE OF[^)]*\)", re.I),
    re.compile(r"\[(?:music|música|theme music|bed|sting)[^\]]*\]", re.I),
    re.compile(r">>\s*\[(?:music|música)\]", re.I),
    re.compile(
        r"Independent Music Licensing Collective[^\n.]*",
        re.I,
    ),
    re.compile(r"imlcollective\.uk[^\n.]*", re.I),
    re.compile(r"news,\s*music,\s*and more", re.I),
    # Podcast-app distribution footers ("available on Apple Podcasts, Spotify…")
    re.compile(
        r"(?i)(?:available on|listen (?:to \w+ )?on|ouv[ei][^\n]{0,40}(?:em|no|na))"
        r"[^\n.]{0,160}?(?:spotify|apple podcasts|google podcasts|pocket ?casts|"
        r"deezer|acast|stitcher|outros apps)[^\n.]{0,80}"
    ),
    re.compile(
        r"(?i)(?:apple podcasts|google podcasts|pocket ?casts|deezer|acast|stitcher)"
        r"\s*[|/·•,]\s*[^\n]{0,100}?(?:spotify|outros apps)[^\n]{0,40}"
    ),
    re.compile(
        r"(?i)(?:spotify|apple podcasts|google podcasts|pocket ?casts)\s*[|/·•,]\s*"
        r"[^\n]{0,100}?(?:spotify|apple podcasts|google podcasts|deezer|outros apps)"
        r"[^\n]{0,40}"
    ),
    # NPR / network cross-promos ("Shaboozey talks about his latest album…")
    re.compile(
        r"(?i)(?:listen to|coming up on|stay with us for|tomorrow on)\s+"
        r"(?:the\s+)?(?:sunday story|up first|consider this|morning edition|"
        r"all things considered|fresh air|throughline|embedded)[^\n.]{0,200}"
    ),
    re.compile(
        r"(?i)story from up first[^\n.]{0,200}"
    ),
    # Idioms / non-music senses that otherwise light Music on hard news.
    re.compile(r"(?i)\bin concert with\b"),
    re.compile(r"(?i)\bphoto albums?\b"),
    re.compile(r"(?i)\balbum covers?\b"),
    re.compile(r"(?i)\borchestra leaders?\b"),
]


def scrub_theme_text(text: str) -> str:
    """Remove production beds + platform footers before topic matching."""
    if not text:
        return text
    out = text
    for pat in _SCRUB_PATTERNS:
        out = pat.sub(" ", out)
    return out


# min_hits: require this many pattern hits on the (scrubbed) primary text.
# Honored for both short notes and long transcripts; long text also scales up.
def T(id: str, name: str, kind: str, blurb: str, *, geo=None, topic=None, min_hits=1):
    return {
        "id": id,
        "name": name,
        "kind": kind,
        "blurb": blurb,
        "geo": geo,
        "topic": topic,
        "min_hits": min_hits,
    }


THEMES: list[dict] = [
    # ---- Brazil locals ----
    T("br-elections", "Brazilian elections", "local", "Elections and campaigns in Brazil.", geo="br", topic=ELEC),
    T("br-government", "Brazilian government", "local", "Brazilian executive, ministries, Congress.", geo="br", topic=GOV),
    T("br-courts", "Brazilian courts", "local", "STF, TSE, and Brazilian judicial politics.", geo="br", topic=COURT),
    T("br-media", "Brazilian media", "local", "Press, platforms, and media politics in Brazil.", geo="br", topic=MEDIA),
    T("br-economy", "Brazilian economy", "local", "Brazilian markets, inflation, fiscal policy.", geo="br", topic=ECON),
    T("br-crime", "Brazilian crime & security", "local", "Crime and security in Brazil.", geo="br", topic=CRIME, min_hits=2),
    T("br-climate", "Brazilian climate & Amazon", "local", "Climate, Amazon, and energy in Brazil.", geo="br", topic=CLIM),
    T("br-health", "Brazilian health policy", "local", "Public health and SUS politics in Brazil.", geo="br", topic=[r"\bsa[uú]de\b", r"\bsus\b", r"\bcovid\b", r"\bvacina\b", r"\bhospital\b"]),
    # ---- Australia locals ----
    T("au-elections", "Australian elections", "local", "Federal and state elections in Australia.", geo="au", topic=ELEC),
    T("au-government", "Australian government", "local", "Australian government and parliament.", geo="au", topic=GOV),
    T("au-economy", "Australian economy", "local", "Australian economy, rates, budgets.", geo="au", topic=ECON),
    T("au-climate", "Australian climate & energy", "local", "Climate and energy policy in Australia.", geo="au", topic=CLIM),
    T("au-defence", "Australian defence", "local", "Australian defence and AUKUS politics.", geo="au", topic=DEF + [r"\baukus\b", r"\badf\b"]),
    T("au-media", "Australian media", "local", "Australian media and press politics.", geo="au", topic=MEDIA),
    T("au-immigration", "Australian immigration", "local", "Australian immigration and borders.", geo="au", topic=MIG),
    # ---- US locals ----
    T("us-elections", "US elections", "local", "US elections and campaigns.", geo="us", topic=ELEC),
    T("us-government", "US government", "local", "US White House, Congress, federal government.", geo="us", topic=GOV),
    T("us-courts", "US courts", "local", "SCOTUS and US courts.", geo="us", topic=COURT),
    T("us-economy", "US economy", "local", "US economy, Fed, markets.", geo="us", topic=ECON),
    T("us-immigration", "US immigration", "local", "US immigration and ICE.", geo="us", topic=MIG),
    T("us-foreign-policy", "US foreign policy", "local", "US foreign policy and diplomacy.", geo="us", topic=DIPL),
    T("us-defence", "US defence", "local", "US military and Pentagon.", geo="us", topic=DEF),
    T("us-climate", "US climate & energy", "local", "US climate and energy policy.", geo="us", topic=CLIM),
    T("us-health", "US health policy", "local", "US health policy and public health.", geo="us", topic=[r"\bhealth\b", r"\bcovid\b", r"\bvaccine\b", r"\bmedicare\b", r"\bcdc\b"]),
    T("us-media", "US media", "local", "US media and platform politics.", geo="us", topic=MEDIA),
    T("us-crime", "US crime & policing", "local", "US crime and policing.", geo="us", topic=CRIME, min_hits=2),
    # ---- Regional locals ----
    T("eu-elections", "European elections", "local", "Elections across Europe.", geo="eu", topic=ELEC),
    T("eu-government", "European government", "local", "European governments and EU institutions.", geo="eu", topic=GOV),
    T("latam-elections", "Latin American elections", "local", "Elections in Latin America (ex-Brazil).", geo="latam", topic=ELEC),
    T("latam-government", "Latin American government", "local", "Governments in Latin America (ex-Brazil).", geo="latam", topic=GOV),
    T("my-elections", "Malaysian elections", "local", "Elections and campaigns in Malaysia.", geo="my", topic=ELEC),
    T("my-government", "Malaysian government", "local", "Malaysian government and politics.", geo="my", topic=GOV),
    T("id-elections", "Indonesian elections", "local", "Elections and campaigns in Indonesia.", geo="id", topic=ELEC),
    T("id-government", "Indonesian government", "local", "Indonesian government and politics.", geo="id", topic=GOV),
    T("sg-government", "Singapore government", "local", "Singapore government and politics.", geo="sg", topic=GOV),
    T("th-government", "Thai government", "local", "Thai government and politics.", geo="th", topic=GOV),
    T("ph-government", "Philippine government", "local", "Philippine government and politics.", geo="ph", topic=GOV),
    T("vn-government", "Vietnamese government", "local", "Vietnamese government and politics.", geo="vn", topic=GOV),
    T("mm-government", "Myanmar government", "local", "Myanmar government, junta, and crisis politics.", geo="mm", topic=GOV + WAR),
    T("pk-government", "Pakistani government", "local", "Pakistani government and politics.", geo="pk", topic=GOV),
    T("jp-government", "Japanese government", "local", "Japanese government and domestic politics.", geo="jp", topic=GOV),
    T("kr-government", "Korean government", "local", "South/North Korean politics and government.", geo="kr", topic=GOV),
    T("sea-elections", "Southeast Asia elections", "local", "Regional SEA/ASEAN elections without a single-country focus.", geo="sea", topic=ELEC),
    T("sea-government", "Southeast Asia government", "local", "Regional SEA/ASEAN politics without a single-country focus.", geo="sea", topic=GOV),
    T("india-elections", "Indian elections", "local", "Elections in India.", geo="india", topic=ELEC),
    T("india-government", "Indian government", "local", "Indian government and BJP/Congress politics.", geo="india", topic=GOV),
    T("japan-korea-security", "Japan & Korea security", "local", "Japan/Korea security and North Korea.", geo="jp_kr", topic=DEF + WAR + GOV),
    T("af-elections", "African elections", "local", "Elections across Africa.", geo="af", topic=ELEC),
    T("af-government", "African government", "local", "Governments across Africa.", geo="af", topic=GOV),
    T("cn-government", "Chinese government", "local", "Chinese state and CCP politics.", geo="cn_tw", topic=GOV),
    T("me-government", "Middle East government", "local", "Middle East governments (ex Israel–Gaza).", geo="me_other", topic=GOV),
    T("ru-government", "Russian government", "local", "Russian government and Kremlin.", geo="russia", topic=GOV),
    # ---- Storylines ----
    T("israel-gaza-war", "Israel–Gaza war", "story", "Israel–Gaza war coverage.", geo="israel_gaza"),
    T("ukraine-war", "Ukraine war", "story", "Russia’s war against Ukraine.", geo="ukraine"),
    T("china-taiwan", "China–Taiwan tensions", "story", "China–Taiwan cross-strait tensions.", geo="cn_tw", topic=WAR + [r"\btaiwan\b", r"\btaipei\b", r"\bstrait\b"]),
    T("indo-pacific-security", "Indo-Pacific security", "story", "AUKUS, Quad, Indo-Pacific security.", geo="indopac"),
    T("iran-conflict", "Iran conflict", "story", "Iran conflict, nuclear, and regional proxy wars.", geo="iran"),
    # ---- Frames ----
    T("extreme-right", "Extreme right", "frame", "Far-right and extreme-right movements.", topic=[
        r"\bextrema[- ]?direita\b", r"\bfar[- ]?right\b", r"\balt[- ]?right\b",
        r"\bdireita radical\b", r"\bneonazi\b", r"\bneo[- ]?nazi\b", r"\bfascis",
        r"\bbolsonarismo\b",
    ]),
    T("populism", "Populism", "frame", "Populist politics.", topic=[r"\bpopulist\b", r"\bpopulismo\b", r"\bpopulism\b"]),
    T("authoritarianism", "Authoritarianism", "frame", "Authoritarian and illiberal politics.", topic=[
        r"\bautoritar", r"\bauthoritarian\b", r"\bditadura\b", r"\bdictatorship\b",
        r"\bautocrat", r"\billiberal\b", r"\bgolpe\b", r"\bcoup\b",
    ]),
    T("feminism-gender", "Feminism & gender", "frame", "Feminism, abortion, women’s rights.", topic=[
        r"\bfeminis", r"\bg[eê]nero\b", r"\bgender\b", r"\baborto\b", r"\babortion\b",
        r"\bmisogyn", r"\bwomen'?s rights\b", r"\bdireitos? das mulheres\b", r"\bvoto feminino\b",
    ]),
    T("lgbtq", "LGBTQ+", "frame", "LGBTQ+ rights and culture.", topic=[
        r"\blgbt", r"\btransg[eê]nero\b", r"\btransgender\b", r"\bqueer\b",
    ]),
    T("human-rights", "Human rights", "frame", "Human rights and civil liberties.", topic=[
        r"\bdireitos? humanos?\b", r"\bhuman rights\b", r"\bamnesty\b",
        r"\btortura\b", r"\btorture\b", r"\bliberdade de express",
        r"\bfreedom of (speech|expression)\b",
    ]),
    T("race", "Race & racism", "frame", "Race and racism.", topic=[
        r"\bracis", r"\bracial\b", r"\bnegro\b", r"\bblack lives\b", r"\bcotas raciais\b",
    ]),
    T("indigenous", "Indigenous rights", "frame", "Indigenous and First Nations rights.", topic=[
        r"\bind[ií]gena\b", r"\bindigenous\b", r"\bquilombola\b",
        r"\bfirst nations\b", r"\bnative title\b",
    ]),
    # ---- Domains (noisy ones use higher min_hits on long transcripts) ----
    T("economy-markets", "Economy & markets", "domain", "Economy, markets, inflation, trade.", topic=ECON),
    T("housing-cost-of-living", "Housing & cost of living", "domain", "Housing and cost of living.", topic=HOUSING, min_hits=2),
    T("labor-unions", "Labor & unions", "domain", "Labor, wages, strikes, unions.", topic=LABOR, min_hits=2),
    T("defence-war", "Defence & war", "domain", "Military conflict and defence.", topic=DEF, min_hits=3),
    T("nuclear", "Nuclear", "domain", "Nuclear weapons and energy.", topic=NUCLEAR, min_hits=2),
    T("cyber-intelligence", "Cyber & intelligence", "domain", "Cybersecurity and espionage.", topic=CYBER, min_hits=2),
    T("climate-energy", "Climate & energy", "domain", "Climate policy and energy.", topic=CLIM),
    T("ai-technology", "Artificial intelligence", "domain", "AI, LLMs, and machine learning.", topic=AI),
    T("social-platforms", "Social media & platforms", "domain", "Social platforms and big tech.", topic=PLATFORMS, min_hits=2),
    T("advertising-marketing", "Advertising & marketing", "domain", "Advertising, agencies, and brands.", topic=ADVERTISING, min_hits=2),
    T("digital-culture", "Digital culture", "domain", "Digital culture, internet behaviour, creative tech.", topic=[
        r"\bcultura digital\b", r"\bdigital culture\b", r"\binternet\b",
        r"\btecnologia\b", r"\btechnology\b", r"\binova[cç]", r"\binnovation\b",
        r"\bcomportamento\b", r"\bcriativ",
    ], min_hits=2),
    T("pandemics-vaccines", "Pandemics & vaccines", "domain", "Pandemics and vaccines.", topic=PANDEMIC),
    T("health-medicine", "Health & medicine", "domain", "Health and medicine.", topic=[
        r"\bsa[uú]de\b", r"\bhealth\b", r"\bhospital\b", r"\bm[eé]dic", r"\bmedicine\b",
    ], min_hits=2),
    T("science", "Science", "domain", "Science and research.", topic=[
        r"\bcient[ií]fic", r"\bscience\b", r"\bresearch\b", r"\bpesquisa cient",
    ], min_hits=2),
    T("diplomacy", "Diplomacy", "domain", "Diplomacy and foreign policy.", topic=DIPL),
    T("international-affairs", "International affairs", "domain", "Geopolitics and world affairs.", topic=[
        r"\bgeopolitic", r"\binternational affairs\b", r"\brelações internacionais\b",
        r"\bworld affairs\b",
    ], min_hits=2),
    T("migration-borders", "Migration & borders", "domain", "Migration and borders.", topic=MIG, min_hits=2),
    T("crime-policing", "Crime & policing", "domain", "Crime and policing.", topic=CRIME, min_hits=3),
    T("corruption", "Corruption", "domain", "Corruption and graft scandals.", topic=[
        r"\bcorrup[cç]", r"\bcorruption\b", r"\bgraft\b", r"\bpropina\b",
    ], min_hits=2),
    T("film-tv", "Film & TV", "domain", "Film, TV, and streaming.", topic=FILM, min_hits=2),
    T("music", "Music", "domain", "Music and the music industry.", topic=MUSIC, min_hits=2),
    T("culture-entertainment", "Culture & entertainment", "domain", "Broader culture and entertainment.", topic=[
        r"\bcultura\b", r"\bculture\b", r"\bentertainment\b", r"\bcelebridade\b",
        r"\bfandom\b", r"\bgames?\b", r"\bvideogame\b",
    ], min_hits=2),
    T("football", "Football / soccer", "domain", "Football and World Cup.", topic=FOOTBALL, min_hits=2),
    T("sport", "Sport", "domain", "Sport beyond football.", topic=[
        r"\bolimp[ií]", r"\bolympic", r"\bnba\b", r"\bnfl\b", r"\btennis\b",
        r"\bformula ?1\b", r"\bsport\b", r"\besporte\b",
    ], min_hits=2),
    T("philosophy-ethics", "Philosophy & ethics", "domain", "Philosophy and ethics.", topic=PHILOSOPHY, min_hits=2),
    T("psychology-behaviour", "Psychology & behaviour", "domain", "Psychology and behaviour.", topic=PSYCH, min_hits=2),
    T("ideas-society", "Ideas & society", "domain", "Ideas, society, and everyday life.", topic=[
        r"\bsociedade\b", r"\bsociety\b", r"\brelacionamento\b", r"\brelationship\b",
        r"\bideas?\b", r"\bideias?\b",
    ], min_hits=2),
    T("history", "History", "domain", "History and memory.", topic=[
        r"\bhist[oó]ria\b", r"\bhistory\b", r"\bguerra fria\b", r"\bcold war\b",
        r"\bimp[eé]rio\b", r"\bempire\b", r"\bcolonial\b",
    ], min_hits=2),
    T("press-journalism", "Press & journalism", "domain", "Press and journalism.", topic=[
        r"\bimprensa\b", r"\bpress\b", r"\bjornalismo\b", r"\bjournalis",
        r"\bnewsroom\b",
    ], min_hits=2),
    T("disinformation", "Disinformation", "domain", "Disinformation and fake news.", topic=[
        r"\bdesinforma", r"\bdisinfo", r"\bfake news\b", r"\bmisinforma",
        r"\bdeep ?fake\b",
    ], min_hits=2),
    T("religion", "Religion & belief", "domain", "Religion and belief.", topic=[
        r"\breligion\b", r"\breligi[aã]o\b", r"\bchurch\b", r"\bigreja\b",
        r"\bislam\b", r"\bmuslim\b", r"\bchristian", r"\bevangelical",
    ], min_hits=2),
    T("education", "Education", "domain", "Schools and universities.", topic=[
        r"\beducation\b", r"\beduca[cç]", r"\bschool\b", r"\bescola\b",
        r"\buniversity\b", r"\buniversidade\b", r"\benem\b",
    ], min_hits=2),
    # ---- Extra granularity toward ~100 ----
    T("br-congress", "Brazilian Congress", "local", "Brazilian Chamber, Senate, and amendments.", geo="br", topic=[
        r"\bcongresso\b", r"\bsenado\b", r"\bc[aâ]mara\b", r"\bemendas?\b",
        r"\bhugo motta\b", r"\balcolumbre\b", r"\bcentr[aã]o\b",
    ]),
    T("us-congress", "US Congress", "local", "US House, Senate, and Capitol Hill.", geo="us", topic=[
        r"\bcongress\b", r"\bsenate\b", r"\bhouse of representatives\b",
        r"\bcapitol\b", r"\bcapit[oó]lio\b",
    ]),
    T("trade-tariffs", "Trade & tariffs", "domain", "Trade policy and tariffs.", topic=[
        r"\btarifa\b", r"\btariff\b", r"\bcom[eé]rcio\b", r"\btrade war\b",
        r"\btrade deal\b", r"\bprotecionismo\b", r"\bprotectionism\b",
    ], min_hits=2),
    T("central-banks", "Central banks & rates", "domain", "Central banks and interest rates.", topic=[
        r"\bbanco central\b", r"\bfederal reserve\b", r"\bthe fed\b",
        r"\brba\b", r"\binterest rate\b", r"\bjuros\b", r"\bselic\b",
    ], min_hits=2),
    T("startups-venture", "Startups & venture", "domain", "Startups and venture capital.", topic=[
        r"\bstartup\b", r"\bventure capital\b", r"\bunic[oó]rnio\b",
        r"\bsilicon valley\b", r"\bipo\b",
    ], min_hits=2),
    T("gaming", "Gaming", "domain", "Video games and gaming culture.", topic=[
        r"\bvideogame\b", r"\bvideo game\b", r"\bgaming\b", r"\be-?sport",
        r"\bplaystation\b", r"\bxbox\b", r"\bnintendo\b",
    ], min_hits=2),
    T("books-literature", "Books & literature", "domain", "Books and literature.", topic=[
        r"\blivro\b", r"\bbook\b", r"\bliteratura\b", r"\bliterature\b",
        r"\bnovel\b", r"\bromancista\b", r"\bauthor\b", r"\bescriptor\b",
    ], min_hits=2),
    T("space", "Space", "domain", "Space exploration and satellites.", topic=[
        r"\bnasa\b", r"\bspacex\b", r"\bsatellite\b", r"\bspace\b",
        r"\bespa[cç]o\b", r"\bastronaut",
    ], min_hits=2),
    T("weather-disasters", "Weather & disasters", "domain", "Storms, floods, fires, disasters.", topic=[
        r"\bhurricane\b", r"\bflood", r"\bwildfire\b", r"\bearthquake\b",
        r"\bcyclone\b", r"\benchente", r"\binc[eê]ndio", r"\bdesastre\b",
    ], min_hits=2),
    T("eu-far-right", "European far right", "local", "Far-right parties and politics in Europe.", geo="eu", topic=[
        r"\bfar[- ]?right\b", r"\bextrema[- ]?direita\b", r"\bafd\b",
        r"\ble pen\b", r"\bmeloni\b", r"\borb[aá]n\b", r"\bnational rally\b",
    ]),
    T("venezuela-crisis", "Venezuela crisis", "local", "Venezuela politics and crisis.", geo="latam", topic=[
        r"\bvenezuela\b", r"\bmaduro\b", r"\bguaid[oó]\b",
    ]),
    T("argentina-politics", "Argentine politics", "local", "Argentine politics and Milei.", geo="latam", topic=[
        r"\bargentina\b", r"\bmilei\b", r"\bperon",
    ]),
    T("uk-politics", "UK politics", "local", "UK politics, Brexit, Westminster.", geo="eu", topic=[
        r"\buk\b", r"\bbritain\b", r"\bbrexit\b", r"\bstarmer\b",
        r"\bwestrminster\b", r"\bwestminster\b", r"\btories\b", r"\blabour\b",
    ]),
    T("france-politics", "French politics", "local", "French politics and Macron.", geo="eu", topic=[
        r"\bfrance\b", r"\bfran[cç]a\b", r"\bmacron\b", r"\ble pen\b",
    ]),
    T("spain-politics", "Spanish politics", "local", "Spanish politics, protests, and parties.", geo="eu", topic=[
        r"\bspain\b", r"\bespanha\b", r"\bespa[nñ]a\b", r"\bsanchez\b",
        r"\bs[aá]nchez\b", r"\bvox\b", r"\bcatalunha\b", r"\bcatalonia\b",
        r"\bprotestos? na espanha\b",
    ]),
    T("germany-politics", "German politics", "local", "German politics and AfD.", geo="eu", topic=[
        r"\bgermany\b", r"\balemanha\b", r"\bscholz\b", r"\bafd\b", r"\bmerkel\b",
    ]),
]


def _compile(pats: list[str] | None) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in (pats or [])]


GEO_RE = {k: _compile(v) for k, v in GEO.items()}
ACTOR_RE = [(geo, re.compile(p, re.I), ids) for geo, p, ids in TITLE_ACTORS]
COMPILED = [
    {
        **t,
        "geo_re": GEO_RE.get(t["geo"] or "", []),
        "topic_re": _compile(t.get("topic")),
    }
    for t in THEMES
]
THEME_IDS = {t["id"] for t in COMPILED}

# Hard-news body evidence for entertainment domains — excludes bare "music" /
# weak tokens that survive scrub misses. Title cues still use full topic_re.
ENTERTAINMENT_SUBSTANCE_RE: dict[str, list[re.Pattern]] = {
    "music": _compile(MUSIC_SUBSTANCE),
    "film-tv": _compile(FILM_SUBSTANCE),
    "football": _compile(FOOTBALL_SUBSTANCE),
    "sport": _compile(SPORT_SUBSTANCE),
    "culture-entertainment": _compile(CULTURE_SUBSTANCE),
}
# Awards / industry anchors: enough to unlock Film/Music on hard news when
# repeated (or paired with any second substance cue). Weak tokens alone never
# qualify via this map.
ENTERTAINMENT_ANCHOR_RE: dict[str, list[re.Pattern]] = {
    "music": _compile(MUSIC_ANCHORS),
    "film-tv": _compile(FILM_ANCHORS),
}


# Per-episode memo of regex hit counts; cleared at the start of each episode.
_COUNT_MEMO: dict[tuple[int, int], tuple[str, int]] = {}


def _pattern_count(p: re.Pattern, text: str) -> int:
    key = (id(p), id(text))
    hit = _COUNT_MEMO.get(key)
    if hit is not None and hit[0] is text:
        return hit[1]
    n = len(p.findall(text))
    _COUNT_MEMO[key] = (text, n)
    return n


def match_count(pats: list[re.Pattern], text: str) -> int:
    if not pats or not text:
        return 0
    n = 0
    for p in pats:
        n += _pattern_count(p, text)
    return n


def matches(pats: list[re.Pattern], text: str, *, min_hits: int = 1, long_text: bool = False) -> bool:
    # Honor theme min_hits on short text too — otherwise a single "Spotify" in
    # show-notes (or one scrub-miss) lights noisy domains like Music.
    # Long transcripts also scale the floor with length so digressions don't
    # spray every domain/frame on multi-hour geopolitics shows.
    floor = max(1, int(min_hits or 1))
    if long_text:
        scaled = max(5, len(text) // 15000)  # ~185k chars → 12; ~300k → 20
        need = max(floor, scaled)
    else:
        need = floor
    if not pats or not text:
        return False
    n = 0
    for p in pats:
        n += _pattern_count(p, text)
        if n >= need:
            return True
    return False


def _norm_label(s: str | None) -> str:
    return " ".join((s or "").casefold().split())


def _note_matches_episode(note: dict, ep_p: str, ep_e: str) -> bool:
    """Reject notes that drifted to the wrong episode_idx."""
    if not isinstance(note, dict):
        return False
    np_, ne = note.get("p"), note.get("e")
    if not (np_ or "").strip() and not (ne or "").strip():
        return True  # legacy notes without labels
    return _norm_label(np_) == _norm_label(ep_p) and _norm_label(ne) == _norm_label(ep_e)


def primary_evidence(
    i: int,
    notes: dict,
    full_texts: dict[str, str],
    title_show: str,
    *,
    ep_p: str = "",
    ep_e: str = "",
    title_only: str | None = None,
) -> tuple[str, str, bool]:
    """Return (text, src, is_long) with priority: transcript → notes → title.

    Title-only fallback uses the episode title, not the show name. Show names
    such as "Beyond the Ballot Box" otherwise leak topic tokens ("ballot")
    into every episode of that show.

    ``full_texts`` must already be alignment-safe (podcast+title matched).
    Notes are rejected when embedded p/e labels disagree with the episode.
    """
    tx = scrub_theme_text(full_texts.get(str(i)) or "")
    if tx.strip():
        note = notes.get(str(i)) or {}
        if (
            isinstance(note, dict)
            and _note_matches_episode(note, ep_p, ep_e)
            and note.get("src")
        ):
            src = note.get("src")
        else:
            src = "transcript"
        # >4k ≈ real episode body; short show-notes stay "short" for priors/hits
        return tx, src or "transcript", len(tx) > 4000
    note = notes.get(str(i)) or {}
    if isinstance(note, dict) and _note_matches_episode(note, ep_p, ep_e):
        nt = scrub_theme_text((note.get("text") or "").strip())
        if nt:
            return nt, note.get("src") or "notes", len(nt) > 800
    fallback = title_only if title_only is not None else title_show
    return scrub_theme_text(fallback), "title", False


def show_key(show: str) -> str:
    return (show or "").strip().lower()


def show_defaults(show: str) -> list[str]:
    key = show_key(show)
    if key in SHOW_DEFAULTS:
        return list(SHOW_DEFAULTS[key])
    for k, ids in SHOW_DEFAULTS.items():
        if k in key or key in k:
            return list(ids)
    return []


def show_geo(show: str) -> str | None:
    key = show_key(show)
    if key in SHOW_GEO:
        return SHOW_GEO[key]
    for k, g in SHOW_GEO.items():
        if k in key or key in k:
            return g
    return None


def is_hard_news_show(show: str) -> bool:
    key = show_key(show)
    if key in HARD_NEWS_SHOWS:
        return True
    for k in HARD_NEWS_SHOWS:
        if k in key or key in k:
            return True
    return False


def tag_episode(
    *,
    title_show: str,
    primary: str,
    primary_long: bool,
    show: str,
    geo_hit: dict[str, bool],
) -> list[str]:
    hits: list[str] = []

    def add(tid: str) -> None:
        if tid in THEME_IDS and tid not in hits:
            hits.append(tid)

    # Show can imply geo for actor rules (A Hora titles rarely say “Brasil”)
    sg = show_geo(show)
    if sg:
        geo_hit = dict(geo_hit)
        geo_hit[sg] = True

    # 1) Show baselines (known coverage). Residual SEA themes are skipped when a
    # specific Asia country geo already fired — otherwise BFM/regional shows
    # would re-inflate the broad bucket on every Malaysia/Japan episode.
    # When a long transcript is available, ground each default in that text so
    # multi-hour geopolitics shows (Xadrez Verbal) don't inherit empty priors.
    specific_asia = any(
        geo_hit.get(k)
        for k in ("my", "sg", "id", "th", "ph", "vn", "mm", "pk", "jp", "kr", "cn_tw", "india")
    )
    defaults = [
        tid
        for tid in show_defaults(show)
        if not (specific_asia and tid in ("sea-government", "sea-elections"))
    ]
    by_id = {c["id"]: c for c in COMPILED}
    title_only = (title_show or "").split("\n", 1)[0]
    election_ids = {tid for tid in THEME_IDS if tid.endswith("-elections")}
    election_cue = matches(_compile(ELEC), primary) or matches(_compile(ELEC), title_only)
    grounded: list[str] = []
    for tid in defaults:
        if tid in election_ids and not election_cue:
            continue
        if not primary_long:
            add(tid)
            continue
        meta = by_id.get(tid)
        if not meta:
            continue
        topic_re = meta.get("topic_re") or []
        geo_re = meta.get("geo_re") or []
        if topic_re and matches(topic_re, primary, min_hits=1, long_text=True):
            grounded.append(tid)
        elif geo_re and matches(geo_re, primary, min_hits=1, long_text=True):
            grounded.append(tid)
        elif not topic_re and not geo_re:
            grounded.append(tid)
    if primary_long:
        if grounded:
            for tid in grounded:
                add(tid)
        else:
            # transcript didn't support any prior — still keep a soft baseline
            for tid in defaults:
                if tid in election_ids and not election_cue:
                    continue
                add(tid)

    # 2) Title actors → local compounds (geo-gated; titles carry witty politics cues)
    for gk, cre, ids in ACTOR_RE:
        if gk and not geo_hit.get(gk):
            continue
        if cre.search(title_show):
            for tid in ids:
                add(tid)

    # 3) Local / story — topic match on primary evidence; geo from title/show
    for t in COMPILED:
        if t["kind"] not in ("local", "story"):
            continue
        gk = t["geo"]
        if not gk or not geo_hit.get(gk):
            continue
        if gk == "sea" and (
            geo_hit.get("my")
            or geo_hit.get("sg")
            or geo_hit.get("id")
            or geo_hit.get("th")
            or geo_hit.get("ph")
            or geo_hit.get("vn")
            or geo_hit.get("mm")
            or geo_hit.get("pk")
            or geo_hit.get("jp")
            or geo_hit.get("kr")
            or geo_hit.get("cn_tw")
            or geo_hit.get("au")
            or geo_hit.get("us")
            or geo_hit.get("india")
        ):
            continue
        topic_re = t["topic_re"]
        if t["kind"] == "story" and not topic_re:
            add(t["id"])
            continue
        title_topic = bool(topic_re) and matches(
            topic_re, title_only, min_hits=1, long_text=False
        )
        if topic_re and (
            title_topic
            or matches(
                topic_re, primary, min_hits=t["min_hits"], long_text=primary_long
            )
        ):
            add(t["id"])

    # 4) Frames + domains — primary evidence only
    domain_hits: list[tuple[int, str]] = []
    for t in COMPILED:
        if t["kind"] not in ("frame", "domain"):
            continue
        topic_re = t["topic_re"]
        if not topic_re:
            continue
        title_hit = matches(topic_re, title_only, min_hits=1, long_text=False)
        if title_hit or matches(
            topic_re, primary, min_hits=t["min_hits"], long_text=primary_long
        ):
            if t["kind"] == "frame":
                add(t["id"])
            else:
                domain_hits.append((max(match_count(topic_re, primary), 1), t["id"]))

    # Keep every domain that cleared the transcript hit floor. Time shares
    # later split the episode duration by hit density, so a smaller topic
    # stays in the database without receiving the whole episode.
    for _n, tid in domain_hits:
        add(tid)

    # Hard-news shows: entertainment domains when the episode is *actually*
    # covering that beat — not banned, but not lit by soundbite beds, metaphors
    # ("in concert with"), photo "album covers", or network cross-promos.
    # Accept if (a) the title cues it (Emmys/Oscars/Grammys in the rundown),
    # (b) awards/industry *anchors* appear (≥2 hits, or 1 anchor + another
    # substance cue), or (c) denser multi-cue substance for long digressions.
    if is_hard_news_show(show):
        def entertainment_coverage(tid: str) -> bool:
            meta = by_id.get(tid) or {}
            topic_re = meta.get("topic_re") or []
            if topic_re and matches(topic_re, title_show, min_hits=1, long_text=False):
                return True
            substance = ENTERTAINMENT_SUBSTANCE_RE.get(tid) or topic_re
            if not substance:
                return False
            total = 0
            distinct = 0
            for pat in substance:
                n = len(pat.findall(primary))
                if n:
                    distinct += 1
                    total += n
            anchors = ENTERTAINMENT_ANCHOR_RE.get(tid) or []
            anchor_total = 0
            for pat in anchors:
                anchor_total += len(pat.findall(primary))
            # NPR Emmys thrice / Grammys + album / music industry + awards.
            if anchor_total >= 2:
                return True
            if anchor_total >= 1 and distinct >= 2 and total >= 2:
                return True
            # Multi-hour geopolitics digressions need denser evidence so a
            # cantor/rapper name-drop does not become Music news.
            if primary_long and len(primary) > 80000:
                min_total = max(5, len(primary) // 40000)
                min_distinct = 3
                return (distinct >= min_distinct and total >= min_total) or total >= min_total + 4
            # Weak pairs (playlist+cantor, musician+orchestra metaphor) need
            # a third cue or denser repetition — not two stray tokens.
            return (distinct >= 3 and total >= 3) or total >= 5

        hits = [
            tid
            for tid in hits
            if tid not in ENTERTAINMENT_DOMAIN_IDS or entertainment_coverage(tid)
        ]
        for tid in ENTERTAINMENT_DOMAIN_IDS:
            if entertainment_coverage(tid):
                add(tid)

    return hits


def theme_weights(
    hits: list[str],
    *,
    primary: str,
    primary_long: bool,
    theme_by_id: dict[str, dict],
) -> dict[str, float]:
    """Share of episode duration attributable to each theme (sums to 1.0).

    With a long transcript, weight by topic/geo hit counts so a 5h multi-topic
    show does not credit 5h to every tag. Without transcript evidence, split
    equally across assigned themes (still far better than full duration each).
    """
    if not hits:
        return {}
    if len(hits) == 1:
        return {hits[0]: 1.0}
    if not primary_long:
        w = 1.0 / len(hits)
        return {tid: w for tid in hits}
    scores: dict[str, float] = {}
    generic_ids: set[str] = set()
    geo_generic_n: dict[str, int] = {}
    raw_topic = {t["id"]: t.get("topic") or [] for t in THEMES}
    for tid in hits:
        meta = theme_by_id.get(tid) or {}
        topic = raw_topic.get(tid) or []
        # Shared government/election word lists fire on every country. Weight
        # those themes by the place itself so one generic verb cannot give
        # Brazil, the US, and Europe the same inflated share.
        if meta.get("geo") and (not topic or topic == GOV or topic == ELEC):
            generic_ids.add(tid)
            geo_generic_n[meta["geo"]] = geo_generic_n.get(meta["geo"], 0) + 1
    for tid in hits:
        meta = theme_by_id.get(tid) or {}
        topic_re = meta.get("topic_re") or []
        geo_re = meta.get("geo_re") or []
        if tid in generic_ids and geo_re:
            hits_n = max(match_count(geo_re, primary), 1)
            scores[tid] = hits_n / max(geo_generic_n.get(meta.get("geo") or "", 1), 1)
        elif topic_re:
            scores[tid] = float(max(match_count(topic_re, primary), 1))
        else:
            scores[tid] = float(max(match_count(geo_re, primary), 1))
    total = sum(scores.values()) or float(len(hits))
    return {tid: scores[tid] / total for tid in hits}


def record_evidence(
    evidence: dict[str, Counter],
    tid: str,
    *,
    src: str,
    primary: str,
    title_show: str,
    topic_re: list[re.Pattern],
    geo_re: list[re.Pattern],
) -> None:
    pats = topic_re or geo_re
    bucket = {
        "transcript": "transcript",
        "stt": "transcript",
        "youtube": "transcript",
        "notes": "notes",
        "show-notes": "notes",
        "title": "title",
    }.get(src, "title")
    if not pats:
        evidence[tid][bucket] += 1
        return
    # Hits without a pattern match come from show defaults or title actors.
    evidence[tid][bucket] += 1


_TAG_JOB: dict = {}

# In Portuguese "eu" means "I", so it must not count as the European Union.
_PT_PRONOUN_EU = re.compile(r"\beu\b", re.I)


def drop_portuguese_pronoun(show: str, text: str) -> str:
    if show_key(show) == "o assunto":
        return _PT_PRONOUN_EU.sub(" ", text)
    return text


def _tag_one(i: int) -> tuple[str, list[str], dict[str, float]]:
    ep = _TAG_JOB["episodes"][i]
    notes = _TAG_JOB["notes"]
    full_texts = _TAG_JOB["full_texts"]
    theme_by_id = _TAG_JOB["theme_by_id"]
    _COUNT_MEMO.clear()
    title = ep.get("e") or ""
    show = ep.get("p") or ""
    folder = (ep.get("f") or "").strip()
    safe_folder = ""
    fl = folder.lower()
    if fl in {
        "entertaining",
        "history, geography & culture",
        "good to know",
        "health & science",
        "rights, diversity & inclusion",
    }:
        safe_folder = folder
    title_show = f"{title}\n{show}\n{safe_folder}"
    primary, src, primary_long = primary_evidence(
        i,
        notes,
        full_texts,
        title_show,
        ep_p=show,
        ep_e=title,
        title_only=title,
    )
    title_show = drop_portuguese_pronoun(show, title_show)
    primary = drop_portuguese_pronoun(show, primary)
    # Title/show still gate local themes, and a long transcript can also
    # establish a place when that place is discussed at length.
    geo_hit = {}
    for k, rs in GEO_RE.items():
        geo_hit[k] = matches(rs, title_show) or (
            primary_long and matches(rs, primary, long_text=True)
        )
    hits = tag_episode(
        title_show=title_show,
        primary=primary,
        primary_long=primary_long,
        show=show,
        geo_hit=geo_hit,
    )

    weights = theme_weights(
        hits,
        primary=primary,
        primary_long=primary_long,
        theme_by_id=theme_by_id,
    )
    return src, hits, weights


def _tag_each(episodes: list[dict], notes: dict, full_texts: dict, theme_by_id: dict):
    import multiprocessing
    import os

    _TAG_JOB.update(episodes=episodes, notes=notes, full_texts=full_texts, theme_by_id=theme_by_id)
    workers = min(os.cpu_count() or 1, 8)
    if len(episodes) < 500 or workers < 2 or "fork" not in multiprocessing.get_all_start_methods():
        for i in range(len(episodes)):
            yield _tag_one(i)
        return
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        for n, result in enumerate(pool.imap(_tag_one, range(len(episodes)), chunksize=16), 1):
            if n % 2000 == 0:
                print(f"  tagged {n}/{len(episodes)}", flush=True)
            yield result


def tag_all(
    episodes: list[dict],
    notes: dict,
    full_texts: dict[str, str] | None = None,
) -> tuple[list[list[str]], list[dict[str, float]], dict]:
    counts: Counter = Counter()
    samples: dict[str, list] = defaultdict(list)
    by_year: dict[str, Counter] = defaultdict(Counter)
    evidence: dict[str, Counter] = defaultdict(Counter)
    hours_acc: dict[str, float] = defaultdict(float)
    tagged: list[list[str]] = []
    weights_out: list[dict[str, float]] = []
    full_texts = full_texts or {}
    theme_by_id = {t["id"]: t for t in COMPILED}
    src_counts: Counter = Counter()

    for (i, ep), (src, hits, weights) in zip(
        enumerate(episodes), _tag_each(episodes, notes, full_texts, theme_by_id)
    ):
        title = ep.get("e") or ""
        show = ep.get("p") or ""
        src_counts[src] += 1
        # Episode duration → theme hours via shares
        dur = ep.get("dur") or ""
        ep_hours = 0.0
        if isinstance(dur, (int, float)):
            ep_hours = float(dur) / 3600.0
        elif isinstance(dur, str) and dur.strip():
            parts = dur.strip().split(":")
            try:
                nums = [int(x) for x in parts]
            except ValueError:
                nums = []
            if len(nums) == 3:
                ep_hours = nums[0] + nums[1] / 60.0 + nums[2] / 3600.0
            elif len(nums) == 2:
                ep_hours = nums[0] / 60.0 + nums[1] / 3600.0

        for tid in hits:
            t = theme_by_id[tid]
            counts[tid] += 1
            by_year[tid][str(ep.get("y") or "")] += 1
            hours_acc[tid] += ep_hours * float(weights.get(tid) or 0.0)
            record_evidence(
                evidence,
                tid,
                src=src,
                primary="",
                title_show="",
                topic_re=t["topic_re"],
                geo_re=t["geo_re"],
            )
            if len(samples[tid]) < 8:
                samples[tid].append(
                    {"i": i, "e": title, "p": show, "d": ep.get("d")}
                )
        tagged.append(hits)
        # Round shares for compact JSON
        weights_out.append(
            {tid: round(float(weights[tid]), 4) for tid in hits if tid in weights}
        )

    catalog = []
    for t in COMPILED:
        tid = t["id"]
        ev = dict(evidence.get(tid) or {})
        catalog.append(
            {
                "id": tid,
                "name": t["name"],
                "blurb": t["blurb"],
                "kind": t["kind"],
                "facet": t["kind"],
                "count": int(counts.get(tid, 0)),
                "hours": round(float(hours_acc.get(tid, 0.0)), 2),
                "byYear": dict(sorted(by_year[tid].items())),
                "evidence": {
                    "title": int(ev.get("title", 0)),
                    "notes": int(ev.get("notes", 0)),
                    "transcript": int(ev.get("transcript", 0)),
                },
                "samples": samples[tid],
                "children": [],
            }
        )
    catalog.sort(key=lambda x: (-x["hours"], -x["count"]))
    flat = [{k: v for k, v in p.items() if k != "children"} for p in catalog]

    meta = {
        "totalEpisodes": len(episodes),
        "episodesWithTheme": sum(1 for t in tagged if t),
        "parentCount": len(catalog),
        "placeParentCount": sum(1 for t in catalog if t["kind"] in ("local", "story")),
        "topicParentCount": sum(1 for t in catalog if t["kind"] in ("frame", "domain")),
        "childCount": 0,
        "themeCount": len(catalog),
        "evidenceSourceCounts": dict(src_counts),
        "episodesWithTranscriptEvidence": int(src_counts.get("transcript", 0) + src_counts.get("stt", 0) + src_counts.get("youtube", 0)),
        "episodesWithNotesEvidence": int(src_counts.get("notes", 0) + src_counts.get("show-notes", 0)),
        "episodesWithTitleOnlyEvidence": int(src_counts.get("title", 0)),
        "method": "flat-transcript-first-time-shares",
        "note": (
            "Flat themes. Hours are within-episode time shares. Evidence: transcript → notes → "
            "title/show. Geo + actors from title/show; show priors baseline known "
            "coverage. Scrubs production/platform boilerplate; theme min_hits apply to "
            "short and long text; hard-news entertainment needs title cue or substance "
            "body terms (not bare leftover music/soundbites)."
        ),
    }
    return tagged, weights_out, {"meta": meta, "themes": catalog, "flat": flat}


def main() -> None:
    episodes = json.loads((TABLES / "episodes.json").read_text(encoding="utf-8"))
    notes_path = TABLES / "notes.json"
    notes = json.loads(notes_path.read_text(encoding="utf-8")) if notes_path.exists() else {}
    full_texts: dict[str, str] = {}
    try:
        from transcript_store import (
            assert_aligned,
            connect,
            ensure_sqlite_materialized,
            full_text_map,
            repair_episode_indices,
            sqlite_ready,
            write_slim_notes,
        )

        if not ensure_sqlite_materialized() or not sqlite_ready():
            raise FileNotFoundError("transcript sqlite missing or Git LFS pointer")
        conn = connect()
        repair = repair_episode_indices(conn, episodes)
        print(
            "transcript_index_repair "
            f"kept={repair['kept']} orphans_deleted={repair['orphansDeleted']} "
            f"collisions={repair['collisionsResolved']}"
        )
        align = assert_aligned(conn, episodes)
        print(f"transcript_align_ok exact={align['exact']}")
        write_slim_notes(
            conn,
            TABLES / "notes.json",
            TABLES / "notes-meta.json",
            total_episodes=len(episodes),
            preserve_notes=notes,
            episodes=episodes,
        )
        notes = json.loads(notes_path.read_text(encoding="utf-8"))
        full_texts = full_text_map(conn, episodes)
        conn.close()
        print(f"full_transcripts_loaded={len(full_texts)} (aligned)")
    except RuntimeError as exc:
        # Index poison is fatal — tagging with misaligned text contaminates every theme.
        raise SystemExit(f"FATAL transcript alignment: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        print(f"full store unavailable ({exc}); using slim notes only")
    # Guard notes.json the same way (in case we fell back or store was empty).
    poison_notes = 0
    for i, ep in enumerate(episodes):
        note = notes.get(str(i))
        if not isinstance(note, dict):
            continue
        if not _note_matches_episode(note, ep.get("p") or "", ep.get("e") or ""):
            poison_notes += 1
            notes.pop(str(i), None)
    if poison_notes:
        print(f"dropped_poisoned_notes={poison_notes}")
    tagged, weights, doc = tag_all(episodes, notes, full_texts)
    if len(tagged) != len(episodes) or len(weights) != len(episodes):
        raise SystemExit(
            "FATAL theme rebuild produced "
            f"{len(tagged)} tags / {len(weights)} weights for {len(episodes)} episodes"
        )
    (TABLES / "episode-themes.json").write_text(
        json.dumps(tagged, separators=(",", ":")), encoding="utf-8"
    )
    (TABLES / "episode-theme-weights.json").write_text(
        json.dumps(weights, separators=(",", ":")), encoding="utf-8"
    )
    (TABLES / "themes.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    from episode_index_align import write_stamp

    write_stamp(
        TABLES,
        episodes,
        extra={
            "themesNeedRebuild": False,
            "themeCount": doc["meta"]["themeCount"],
            "episodesWithTheme": doc["meta"]["episodesWithTheme"],
        },
    )
    print(
        f"themes={doc['meta']['themeCount']} "
        f"tagged={doc['meta']['episodesWithTheme']}/{doc['meta']['totalEpisodes']}"
    )
    for row in doc["themes"][:40]:
        print(
            f"  {row['count']:5d}  {row.get('hours', 0):8.1f}h  "
            f"{row['name']}  [{row['kind']}]"
        )
    print("  …")
    for row in doc["themes"][40:]:
        print(
            f"  {row['count']:5d}  {row.get('hours', 0):8.1f}h  "
            f"{row['name']}  [{row['kind']}]"
        )


if __name__ == "__main__":
    main()
