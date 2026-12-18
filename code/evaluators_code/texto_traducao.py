# -*- coding: utf-8 -*-
"""
texto_traducao.py

Prepara o texto em português antes de traduzir (usa glossario.py) e cuida do
cache de traduções (traducoes/<id>.json), agora com VERSÕES:

  {"video_id": ..., "partes_pt": [texto ORIGINAL, com emojis],
   "versoes": {"<versão>": {"limpo": [texto que foi traduzido],
                            "partes_en": [tradução],
                            "eleicao": {"elections|Lula|Bolsonaro": prob}}}}

A versão é uma impressão digital da limpeza + glossário: mudou o glossário,
muda a versão, e o vídeo é retraduzido na próxima vez que for avaliado. As
versões antigas ficam no arquivo (dá para saber o que cada caminhada leu).
O formato antigo (sem "versoes") é lido como a versão "v0".

traducoes/versoes.json registra quando cada versão começou a ser usada e o
glossário de cada uma.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import hashlib
import json
import os
import re
import threading
from datetime import datetime
from typing import Dict, List

import glossario

TRADUCOES_DIR = "traducoes"
VERSOES_PATH = os.path.join(TRADUCOES_DIR, "versoes.json")
LIMPEZA_VERSAO = 4           # suba se mudar o código de limpeza/segmentação abaixo
# 1: partes traduzidas em pedaços de até 400 caracteres
# 2: segmentação "A" (comparar_traducoes.py): título e cada comentário traduzidos
#    SEPARADOS; transcrição frase a frase, frases longas em até 200 caracteres
# 3: mesma segmentação de 2, tradutor trocado (Marian opus-mt -> GemmaX2-28-2B)
# 4: de volta ao opus-mt (mais rápido), frases traduzidas em lotes ordenados por tamanho
MAX_CHARS_SEGMENTO = 200
DESCRICOES = {
    1: "sem emojis, pontuação reduzida, glossário; pedaços de até 400 caracteres; "
       "pesos pelas palavras em português (limpo)",
    2: "sem emojis, pontuação reduzida, glossário; segmentação A: título e cada comentário "
       "separados, transcrição frase a frase (até 200 caracteres); busca gulosa; "
       "pesos pelas palavras em português (limpo)",
    3: "como 2, traduzido pelo GemmaX2-28-2B-v0.1 (busca gulosa) em vez do opus-mt-ROMANCE-en",
    4: "como 2 (opus-mt-ROMANCE-en, busca gulosa); só as frases usadas nas notas, cada uma "
       "traduzida uma vez, em lotes de até 16 ordenados por tamanho",
}

_EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"      # emojis, bandeiras (indicadores regionais), símbolos
    "\U00002600-\U000027BF"      # símbolos diversos e dingbats (☀ ✅ ❤)
    "\U00002B00-\U00002BFF"      # setas e estrelas (⭐)
    "\U00002190-\U000021FF\U00002300-\U000023FF\U000025A0-\U000025FF"
    "\U0000FE00-\U0000FE0F"      # seletores de variação (o "️" que sobra)
    "\U0000200D\U000020E3"       # junção de emojis, tecla (1️⃣)
    "\U000E0020-\U000E007F"      # marcas de bandeiras regionais
    "]+")
_PONTUACAO = re.compile(r"([!?.…;,])(?:\s*[!?.…;,])+")


def _compilar(dicionario: Dict[str, str]):
    """
    Uma única expressão com todas as chaves, trocadas numa passada só (o texto
    que entra pela troca não é trocado de novo: "bolsominions" vira
    "brainless Bolsonaro minions" e o "minions" de dentro não é retrocado).
    Mais longas primeiro; chaves em MAIÚSCULAS (siglas) só casam em maiúsculas.
    """
    exatas = {k: v for k, v in dicionario.items() if k.isupper()}
    sem_caixa = {k.lower(): v for k, v in dicionario.items() if not k.isupper()}
    alternativas = [(re.escape(k) if k.isupper() else f"(?i:{re.escape(k)})")
                    for k in sorted(dicionario, key=len, reverse=True)]
    padrao = re.compile(rf"(?<!\w)(?:{'|'.join(alternativas)})(?!\w)")

    def troca(m):
        t = m.group(0)
        return exatas.get(t) or sem_caixa.get(t.lower(), t)
    return padrao, troca


_PADROES = [(re.compile(p), r) for p, r in glossario.PADROES]
_TERMOS = _compilar({**glossario.TERMOS, **glossario.OFENSAS})   # ofensas ganham em empate

VERSAO = "v{}-{}".format(LIMPEZA_VERSAO, hashlib.sha1(json.dumps(
    [glossario.PADROES, glossario.TERMOS, glossario.OFENSAS], ensure_ascii=False,
    sort_keys=True).encode("utf-8")).hexdigest()[:8])


def _pontuacao(texto: str) -> str:
    texto = re.sub(r"\s+([!?.…;,])", r"\1", texto)      # "Título ." -> "Título."
    texto = _PONTUACAO.sub(r"\1", texto)
    return " ".join(texto.split())


def limpar(texto: str) -> str:
    """O que o tradutor lê: sem emojis, pontuação repetida reduzida, glossário aplicado."""
    texto = _EMOJI.sub(" ", texto)
    for padrao, troca in _PADROES:
        texto = padrao.sub(troca, texto)
    texto = _TERMOS[0].sub(_TERMOS[1], texto)
    texto = _pontuacao(texto)
    return texto.strip(" .,;")


def limpar_saida(ingles: str) -> str:
    """Rede de segurança: se o tradutor ainda repetir pontuação (". . . ."), reduz."""
    return _pontuacao(ingles)


# ---------------------------------------------------------------------------
# Segmentação (versão 2, "A")
# ---------------------------------------------------------------------------

_FRASES = re.compile(r"(?<=[.!?…])\s+")


def frases(texto: str) -> List[str]:
    """Frase a frase; frases longas (transcrição sem pontuação) em até 200 caracteres."""
    out = []
    for frase in _FRASES.split(" ".join(texto.split())):
        while len(frase) > MAX_CHARS_SEGMENTO:
            corte = frase.rfind(" ", 0, MAX_CHARS_SEGMENTO)
            corte = corte if corte > 0 else MAX_CHARS_SEGMENTO
            out.append(frase[:corte])
            frase = frase[corte:].strip()
        if frase:
            out.append(frase)
    return out


def cortar_palavras(textos: List[str], limite: int) -> List[str]:
    """Mantém os textos em ordem até somar `limite` palavras."""
    out, resta = [], limite
    for t in textos:
        p = t.split()
        if not p or resta <= 0:
            continue
        out.append(" ".join(p[:resta]))
        resta -= len(p[:resta])
    return out


def segmentos(itens: List[str]) -> List[str]:
    """
    O que vai para o tradutor, pedaço por pedaço: cada item (o título, cada
    comentário, ou um minuto de transcrição) é limpo e dividido em frases.
    """
    segs = []
    for t in itens:
        segs += frases(limpar(t))
    return [s for s in segs if s.strip(" .,;")]


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def ler_cache(vid: str) -> Dict:
    path = os.path.join(TRADUCOES_DIR, f"{vid}.json")
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if "versoes" not in d:                                   # formato antigo
        d = {"video_id": d.get("video_id", vid), "partes_pt": d.get("partes_pt"),
             "versoes": {"v0": {"limpo": d.get("partes_pt"), "partes_en": d.get("partes_en"),
                                "eleicao": d.get("eleicao", {})}} if d.get("partes_en") else {}}
    return d


def salvar_cache(vid: str, dados: Dict) -> None:
    os.makedirs(TRADUCOES_DIR, exist_ok=True)
    path = os.path.join(TRADUCOES_DIR, f"{vid}.json")
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def ler_versoes() -> Dict[str, Dict]:
    try:
        with open(VERSOES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def registrar_versao() -> None:
    """Anota quando a versão atual começou a ser usada (só na primeira vez)."""
    versoes = ler_versoes()
    mudou = False
    if "v0" not in versoes:
        versoes["v0"] = {"inicio": "", "descricao": "tradução direta, sem limpeza nem glossário; "
                                                   "pesos pelas palavras em inglês"}
        mudou = True
    if VERSAO not in versoes:
        versoes[VERSAO] = {"inicio": datetime.now().isoformat(timespec="seconds"),
                           "descricao": DESCRICOES.get(LIMPEZA_VERSAO, ""),
                           "padroes": glossario.PADROES, "termos": glossario.TERMOS,
                           "ofensas": glossario.OFENSAS}
        mudou = True
    if mudou:
        os.makedirs(TRADUCOES_DIR, exist_ok=True)
        with open(VERSOES_PATH, "w", encoding="utf-8") as f:
            json.dump(versoes, f, ensure_ascii=False, indent=1)


def versao_em(timestamp: str) -> str:
    """Versão em uso num momento (a mais recente que já tinha começado)."""
    versoes = ler_versoes() or {"v0": {"inicio": ""}}
    validas = [(d.get("inicio") or "", v) for v, d in versoes.items()
               if (d.get("inicio") or "") <= (timestamp or "")]
    return max(validas)[1] if validas else "v0"


def pesos(versao: str, dados_versao: Dict) -> List[int]:
    """v0 ponderava pelas palavras em inglês; as novas, pelo português limpo."""
    textos = dados_versao["partes_en"] if versao == "v0" else dados_versao["limpo"]
    return [len(t.split()) for t in textos]