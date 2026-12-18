# -*- coding: utf-8 -*-
"""
transcripts.py

Transcrições com o tempo de início de cada trecho, guardadas em
transcripts/<video_id>.json (o cache é compartilhado pelo walk moral e pela
referência).

Duas formas de buscar:

1. get_transcript_from_page(driver, video_id)  <- a usada agora
   Com o vídeo aberto no navegador, abre o painel "Show transcript" /
   "Mostrar transcrição" da descrição e lê os trechos. Quem faz o pedido é
   a própria página, como quando uma pessoa abre o painel, então não sofre
   o bloqueio de IP que a youtube-transcript-api sofre.

2. get_transcript(video_id)  <- antiga, via youtube-transcript-api
   Mantida para consulta, mas o YouTube bloqueia o IP depois de poucas
   dezenas de buscas. Não é mais chamada pelo walk moral nem pela referência.

3. Sem transcrição no YouTube: o áudio é baixado (baixar_audio, yt-dlp, sem
   login) e transcrito com o Whisper (modelos.transcrever); o resultado é
   salvo aqui com salvar_whisper (source "whisper").

Formato do cache (igual para todas):
  {"video_id", "available": true, "source": "page" | "api" | "whisper",
   "language_code", "is_generated", "fetched_at",
   "segments": [{"text", "start", "duration"}, ...]}
ou, sem transcrição:
  {"video_id", "available": false, "source", "reason", "fetched_at"}

Os seletores do painel ficam nas constantes abaixo: se o YouTube mudar o
layout, é aí que se ajusta (rode `python3 transcripts.py <video_id>` para
testar; em caso de falha ele salva screenshot e o HTML da página).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import json
import os
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

from selenium.common.exceptions import WebDriverException

TRANSCRIPTS_DIR = "transcripts"
AUDIO_DIR = "audios"            # áudios baixados para o Whisper (apagados depois de transcritos)

# Ordem de preferência na API antiga
LANGUAGES = ("en", "en-US", "en-GB")

# Quanto esperar pelo botão do painel e pelos trechos carregarem
BUTTON_TIMEOUT_SECS = 8
SEGMENTS_TIMEOUT_SECS = 15

# Botão "Show transcript" dentro da descrição
TRANSCRIPT_BUTTON_SELECTORS = [
    "ytd-video-description-transcript-section-renderer button",
    "ytd-video-description-transcript-section-renderer ytd-button-renderer",
]
# Botão "...mais" que expande a descrição (o botão do painel fica dentro dela)
EXPAND_DESCRIPTION_SELECTORS = [
    "#description-inline-expander #expand",
    "ytd-text-inline-expander #expand",
    "tp-yt-paper-button#expand",
]
# Painéis laterais. O da transcrição é o que tem "transcript" no target-id;
# se nenhum tiver, usa os painéis abertos (EXPANDED).
PANEL_TAG = "ytd-engagement-panel-section-list-renderer"
# Um trecho da transcrição (layout antigo e variações mais novas)
SEGMENT_SELECTORS = [
    "ytd-transcript-segment-renderer",
    "transcript-segment-view-model",
    "[class*='TranscriptSegment']:not([class*='TranscriptSegmentList'])",
    "[class*='transcript-segment']",
]
# Dentro do trecho: o tempo e o texto. Se não casarem, o tempo é procurado
# no texto do próprio trecho ("1:05 blá blá").
SEGMENT_TIME_SELECTORS = [".segment-timestamp", "[class*='Timestamp']", "[class*='timestamp']"]
SEGMENT_TEXT_SELECTORS = [".segment-text", "[class*='SegmentText']", "[class*='segment-text']"]
# Nome da faixa ("English (auto-generated)") no rodapé do painel
LANGUAGE_LABEL_SELECTORS = [
    "ytd-transcript-footer-renderer yt-dropdown-menu #label-text",
    "ytd-transcript-footer-renderer yt-dropdown-menu",
]
# Textos que indicam legenda automática, nos idiomas da interface
AUTO_GENERATED_MARKERS = ("auto-generated", "automátic", "automatic")


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _path(video_id: str) -> str:
    return os.path.join(TRANSCRIPTS_DIR, f"{video_id}.json")


def _save(video_id: str, data: Dict) -> None:
    os.makedirs(TRANSCRIPTS_DIR, exist_ok=True)
    tmp = _path(video_id) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(video_id))


# Marcas de tempo que possam ter sobrado no meio do texto ("1:05", "1:02:03")
_TIMESTAMP_ANYWHERE_RE = re.compile(r"(?<![\d:])\d{1,2}(?::\d{2}){1,2}(?![\d:])")


def clean_segment_text(texto: str) -> str:
    """
    Tira marcas de tempo (nn:nn / n:nn:nn) do texto de um trecho e normaliza
    espaços. Aplicado a TODO trecho que sai do cache, inclusive os já salvos,
    então não é preciso baixar as transcrições de novo.
    (Uma fala com horário, "at 3:30", também perde o número — efeito
    desprezível para o FrameAxis, que ignora números.)
    """
    return " ".join(_TIMESTAMP_ANYWHERE_RE.sub(" ", texto or "").split())


def transcript_text(data: Dict) -> str:
    """Transcrição inteira (trechos já limpos) como um texto só."""
    return " ".join(s["text"] for s in data.get("segments", []) if s["text"])


def load_cached(video_id: str) -> Optional[Dict]:
    """
    O registro em cache (disponível ou não), ou None se nunca buscado.
    Os trechos voltam limpos (clean_segment_text); trechos que ficam vazios
    depois da limpeza são descartados.
    """
    if not os.path.isfile(_path(video_id)):
        return None
    with open(_path(video_id), encoding="utf-8") as f:
        data = json.load(f)
    if data.get("segments"):
        limpos = []
        for seg in data["segments"]:
            texto = clean_segment_text(seg.get("text", ""))
            if texto:
                limpos.append(dict(seg, text=texto))
        data["segments"] = limpos
    return data


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Leitura pela página
# ---------------------------------------------------------------------------

_TIMESTAMP_RE = re.compile(r"^\s*(\d+:)?\d{1,2}:\d{2}\s*$")


# O layout novo tem, junto do "0:09", um texto invisível para leitores de tela
# ("9 seconds", "1 minute, 5 seconds", "2 minutos e 3 segundos") que vem
# grudado no começo do trecho. Só é removido se estiver no começo E somar
# exatamente o tempo do trecho, para não apagar uma fala que comece com
# "10 seconds ...".
_A11Y_PART_RE = re.compile(
    r"(\d+)\s*(hours?|horas?|minutes?|minutos?|seconds?|segundos?)\s*(?:,|and\b|e\b)?\s*",
    re.IGNORECASE)
_A11Y_UNIT_SECS = {"h": 3600, "m": 60, "s": 1}


def _strip_a11y_duration(texto: str, start: float) -> str:
    pos, total = 0, 0
    while True:
        m = _A11Y_PART_RE.match(texto, pos)
        if not m:
            break
        total += int(m.group(1)) * _A11Y_UNIT_SECS[m.group(2)[0].lower()]
        pos = m.end()
        if total == int(start):
            return texto[pos:].strip()
    return texto


def _parse_timestamp(ts: str) -> Optional[float]:
    """'1:05' -> 65.0, '1:02:03' -> 3723.0."""
    if not ts or not _TIMESTAMP_RE.match(ts):
        return None
    secs = 0
    for part in ts.strip().split(":"):
        secs = secs * 60 + int(part)
    return float(secs)


# Lê todos os trechos de uma vez (um único execute_script). Três tentativas,
# da mais específica para a mais genérica, sempre DENTRO do painel da
# transcrição (fora dele, os capítulos da descrição "0:00 Intro" seriam
# confundidos com transcrição):
#   1. elementos de trecho conhecidos, com filhos de tempo e texto;
#   2. os mesmos elementos, tirando o tempo do começo do próprio texto;
#   3. qualquer elemento cujo texto PRÓPRIO seja só um tempo ("1:05"),
#      subindo até a "linha" que contém também o texto do trecho.
_PANELS_JS = """
const tag = arguments[0];
const all = [...document.querySelectorAll(tag)];
const aberto = p => (p.getAttribute('visibility') || '').includes('EXPANDED');
const temTr = p => (p.getAttribute('target-id') || '').toLowerCase().includes('transcript');
// Painéis abertos primeiro (o layout novo "In this video" mostra a transcrição
// dentro do painel de capítulos, cujo target-id não tem "transcript"); depois
// os de transcrição fechados, que no layout antigo podem abrir com atraso.
let panels = all.filter(aberto).concat(all.filter(p => temTr(p) && !aberto(p)));
"""

_READ_SEGMENTS_JS = _PANELS_JS + """
const [segSels, timeSels, textSels] = [arguments[1], arguments[2], arguments[3]];
const tsRe = /^\\s*((?:\\d+:)?\\d{1,2}:\\d{2})\\s*/;
const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
// Ignora o que está escondido (ex.: a aba "Chapters" quando "Transcript" está ativa)
const visivel = el => el.getClientRects().length > 0;
const pick = (el, sels) => { for (const s of sels) { const x = el.querySelector(s); if (x) return x; } return null; };
let out = [];
for (const root of panels) {
  for (const sel of segSels) {
    for (const seg of root.querySelectorAll(sel)) {
      if (!visivel(seg)) continue;
      const t = pick(seg, timeSels), x = pick(seg, textSels);
      if (t && x && tsRe.test(clean(t.textContent))) { out.push([clean(t.textContent), clean(x.textContent)]); continue; }
      const full = clean(seg.textContent), m = full.match(tsRe);
      if (m) out.push([m[1], full.slice(m[0].length)]);
    }
    if (out.length) return out;
  }
}
const own = el => clean([...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' '));
const exact = /^(?:\\d+:)?\\d{1,2}:\\d{2}$/;
const seen = new Set();
for (const root of panels) {
  for (const el of root.querySelectorAll('*')) {
    const ts = own(el);
    if (!exact.test(ts) || !visivel(el)) continue;
    let row = el.parentElement;
    while (row && row !== root && clean(row.textContent) === ts) row = row.parentElement;
    if (!row || row === root || seen.has(row)) continue;
    seen.add(row);
    const text = clean(row.textContent).replace(ts, '').trim();
    if (text) out.push([ts, text]);
  }
}
return out;
"""

# Para diagnóstico: HTML dos painéis (bem menor que a página inteira)
_PANELS_HTML_JS = _PANELS_JS + """
return panels.map(p => p.outerHTML).join('\\n\\n<!-- ======== -->\\n\\n');
"""

_PLAYER_VIDEO_ID_JS = (
    "var p = document.getElementById('movie_player');"
    "return (p && p.getVideoData) ? p.getVideoData().video_id : null;"
)


def _first(driver, selectors: List[str]):
    for sel in selectors:
        for el in driver.find_elements("css selector", sel):
            return el
    return None


def _js_click(driver, el) -> None:
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
    time.sleep(0.4)
    driver.execute_script("arguments[0].click();", el)


def _wait_for(fn, timeout: float, interval: float = 0.5):
    fim = time.time() + timeout
    while True:
        valor = fn()
        if valor or time.time() >= fim:
            return valor
        time.sleep(interval)


def close_transcript_panel(driver) -> None:
    """Fecha o painel (deixa a página como estava). Falhar aqui não importa."""
    try:
        driver.execute_script(
            "for (const p of document.querySelectorAll(arguments[0])) {"
            "  if (!(p.getAttribute('target-id') || '').toLowerCase().includes('transcript')) continue;"
            "  const b = p.querySelector('#visibility-button button, #visibility-button ytd-button-renderer');"
            "  if (b) b.click(); }",
            PANEL_TAG)
    except WebDriverException:
        pass


def read_transcript_panel(driver) -> Dict:
    """
    Abre o painel de transcrição do vídeo aberto e lê os trechos.
    Retorna {"ok": bool, "reason": str, "segments": [...], "language_label": str|None}.
    Não usa cache e não grava nada.
    """
    # 1. Botão do painel (às vezes só aparece depois de expandir a descrição)
    botao = _wait_for(lambda: _first(driver, TRANSCRIPT_BUTTON_SELECTORS), BUTTON_TIMEOUT_SECS / 2)
    if botao is None:
        expandir = _first(driver, EXPAND_DESCRIPTION_SELECTORS)
        if expandir is not None:
            _js_click(driver, expandir)
        botao = _wait_for(lambda: _first(driver, TRANSCRIPT_BUTTON_SELECTORS), BUTTON_TIMEOUT_SECS / 2)
    if botao is None:
        return {"ok": False, "reason": "no_transcript_button", "segments": [], "language_label": None}

    _js_click(driver, botao)

    # 2. Espera os trechos aparecerem e pararem de chegar
    def _ler():
        return driver.execute_script(_READ_SEGMENTS_JS, PANEL_TAG, SEGMENT_SELECTORS,
                                     SEGMENT_TIME_SELECTORS, SEGMENT_TEXT_SELECTORS) or []

    linhas = _wait_for(_ler, SEGMENTS_TIMEOUT_SECS)
    if not linhas:
        try:
            html = driver.execute_script(_PANELS_HTML_JS, PANEL_TAG) or ""
        except WebDriverException:
            html = ""
        return {"ok": False, "reason": "panel_empty" if html else "no_panel",
                "segments": [], "language_label": None, "panels_html": html}
    for _ in range(10):                      # painel ainda carregando?
        time.sleep(0.8)
        novas = _ler()
        if len(novas) == len(linhas):
            break
        linhas = novas

    # 3. Converte para o formato do cache
    segs = []
    for ts, texto in linhas:
        start = _parse_timestamp(ts)
        texto = " ".join((texto or "").split())
        if start is not None:
            texto = _strip_a11y_duration(texto, start)
        texto = clean_segment_text(texto)
        if start is not None and texto:
            segs.append({"text": texto, "start": start, "duration": 0.0})
    segs.sort(key=lambda s: s["start"])
    try:
        total = float(driver.execute_script(
            "var v = document.querySelector('#movie_player video'); return v ? v.duration : 0;") or 0)
    except (WebDriverException, TypeError, ValueError):
        total = 0.0
    for i, s in enumerate(segs):
        fim = segs[i + 1]["start"] if i + 1 < len(segs) else max(total, s["start"])
        s["duration"] = max(fim - s["start"], 0.0)

    rotulo = None
    el = _first(driver, LANGUAGE_LABEL_SELECTORS)
    if el is not None:
        # textContent (e não .text) porque o rótulo pode estar fora da tela
        texto = driver.execute_script("return arguments[0].textContent;", el) or ""
        rotulo = " ".join(texto.split()) or None

    if not segs:
        return {"ok": False, "reason": "segments_unparsed", "segments": [], "language_label": rotulo}
    return {"ok": True, "reason": "", "segments": segs, "language_label": rotulo}


# Quantos HTMLs de painel salvar por execução quando a leitura falha
MAX_PANEL_DUMPS = 3
_dumps = 0


def _dump_panel(video_id: str, html: Optional[str]) -> None:
    """Salva o HTML do painel que não deu para ler, para ajustar os seletores."""
    global _dumps
    if not html or _dumps >= MAX_PANEL_DUMPS:
        return
    _dumps += 1
    os.makedirs("screenshots", exist_ok=True)
    caminho = os.path.join("screenshots", f"painel_transcricao_{video_id}.html")
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[transcripts] HTML do painel salvo em {caminho} (para diagnóstico).")


_CAPTION_TRACKS_JS = """
var p = document.getElementById('movie_player');
var r = (p && p.getPlayerResponse) ? p.getPlayerResponse() : null;
var t = r && r.captions && r.captions.playerCaptionsTracklistRenderer
        ? (r.captions.playerCaptionsTracklistRenderer.captionTracks || []) : [];
return t.map(x => [x.languageCode || '', x.kind || '']);
"""


def _caption_tracks(driver) -> List[Dict]:
    """Faixas de legenda do vídeo segundo o player: [{language_code, is_generated}]."""
    try:
        faixas = driver.execute_script(_CAPTION_TRACKS_JS) or []
    except WebDriverException:
        return []
    return [{"language_code": c, "is_generated": k == "asr"} for c, k in faixas]


def get_transcript_from_page(driver, video_id: str, retry_unavailable: bool = True) -> Optional[Dict]:
    """
    Transcrição do vídeo ABERTO no driver, com cache em disco.

    - Cache com transcrição: devolve direto, sem tocar na página.
    - Cache sem transcrição vindo da API (TranscriptsDisabled etc.): confiável,
      devolve None.
    - Cache sem transcrição vindo da página: tenta de novo se
      retry_unavailable (o walk moral já está na página, custa pouco).

    Nunca levanta erro: qualquer falha vira None e a caminhada segue.
    """
    cached = load_cached(video_id)
    if cached is not None:
        if cached.get("available"):
            return cached
        if cached.get("source", "api") == "api" or not retry_unavailable:
            return None

    try:
        mostrado = driver.execute_script(_PLAYER_VIDEO_ID_JS)
        if mostrado and mostrado != video_id:
            print(f"[transcripts] {video_id}: a página mostra outro vídeo ({mostrado}); "
                  f"transcrição não lida.")
            return None
        lido = read_transcript_panel(driver)
    except WebDriverException as e:
        print(f"[transcripts] {video_id}: falha ao ler o painel ({type(e).__name__}).")
        return None
    finally:
        close_transcript_panel(driver)

    if not lido["ok"]:
        _dump_panel(video_id, lido.get("panels_html"))
        _save(video_id, {"video_id": video_id, "available": False, "source": "page",
                         "reason": lido["reason"], "fetched_at": _now()})
        print(f"[transcripts] {video_id}: sem transcrição na página ({lido['reason']}).")
        return None

    rotulo = lido["language_label"]
    faixas = _caption_tracks(driver)
    idioma, gerada = rotulo, (any(m in rotulo.lower() for m in AUTO_GENERATED_MARKERS)
                              if rotulo else None)
    if rotulo is None and len(faixas) == 1:
        # Layout novo não mostra o nome da faixa; com uma faixa só, não há dúvida
        idioma, gerada = faixas[0]["language_code"], faixas[0]["is_generated"]
    data = {"video_id": video_id, "available": True, "source": "page",
            "language_code": idioma, "is_generated": gerada,
            "caption_tracks": faixas,
            "fetched_at": _now(), "segments": lido["segments"]}
    _save(video_id, data)
    print(f"[transcripts] {video_id}: {len(data['segments'])} trechos lidos da página "
          f"({idioma or 'faixa não identificada'}).")
    return data


# ---------------------------------------------------------------------------
# Sem transcrição no YouTube: áudio (yt-dlp) + Whisper
# ---------------------------------------------------------------------------

def falta_transcrever(video_id: str) -> bool:
    """A página não tinha transcrição e o Whisper ainda não rodou neste vídeo."""
    cached = load_cached(video_id)
    return bool(cached) and not cached.get("available") and cached.get("source") == "page"


_PEDACO = re.compile(r"\.s(\d+)\.[^.]+$")


def audios_baixados(video_id: str) -> List:
    """
    [(início em segundos, caminho)] dos áudios baixados do vídeo: os pedaços
    baixados só com os minutos usados ("<id>.s<início>.<ext>") ou, com início
    None, o áudio inteiro ("<id>.<ext>").
    """
    if not os.path.isdir(AUDIO_DIR):
        return []
    achados = []
    for nome in sorted(os.listdir(AUDIO_DIR)):
        if nome.startswith(video_id + ".") and not nome.endswith((".part", ".ytdl", ".wav")):
            m = _PEDACO.search(nome[len(video_id):])
            achados.append((float(m.group(1)) if m else None, os.path.join(AUDIO_DIR, nome)))
    return sorted(achados, key=lambda a: (a[0] is None, a[0] or 0))


def audio_baixado(video_id: str) -> Optional[str]:
    achados = audios_baixados(video_id)
    return achados[0][1] if achados else None


def apagar_audios(video_id: str) -> None:
    for _, caminho in audios_baixados(video_id):
        os.remove(caminho)


# Download do áudio, na menor qualidade (basta para o Whisper): de preferência o
# arquivo de áudio comum (https); se o YouTube não o oferecer (muitos vídeos hoje
# só oferecem o formato de streaming m3u8), o m3u8, que o yt-dlp baixa sozinho, a
# toda velocidade, num vídeo já gravado. Vídeos AO VIVO agora ficam de fora: esses
# o yt-dlp grava pelo ffmpeg em tempo real (e não têm 25/50/75% fixos). Roda em
# outro processo, com limite de tempo.
FORMATO_AUDIO = "wa[protocol=https]/ba[protocol=https]/wa/ba/w"
FILTRO_AUDIO = "!is_live & live_status !=? is_upcoming"
LIMITE_AUDIO_SECS = 180
# Um pedaço de 1 min de áudio tem centenas de KB; menor que isto, o corte falhou
# (arquivo só com o cabeçalho) e baixa-se o áudio inteiro
PEDACO_MIN_BYTES = 20_000


def baixar_audio(video_id: str, trechos: Optional[List] = None) -> Optional[str]:
    """
    Baixa só o áudio do vídeo (sem login). Com `trechos` ([[início, fim], ...]
    em segundos) e ffmpeg instalado, baixa SÓ esses pedaços, um arquivo por
    pedaço ("<id>.s<início>.<ext>"): muito menos que o áudio inteiro, mesmo num
    vídeo longo ou com o download lento. Devolve um caminho, ou None se falhar.
    """
    if audio_baixado(video_id):
        return audio_baixado(video_id)
    import shutil
    os.makedirs(AUDIO_DIR, exist_ok=True)
    if trechos and shutil.which("ffmpeg"):
        caminho = _baixar(video_id, trechos)
        pedacos = audios_baixados(video_id)
        if caminho and pedacos and all(os.path.getsize(c) >= PEDACO_MIN_BYTES for _, c in pedacos):
            return caminho
        if caminho:
            print(f"[transcripts] {video_id}: os pedaços vieram vazios; baixando o áudio inteiro.")
            apagar_audios(video_id)
        else:
            return None                       # falhou (ou passou do tempo): não tenta de novo agora
    return _baixar(video_id, None)


def _baixar(video_id: str, trechos: Optional[List]) -> Optional[str]:
    import subprocess
    import sys
    saida = "%(id)s.%(ext)s"
    secoes = []
    if trechos:
        saida = "%(id)s.s%(section_start)d.%(ext)s"
        for ini, fim in trechos:
            secoes += ["--download-sections", f"*{ini:.0f}-{fim:.0f}"]
    cmd = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
           "--no-part", "-f", FORMATO_AUDIO, "--match-filter", FILTRO_AUDIO, *secoes,
           "-o", os.path.join(AUDIO_DIR, saida),
           f"https://www.youtube.com/watch?v={video_id}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=LIMITE_AUDIO_SECS)
    except subprocess.TimeoutExpired:
        print(f"[transcripts] {video_id}: download do áudio passou de {LIMITE_AUDIO_SECS}s; desisti.")
        for nome in os.listdir(AUDIO_DIR):
            if nome.startswith(video_id + "."):
                os.remove(os.path.join(AUDIO_DIR, nome))     # pedaços incompletos
        return None
    if r.returncode != 0:
        erro = (r.stderr or "").strip().splitlines()[-1:] or ["?"]
        if "No module named yt_dlp" in (r.stderr or ""):
            erro = ["yt-dlp não está instalado (pip install yt-dlp)"]
        print(f"[transcripts] {video_id}: falha ao baixar o áudio ({erro[0][:150]}).")
        return None
    if audio_baixado(video_id) is None:          # o filtro pulou (vídeo ao vivo agora)
        print(f"[transcripts] {video_id}: vídeo ao vivo agora; áudio não baixado.")
    return audio_baixado(video_id)


def salvar_whisper(video_id: str, segmentos: List[Dict], idioma: Optional[str], modelo: str,
                   trechos_audio: Optional[List] = None) -> Dict:
    """
    Grava a transcrição feita pelo Whisper (ou a falta dela, se não houve fala).
    trechos_audio: os pedaços do áudio transcritos ([[início, fim], ...]); a
    transcrição é PARCIAL, só cobre esses pedaços.
    """
    if segmentos:
        data = {"video_id": video_id, "available": True, "source": "whisper",
                "language_code": idioma, "is_generated": True, "modelo": modelo,
                "trechos_audio": trechos_audio, "fetched_at": _now(), "segments": segmentos}
    else:
        data = {"video_id": video_id, "available": False, "source": "whisper",
                "reason": "whisper: nenhuma fala reconhecida", "modelo": modelo,
                "trechos_audio": trechos_audio, "fetched_at": _now()}
    _save(video_id, data)
    return data


# ---------------------------------------------------------------------------
# API antiga (youtube-transcript-api) — mantida só para consulta
# ---------------------------------------------------------------------------

def get_transcript(video_id: str) -> Optional[Dict]:
    """Busca pela youtube-transcript-api. Sujeita a bloqueio de IP."""
    from youtube_transcript_api import (
        YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound,
        VideoUnavailable, IpBlocked, RequestBlocked,
    )
    cached = load_cached(video_id)
    if cached is not None:
        return cached if cached.get("available") else None

    try:
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=LANGUAGES)
    except (TranscriptsDisabled, NoTranscriptFound, VideoUnavailable) as e:
        _save(video_id, {"video_id": video_id, "available": False, "source": "api",
                         "reason": type(e).__name__, "fetched_at": _now()})
        print(f"[transcripts] {video_id}: sem transcrição ({type(e).__name__}).")
        return None
    except (IpBlocked, RequestBlocked) as e:
        print(f"[transcripts] {video_id}: busca bloqueada pelo YouTube ({type(e).__name__}).")
        return None
    except Exception as e:
        print(f"[transcripts] {video_id}: falha inesperada ({type(e).__name__}: {e}).")
        return None

    segments = sorted(({"text": s.text, "start": float(s.start), "duration": float(s.duration)}
                       for s in fetched.snippets), key=lambda s: s["start"])
    data = {"video_id": video_id, "available": True, "source": "api",
            "language_code": fetched.language_code, "is_generated": fetched.is_generated,
            "fetched_at": _now(), "segments": segments}
    _save(video_id, data)
    return data


# ---------------------------------------------------------------------------
# Teste manual:  python3 transcripts.py <video_id>
# Abre um Chrome anônimo SEM login, lê a transcrição e mostra os primeiros
# trechos. Não usa nem grava o cache. Em caso de falha, salva screenshot e
# HTML em screenshots/ para ajustar os seletores.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from account_cookies import _new_driver
    from browser_session import safe_get, save_screenshot, PAGE_LOAD_TIMEOUT_SECS

    vid = sys.argv[1] if len(sys.argv) > 1 else "Fsl5T3n9F8w"
    drv = _new_driver(incognito=True)
    drv.set_page_load_timeout(PAGE_LOAD_TIMEOUT_SECS)
    try:
        safe_get(drv, f"https://www.youtube.com/watch?v={vid}")
        time.sleep(4)
        r = read_transcript_panel(drv)
        if r["ok"]:
            print(f"OK: {len(r['segments'])} trechos, faixa: {r['language_label']}, "
                  f"faixas no player: {_caption_tracks(drv)}")
            for s in r["segments"][:8]:
                print(f"  {s['start']:7.1f}s (+{s['duration']:.1f})  {s['text']}")
        else:
            print(f"FALHOU: {r['reason']}")
            _dump_panel(vid, r.get("panels_html"))
            print(f"  screenshot: {save_screenshot(drv, 'transcricao_falhou', vid)}")
            os.makedirs("screenshots", exist_ok=True)
            html = os.path.join("screenshots", f"transcricao_falhou_{vid}.html")
            with open(html, "w", encoding="utf-8") as f:
                f.write(drv.page_source)
            print(f"  html: {html}")
        input("Enter para fechar o navegador...")
    finally:
        drv.quit()