# -*- coding: utf-8 -*-
"""
mfd_pole_words.py

Palavras-polo (seed words) para construir os eixos semânticos via SemAxis,
uma por fundação moral (virtude vs. vício) — extraídas diretamente do
Moral Foundations Dictionary original (Graham, Haidt & Nosek, 2009),
arquivo `moral foundations dictionary.dic`, via o mirror público
medianeuroscience/emfdscore no GitHub
(emfdscore/dictionaries/mft_original.dic).

As 10 primeiras palavras de cada categoria relevante foram extraídas na
ordem em que aparecem no arquivo original (categorias 05/06 = loyalty
virtue/vice, 07/08 = authority virtue/vice, 09/10 = sanctity virtue/vice
— "sanctity" é o nome usado no MFD para a fundação de pureza).

O MFD original usa radicais no formato LIWC (ex: `loyal*` casa com
"loyal", "loyalty", "loyally" etc. por prefixo). Como precisamos de
palavras completas para buscar no vocabulário de embeddings, cada radical
foi convertido para uma forma de palavra plena e plausível — o radical
original está comentado ao lado de cada entrada.

AVISOS METODOLÓGICOS (vale documentar se isso for usado no texto do PIBIC):
- authority.vice e loyalty.vice saíram quase idênticos nas 10 primeiras
  palavras (betray, treason, traitor, treachery, disloyal, apostasy...),
  porque no MFD original várias palavras carregam códigos de múltiplas
  categorias e essas entradas compartilhadas aparecem cedo no arquivo.
  Isso deixa os eixos de authority e loyalty no polo vício bem
  parecidos entre si.
- purity.vice tem redundância: exploit/exploits/exploited/exploiting são
  a mesma palavra em formas diferentes, ocupando posições do polo com
  vetores quase idênticos.
- "preserve" aparece tanto em authority.virtue quanto em purity.virtue —
  esperado, já que o MFD permite uma palavra pertencer a mais de uma
  fundação.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
LOYALTY_VIRTUE = [
    "segregation",  # segregat*
    "together",
    "nation",       # nation*
    "homeland",     # homeland*
    "family",
    "families",
    "familial",
    "group",
    "loyal",        # loyal*
    "patriot",      # patriot*
]
LOYALTY_VICE = [
    "abandon",      # abandon*
    "foreign",      # foreign*
    "enemy",        # enem*
    "betray",       # betray*
    "treason",      # treason*
    "traitor",      # traitor*
    "treachery",    # treacher*
    "disloyal",     # disloyal*
    "individual",   # individual*
    "apostasy",
]

AUTHORITY_VIRTUE = [
    "preserve",
    "loyal",        # loyal*
    "obey",         # obey*
    "obedience",    # obedien*
    "duty",
    "law",
    "lawful",       # lawful*
    "legal",        # legal*
    "dutiful",      # duti*
    "honor",        # honor*
]
AUTHORITY_VICE = [
    "betray",       # betray*
    "treason",      # treason*
    "traitor",      # traitor*
    "treachery",    # treacher*
    "disloyal",     # disloyal*
    "apostasy",
    "apostate",
    "deserted",
    "deserter",     # deserter*
    "deserting",
]

PURITY_VIRTUE = [
    "preserve",
    "piety",
    "pious",
    "purity",
    "pure",         # pure*
    "clean",        # clean*
    "sterile",      # steril*
    "sacred",       # sacred*
    "chastity",     # chast*
    "holy",
]
PURITY_VICE = [
    "ruin",         # ruin*
    "exploit",
    "exploits",
    "exploited",
    "exploiting",
    "apostasy",
    "apostate",
    "heretic",      # heretic*
    "disgust",      # disgust*
    "depraved",     # deprav*
]

# Agrupado para facilitar iteração — o main da walk vai calcular o vetor
# de score (loyalty, authority, purity) e comparar com o alvo desejado.
MORAL_AXES = {
    "loyalty": (LOYALTY_VIRTUE, LOYALTY_VICE),
    "authority": (AUTHORITY_VIRTUE, AUTHORITY_VICE),
    "purity": (PURITY_VIRTUE, PURITY_VICE),
}