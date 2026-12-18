# -*- coding: utf-8 -*-
"""
modelos.py

Os modelos de linguagem usados pela caminhada eleitoral, carregados UMA vez
e compartilhados pelas threads (cada modelo tem a sua trava: uma thread por
vez usa cada modelo; as inferências são curtas).

Carregamento preguiçoso: um modelo só é carregado na primeira vez que algum
critério precisa dele, e fica na memória até o fim. Tudo vem do cache do
Hugging Face (rode download_models.py antes).

Todos os modelos de classificação são em INGLÊS: o texto em português é
traduzido antes (traduzir), com o opus-mt (Marian, ~77M parâmetros: rápido
no processador). Vídeos sem transcrição no YouTube são transcritos com o
Whisper (transcrever).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Dict, List

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")     # roda no processador; evita o aviso do driver da NVIDIA
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

import warnings
warnings.filterwarnings("ignore")                     # avisos de bibliotecas (não são erros)

import torch
from transformers import (AutoModel, AutoModelForSequenceClassification, AutoTokenizer,
                          MarianMTModel, MarianTokenizer, pipeline)

TRADUTOR = "Helsinki-NLP/opus-mt-ROMANCE-en"
TRADUTOR_LOTE = 16                         # frases traduzidas juntas
TRADUTOR_MAX_NOVOS = 200                   # teto de tokens gerados por frase
# Whisper (faster-whisper, int8 no processador): "tiny", "base", "small", "medium"...
# Maior = melhor e mais lento
WHISPER = "small"
WHISPER_REPO = f"Systran/faster-whisper-{WHISPER}"
ZERO_SHOT = "MoritzLaurer/deberta-v3-base-zeroshot-v2.0"
EMOCAO = "j-hartmann/emotion-english-distilroberta-base"
ODIO = "facebook/roberta-hate-speech-dynabench-r4-target"
MFORMER = "joshnguyen/mformer-{}"          # care, fairness, loyalty, authority, sanctity
# Critério 3: linguagem ofensiva (TweetEval, 2 classes: não ofensivo / ofensivo)
OFENSIVO = "cardiffnlp/twitter-roberta-base-offensive"
# Critério 4: discurso de ódio por tipo de preconceito (sexism, racism, disability,
# sexual_orientation, religion, origin, not_hate); uma classe por frase
PRECONCEITO = "cardiffnlp/twitter-roberta-base-hate-multiclass-latest"
# Se o modelo só disser LABEL_0, LABEL_1...: a ordem das classes no cartão do modelo
_ROTULOS_PADRAO = {OFENSIVO: ["non-offensive", "offensive"],
                   PRECONCEITO: ["sexism", "racism", "disability", "sexual_orientation",
                                 "religion", "origin", "not_hate"]}
CLASSIFICADOR_LOTE = 16                    # frases classificadas juntas
# Projeto temas, linguagem ofensiva por tipo (Detoxify "unbiased"; multi-rótulo: sigmoide).
# As 9 saídas de "menção a identidade" (male, female, black...) não entram no vetor
TOXICO = "unitary/unbiased-toxic-roberta"
# Embeddings de títulos (projeto clusters): MiniLM de sentence-transformers, média dos
# tokens normalizada (cosseno = produto interno); ~90 MB, rápido na CPU
EMBEDDING = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_LOTE = 32
TOXICO_ROTULOS = ["toxicity", "severe_toxicity", "obscene", "identity_attack", "insult",
                  "threat", "sexual_explicit"]

ZS_TEMPLATE = "This text is about {}."
MAX_TOKENS = 512

torch.set_grad_enabled(False)
# Metade dos núcleos para os modelos; o resto fica para os Chromes (vídeo a 2x etc.)
N_THREADS = max(2, (os.cpu_count() or 4) // 2)
torch.set_num_threads(N_THREADS)
# UMA inferência por vez no programa inteiro (o Avaliador do prefetch_eleicoes
# já garante isso; a trava cobre qualquer outra chamada): duas ao mesmo tempo
# disputariam os mesmos núcleos e as duas ficariam bem mais lentas
_INFERENCIA = threading.Lock()
try:
    from transformers.utils import logging as _hf_logging
    _hf_logging.set_verbosity_error()
    _hf_logging.disable_progress_bar()
except Exception:
    pass

# Quem chama pode trocar por uma função que mostra no terminal (a caminhada usa `tela`)
avisar = print

import memoria                                        # noqa: E402

# Um modelo carrega por vez no programa inteiro: carregar é o pico de memória
_CARGA_UMA_POR_VEZ = threading.Lock()

_trava_dict = threading.Lock()
_carga: Dict[str, threading.Lock] = {}     # uma trava de CARREGAMENTO por modelo
_modelos: Dict[str, object] = {}
_travas: Dict[str, threading.Lock] = {}    # uma trava de USO por modelo


def _obter(nome: str, carregar):
    """
    Carrega (uma vez) e devolve (modelo, trava do modelo). Cada modelo tem a
    sua trava de carregamento: baixar/carregar um modelo não bloqueia quem
    está usando ou carregando outro.
    """
    if nome not in _modelos:
        with _trava_dict:
            trava_carga = _carga.setdefault(nome, threading.Lock())
        with trava_carga, _CARGA_UMA_POR_VEZ:
            if nome not in _modelos:
                with memoria.reservar("carregar_modelo"):   # espera ter memória (memoria.py)
                    t0 = time.time()
                    print(f"[modelos] Carregando {nome}...")
                    modelo = carregar()
                _travas[nome] = threading.Lock()
                _modelos[nome] = modelo
                print(f"[modelos] {nome} pronto em {time.time() - t0:.0f}s.")
    return _modelos[nome], _travas[nome]


def _carregar(classe, repo, **kwargs):
    """
    Carrega do cache local SEM consultar a internet (mais rápido e funciona
    mesmo com a conexão caída); só baixa se o modelo ainda não estiver no cache.
    """
    try:
        return classe.from_pretrained(repo, local_files_only=True, **kwargs)
    except Exception:
        avisar(f"Baixando o modelo {repo} (não estava no cache; pode demorar com internet lenta)...")
        return classe.from_pretrained(repo, **kwargs)


def _classificador(repo):
    tok = _carregar(AutoTokenizer, repo)
    m = _carregar(AutoModelForSequenceClassification, repo).eval()
    return tok, m


def _embedder():
    return _carregar(AutoTokenizer, EMBEDDING), _carregar(AutoModel, EMBEDDING).eval()


def embeddings(textos: List[str]) -> List[List[float]]:
    """Embedding (MiniLM, normalizado) de cada texto (títulos), na mesma ordem."""
    if not textos:
        return []
    (tok, m), trava = _obter(EMBEDDING, _embedder)
    saida: List[List[float]] = []
    with trava, _INFERENCIA, torch.no_grad():
        for i in range(0, len(textos), EMBEDDING_LOTE):
            enc = tok(textos[i:i + EMBEDDING_LOTE], padding=True, truncation=True, max_length=128,
                      return_tensors="pt")
            h = m(**enc).last_hidden_state
            mascara = enc["attention_mask"].unsqueeze(-1).float()
            v = (h * mascara).sum(1) / mascara.sum(1).clamp(min=1e-9)
            saida += torch.nn.functional.normalize(v, dim=1).tolist()
    return saida


def _probs(repo: str, texto: str) -> Dict[str, float]:
    """Probabilidade (softmax) de cada rótulo do classificador `repo`."""
    (tok, m), trava = _obter(repo, lambda: _classificador(repo))
    with trava, _INFERENCIA:
        enc = tok(texto, truncation=True, max_length=MAX_TOKENS, return_tensors="pt")
        p = torch.softmax(m(**enc).logits, dim=-1)[0].tolist()
    return {m.config.id2label[i]: v for i, v in enumerate(p)}


# ---------------------------------------------------------------------------
# Tradução pt -> en
# ---------------------------------------------------------------------------

_FRASES = re.compile(r"(?<=[.!?…])\s+")
MAX_CHARS_POR_PEDACO = 400


def _pedacos(texto: str) -> List[str]:
    """Divide em pedaços de até ~400 caracteres, respeitando frases quando dá."""
    pedacos, atual = [], ""
    for frase in _FRASES.split(" ".join(texto.split())):
        while len(frase) > MAX_CHARS_POR_PEDACO:          # transcrição sem pontuação
            corte = frase.rfind(" ", 0, MAX_CHARS_POR_PEDACO)
            corte = corte if corte > 0 else MAX_CHARS_POR_PEDACO
            if atual:
                pedacos.append(atual)
                atual = ""
            pedacos.append(frase[:corte])
            frase = frase[corte:].strip()
        if len(atual) + len(frase) + 1 > MAX_CHARS_POR_PEDACO and atual:
            pedacos.append(atual)
            atual = frase
        else:
            atual = f"{atual} {frase}".strip()
    if atual:
        pedacos.append(atual)
    return pedacos


def _tradutor():
    return _carregar(MarianTokenizer, TRADUTOR), _carregar(MarianMTModel, TRADUTOR).eval()


def _traduzir_lote(textos: List[str]) -> List[str]:
    """
    Traduz cada texto separadamente, em lotes de TRADUTOR_LOTE, com busca
    gulosa. Os textos são ordenados por tamanho antes (frases parecidas no
    mesmo lote: menos enchimento e ninguém esperando uma frase muito mais
    longa) e a saída volta na ordem original.
    """
    (tok, m), trava = _obter(TRADUTOR, _tradutor)
    tamanhos = [len(tok(t, add_special_tokens=False)["input_ids"]) for t in textos]
    ordem = sorted(range(len(textos)), key=lambda i: tamanhos[i])
    saida: List[str] = [""] * len(textos)
    with trava, _INFERENCIA:
        for i in range(0, len(ordem), TRADUTOR_LOTE):
            lote = ordem[i:i + TRADUTOR_LOTE]
            enc = tok([textos[j] for j in lote], return_tensors="pt", padding=True,
                      truncation=True, max_length=MAX_TOKENS)
            # A tradução tem mais ou menos o tamanho do original: o teto acompanha a
            # frase mais longa do lote
            max_novos = min(TRADUTOR_MAX_NOVOS, 2 * max(tamanhos[j] for j in lote) + 16)
            # busca gulosa (num_beams=1): ~2x mais rápida, qualidade suficiente para classificar
            gerado = m.generate(**enc, num_beams=1, max_new_tokens=max_novos)
            for j, t in zip(lote, tok.batch_decode(gerado, skip_special_tokens=True)):
                saida[j] = t.strip()
    return saida


def traduzir(texto: str) -> str:
    """Traduz do português (ou outra língua) para o inglês."""
    if not texto.strip():
        return ""
    return " ".join(_traduzir_lote(_pedacos(texto)))


def traduzir_segmentos(segmentos: List[str]) -> List[str]:
    """
    Traduz cada segmento SEPARADAMENTE (já cortados por texto_traducao.segmentos:
    título, cada comentário, frases da transcrição).
    """
    segmentos = [s for s in segmentos if s.strip()]
    return _traduzir_lote(segmentos) if segmentos else []


# ---------------------------------------------------------------------------
# Transcrição (Whisper), para vídeos sem transcrição no YouTube
# ---------------------------------------------------------------------------

def _whisper():
    from faster_whisper import WhisperModel
    try:
        return WhisperModel(WHISPER, device="cpu", compute_type="int8", cpu_threads=N_THREADS,
                            local_files_only=True)
    except Exception:
        avisar(f"Baixando o modelo {WHISPER_REPO} (não estava no cache)...")
        return WhisperModel(WHISPER, device="cpu", compute_type="int8", cpu_threads=N_THREADS)


def transcrever(caminho_audio: str, trechos_audio=None):
    """
    Transcreve o áudio (língua detectada sozinha). Devolve (trechos, língua),
    trechos no formato do cache de transcripts.py: [{"text", "start", "duration"}].
    Com trechos_audio ([[início, fim], ...] em segundos), só esses pedaços do
    áudio são transcritos (os tempos continuam os do vídeo inteiro).
    """
    m, trava = _obter(WHISPER_REPO, _whisper)
    if trechos_audio and shutil.which("ffmpeg"):
        return _transcrever_recortes(m, trava, caminho_audio, trechos_audio)
    clips = [t for par in trechos_audio for t in par] if trechos_audio else "0"
    trechos = []
    with trava, _INFERENCIA:
        segs, info = m.transcribe(caminho_audio, beam_size=1, clip_timestamps=clips)
        for seg in segs:                       # gerador: o áudio é decodificado aos poucos
            _conferir_memoria()
            if seg.text.strip():
                trechos.append({"text": seg.text.strip(), "start": round(seg.start, 2),
                                "duration": round(seg.end - seg.start, 2)})
    return trechos, info.language


def _conferir_memoria() -> None:
    """Para o Whisper no meio se a memória livre ficou perigosamente baixa."""
    if memoria.em_perigo():
        raise memoria.MemoriaBaixa(f"a memória livre caiu para {memoria.livre_mb():.0f} MB "
                                   f"durante o Whisper")


def _transcrever_arquivo(m, caminho: str, inicio: float, trechos: List, idioma):
    """Transcreve um arquivo de áudio curto; os tempos somam `inicio` (tempo do vídeo)."""
    segs, info = m.transcribe(caminho, beam_size=1)
    for seg in segs:
        _conferir_memoria()
        if seg.text.strip():
            trechos.append({"text": seg.text.strip(), "start": round(inicio + seg.start, 2),
                            "duration": round(seg.end - seg.start, 2)})
    return idioma or info.language


def _transcrever_recortes(m, trava, caminho_audio: str, trechos_audio):
    """
    Com ffmpeg: recorta CADA pedaço do áudio num wav pequeno (16 kHz, mono) e
    transcreve só ele. Sem isso, o Whisper decodificaria o áudio INTEIRO na
    memória (horas de áudio de uma live) para usar 3 minutos.
    """
    trechos, idioma = [], None
    with trava, _INFERENCIA:
        for ini, fim in trechos_audio:
            wav = f"{caminho_audio}.{int(ini)}.wav"
            try:
                subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(ini),
                                "-t", str(max(fim - ini, 1)), "-i", caminho_audio,
                                "-ac", "1", "-ar", "16000", wav],
                               check=True, timeout=300, capture_output=True)
                idioma = _transcrever_arquivo(m, wav, ini, trechos, idioma)
            except memoria.MemoriaBaixa:
                raise
            except Exception as e:
                print(f"[modelos] Whisper: falha no trecho {ini:.0f}s de {caminho_audio} "
                      f"({type(e).__name__}).")
            finally:
                if os.path.exists(wav):
                    os.remove(wav)
    return trechos, idioma


def transcrever_pedacos(pedacos):
    """
    Transcreve pedaços de áudio JÁ cortados (baixados só com os minutos usados):
    [(início no vídeo em segundos, caminho)]. Devolve (trechos, língua), com os
    tempos no tempo do vídeo.
    """
    m, trava = _obter(WHISPER_REPO, _whisper)
    trechos, idioma = [], None
    with trava, _INFERENCIA:
        for inicio, caminho in pedacos:
            try:
                idioma = _transcrever_arquivo(m, caminho, inicio, trechos, idioma)
            except memoria.MemoriaBaixa:
                raise
            except Exception as e:
                print(f"[modelos] Whisper: falha no pedaço {inicio:.0f}s ({type(e).__name__}).")
    return trechos, idioma


# ---------------------------------------------------------------------------
# Classificadores (texto já em inglês)
# ---------------------------------------------------------------------------

def zero_shot(texto: str, rotulos: List[str]) -> Dict[str, float]:
    """Probabilidade de cada rótulo, independentes entre si (multi-rótulo)."""
    clf, trava = _obter(ZERO_SHOT, lambda: pipeline(
        "zero-shot-classification", model=_carregar(AutoModelForSequenceClassification, ZERO_SHOT),
        tokenizer=_carregar(AutoTokenizer, ZERO_SHOT)))
    with trava, _INFERENCIA:
        r = clf(texto, candidate_labels=rotulos, hypothesis_template=ZS_TEMPLATE,
                multi_label=True)
    return dict(zip(r["labels"], r["scores"]))


def _rotulos(repo: str, m) -> List[str]:
    """Nome de cada classe do modelo, na ordem das saídas."""
    nomes = [m.config.id2label[i] for i in range(m.config.num_labels)]
    if all(re.fullmatch(r"LABEL_\d+", n) for n in nomes) and repo in _ROTULOS_PADRAO:
        nomes = _ROTULOS_PADRAO[repo]
    return [n.lower() for n in nomes]


def _neutro(rotulo: str) -> bool:
    """Classe "nada encontrado" (non-offensive, not_hate...)."""
    return bool(re.match(r"(non|not|no)[-_ ]", rotulo))


_rotulos_mostrados: set = set()


def _probs_lote(repo: str, textos: List[str], sigmoide: bool = False) -> List[Dict[str, float]]:
    """
    Probabilidade de cada classe, para vários textos de uma vez: softmax (uma
    classe por texto) ou, com sigmoide=True, cada rótulo independente (multi-rótulo).
    """
    (tok, m), trava = _obter(repo, lambda: _classificador(repo))
    nomes = _rotulos(repo, m)
    if repo not in _rotulos_mostrados:
        _rotulos_mostrados.add(repo)
        print(f"[modelos] Classes de {repo}: {', '.join(nomes)}")
    saida = []
    with trava, _INFERENCIA:
        for i in range(0, len(textos), CLASSIFICADOR_LOTE):
            enc = tok(textos[i:i + CLASSIFICADOR_LOTE], truncation=True, max_length=MAX_TOKENS,
                      padding=True, return_tensors="pt")
            logits = m(**enc).logits
            probs = torch.sigmoid(logits) if sigmoide else torch.softmax(logits, dim=-1)
            for linha in probs.tolist():
                saida.append(dict(zip(nomes, linha)))
    return saida


def ofensivo_lote(textos: List[str]) -> List[float]:
    """Probabilidade de cada texto ser ofensivo (critério 3)."""
    return [sum(v for k, v in p.items() if "offens" in k and not _neutro(k))
            for p in _probs_lote(OFENSIVO, textos)]


def preconceito_lote(textos: List[str]) -> List[Dict[str, float]]:
    """Para cada texto: a probabilidade de cada classe, inclusive a neutra (critério 4)."""
    return _probs_lote(PRECONCEITO, textos)


def toxico_lote(textos: List[str]) -> List[Dict[str, float]]:
    """Para cada texto: a probabilidade de cada rótulo de TOXICO_ROTULOS (independentes)."""
    saida = _probs_lote(TOXICO, textos, sigmoide=True)
    faltam = [r for r in TOXICO_ROTULOS if saida and r not in saida[0]]
    if faltam:
        raise ValueError(f"{TOXICO} não tem os rótulos {faltam}; tem {sorted(saida[0])}")
    return [{r: p[r] for r in TOXICO_ROTULOS} for p in saida]


def emocoes_lote(textos: List[str]) -> List[Dict[str, float]]:
    """Para cada texto: anger, disgust, fear, joy, neutral, sadness, surprise (somam 1)."""
    return _probs_lote(EMOCAO, textos)


def odio(texto: str) -> float:
    """Probabilidade de discurso de ódio (rótulo 'hate' do modelo do Dynabench)."""
    p = _probs(ODIO, texto)
    return p.get("hate", p.get("LABEL_1", 0.0))


def emocoes(texto: str) -> Dict[str, float]:
    """anger, disgust, fear, joy, neutral, sadness, surprise (somam 1)."""
    return _probs(EMOCAO, texto)


def mformer(texto: str, fundamento: str) -> float:
    """Probabilidade de o texto envolver o fundamento (care, fairness, loyalty, authority, sanctity)."""
    p = list(_probs(MFORMER.format(fundamento), texto).values())
    return p[1] if len(p) > 1 else p[0]          # classe 1 = fundamento presente


# ---------------------------------------------------------------------------
# Pré-carregamento
# ---------------------------------------------------------------------------

def preparar(chaves) -> None:
    """
    Carrega de antemão os modelos indicados ("traducao", "whisper", "zeroshot", "odio",
    "emocao", "ofensivo", "preconceito", "mformer-<fundamento>"), para nenhuma caminhada ficar esperando
    um carregamento no meio de um round.
    """
    acoes = {
        "traducao": lambda: _obter(TRADUTOR, _tradutor),
        "whisper": lambda: _obter(WHISPER_REPO, _whisper),
        "zeroshot": lambda: zero_shot("teste", ["teste"]),
        "odio": lambda: _obter(ODIO, lambda: _classificador(ODIO)),
        "emocao": lambda: _obter(EMOCAO, lambda: _classificador(EMOCAO)),
        "ofensivo": lambda: _obter(OFENSIVO, lambda: _classificador(OFENSIVO)),
        "preconceito": lambda: _obter(PRECONCEITO, lambda: _classificador(PRECONCEITO)),
        "toxico": lambda: _obter(TOXICO, lambda: _classificador(TOXICO)),
        "embedding": lambda: _obter(EMBEDDING, _embedder),
    }
    for chave in chaves:
        if chave.startswith("mformer-"):
            repo = MFORMER.format(chave.split("-", 1)[1])
            _obter(repo, lambda repo=repo: _classificador(repo))
        else:
            acoes[chave]()


def _repos(chaves) -> set:
    nomes = {"traducao": TRADUTOR, "whisper": WHISPER_REPO, "zeroshot": ZERO_SHOT,
             "odio": ODIO, "emocao": EMOCAO, "ofensivo": OFENSIVO, "preconceito": PRECONCEITO,
             "toxico": TOXICO, "embedding": EMBEDDING}
    return {MFORMER.format(k.split("-", 1)[1]) if k.startswith("mformer-") else nomes[k]
            for k in chaves}


def manter(chaves) -> None:
    """
    Tira da memória os modelos que nenhuma caminhada ativa usa (ex.: os do
    critério que acabou de terminar). Libera RAM; se precisar de novo, recarrega.
    """
    import gc
    necessarios = _repos(chaves)
    for nome in list(_modelos):
        if nome not in necessarios:
            with _INFERENCIA:
                _modelos.pop(nome, None)
                _travas.pop(nome, None)
            print(f"[modelos] {nome} liberado da memória.")
    gc.collect()