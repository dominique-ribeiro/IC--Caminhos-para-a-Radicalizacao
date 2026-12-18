# -*- coding: utf-8 -*-
"""
language_filter.py

Decide o idioma de um vídeo a partir de dois sinais independentes:

1. Idioma declarado na API (snippet.defaultAudioLanguage ou
   snippet.defaultLanguage) — diz o idioma do ÁUDIO, que é o que importa
   para a transcrição. Mas é preenchido pelo próprio canal e às vezes
   está errado ou ausente.
2. Idioma do TEXTO (título + começo da descrição originais, vindos da API),
   detectado com o lingua. É o texto que o FrameAxis pontua.

Regra de aceitação (conservadora): o vídeo passa se NENHUM sinal
contradiz os idiomas aceitos e PELO MENOS UM confirma. Sinal ausente
(API sem idioma, texto curto/ambíguo demais) é neutro.

    API     texto    -> decisão
    en      en       -> aceita
    en      ?        -> aceita
    ?       en       -> aceita
    en      pt       -> rejeita (canal declarou errado, texto em pt)
    pt      en       -> rejeita (título em inglês, áudio em pt)
    ?       ?        -> rejeita (a menos que accept_unknown=True)

Por que o título vem da API e não da barra lateral: com a conta em inglês,
o YouTube pode mostrar títulos TRADUZIDOS automaticamente na página; a API
(sem parâmetro hl) devolve o título original.

Dependência: pip install lingua-language-detector
"""

from __future__ import annotations
import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)

import re
from typing import Iterable, Optional, Tuple

from lingua import Language, LanguageDetectorBuilder

# Idiomas que o detector considera. Restringir a lista deixa a detecção
# mais decidida e mais leve; ela só precisa ser ampla o bastante para que
# um vídeo não-inglês tenha "para onde ir" em vez de cair em inglês.
DETECTION_LANGUAGES = [
    Language.ENGLISH, Language.PORTUGUESE, Language.SPANISH, Language.FRENCH,
    Language.GERMAN, Language.ITALIAN, Language.DUTCH, Language.RUSSIAN,
    Language.UKRAINIAN, Language.POLISH, Language.ROMANIAN, Language.GREEK,
    Language.TURKISH, Language.ARABIC, Language.HEBREW, Language.PERSIAN,
    Language.HINDI, Language.URDU, Language.BENGALI, Language.INDONESIAN,
    Language.MALAY, Language.TAGALOG, Language.VIETNAMESE, Language.THAI,
    Language.CHINESE, Language.JAPANESE, Language.KOREAN, Language.SWAHILI,
]

# Distância mínima entre o 1º e o 2º idioma mais prováveis. Abaixo disso
# o texto é ambíguo e o detector devolve "desconhecido".
MIN_RELATIVE_DISTANCE = 0.10

# Quanto da descrição usar. O começo costuma ser escrito pelo autor; o fim
# costuma ser boilerplate ("Follow me on Instagram", links de patrocínio)
# frequentemente em inglês mesmo em canais de outros idiomas.
DESCRIPTION_CHARS = 400

# Códigos que a API usa para "sem idioma" — tratados como ausentes.
_API_NO_LANGUAGE = {"zxx", "und", "mul"}

_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_HANDLE_RE = re.compile(r"[@#]\w+")

_detector = None


def _get_detector():
    """Carrega o detector só uma vez (leva alguns segundos)."""
    global _detector
    if _detector is None:
        _detector = (LanguageDetectorBuilder
                     .from_languages(*DETECTION_LANGUAGES)
                     .with_minimum_relative_distance(MIN_RELATIVE_DISTANCE)
                     .build())
    return _detector


def _clean(text: str) -> str:
    """Tira URLs, @handles e #hashtags, que não carregam idioma."""
    text = _URL_RE.sub(" ", text or "")
    text = _HANDLE_RE.sub(" ", text)
    return " ".join(text.split())


def detect_text_language(title: str, description: str) -> Optional[str]:
    """Código ISO 639-1 ('en', 'pt', ...) do texto, ou None se ambíguo/curto."""
    text = _clean(f"{title or ''}. {(description or '')[:DESCRIPTION_CHARS]}")
    if len(text) < 3:
        return None
    lang = _get_detector().detect_language_of(text)
    if lang is None:
        return None
    return lang.iso_code_639_1.name.lower()


def normalize_api_language(api_lang: Optional[str]) -> Optional[str]:
    """'en-US' -> 'en', 'pt-BR' -> 'pt', 'zxx'/None -> None."""
    if not api_lang:
        return None
    code = api_lang.split("-")[0].split("_")[0].lower()
    if code in _API_NO_LANGUAGE:
        return None
    return code


def decide_language(title: str, description: str, api_lang: Optional[str],
                    accepted: Iterable[str], accept_unknown: bool = False
                    ) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Aplica a regra de aceitação descrita no topo do arquivo.

    Retorna (aceito, idioma_api, idioma_texto), com os idiomas já
    normalizados (None = sinal ausente), para ficarem registrados no log.
    """
    accepted = {a.lower() for a in accepted}
    api = normalize_api_language(api_lang)
    txt = detect_text_language(title, description)

    signals = [s for s in (api, txt) if s is not None]
    if any(s not in accepted for s in signals):
        return False, api, txt
    if signals:
        return True, api, txt
    return accept_unknown, api, txt


if __name__ == "__main__":
    # Teste rápido: python3 language_filter.py
    exemplos = [
        ("Why the West is losing its moral compass | Jordan Peterson", "", "en"),
        ("Como fazer bolo de cenoura fácil e rápido", "Receita da vovó", None),
        ("MrBeast", "", None),
        ("Lula x Bolsonaro: debate completo", "", "pt-BR"),
        ("I Spent 50 Hours Buried Alive", "Subscribe for more!", "en"),
        ("REACT: the funniest moments", "Neste vídeo eu reajo aos momentos mais engraçados", "pt"),
        ("Ben Shapiro DESTROYS college student", "", None),
    ]
    for titulo, desc, api in exemplos:
        ok, a, t = decide_language(titulo, desc, api, ["en"])
        print(f"{'ACEITO ' if ok else 'rejeit.'}  api={a!s:5} texto={t!s:5}  {titulo}")