# -*- coding: utf-8 -*-
"""
comentarios.py

Comentários lidos da PÁGINA do vídeo (não da API: sem gasto de quota), com
os autores pseudonimizados.

Privacidade: o @ de cada autor vira HMAC-SHA256(@, CHAVE). O mesmo usuário
vira sempre o mesmo código (dá para achar comunidades: o mesmo comentarista
em vídeos diferentes), mas sem a chave não dá para voltar ao @ — nem
calculando o código de @s conhecidos, como daria com um hash simples.
A chave fica em account_cookies/chave_hmac.key (fora do repositório; é
criada na primeira execução). NÃO perca a chave: com outra chave, os
mesmos usuários viram códigos diferentes e as comunidades se quebram.

Cache: comentarios/<video_id>.json
  {"video_id", "atualizado_em", "completo"?,
   "comentarios": [{"id", "autor", "texto", "likes", "resposta_de"?,
                    "data_texto"?, "lido_em"?, "data_estimada"?, "data_precisao"?}, ...]}
"id" é um código do comentário (autor + texto); respostas trazem em
"resposta_de" o id do comentário respondido. "completo": true quando a
página não tinha mais comentários para carregar.
Data: a página só mostra quanto tempo faz ("2 days ago", "há 3 meses");
"data_texto" é esse texto como estava, "lido_em" quando foi lido e
"data_estimada" = lido_em menos esse tempo (só a data), com a unidade em
"data_precisao" ("segundo"... "ano": "há 1 ano" pode ser 12 a 23 meses).
Comentários lidos antes desta versão não têm data; se forem lidos de novo, ganham.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from selenium.common.exceptions import WebDriverException

COMENTARIOS_DIR = "comentarios"
CHAVE_PATH = os.path.join(caminhos.CONTAS, "chave_hmac.key")

_chave: Optional[bytes] = None
_trava_chave = threading.Lock()
_trava_cache = threading.Lock()

# Lê os comentários visíveis na página (layouts antigo e novo do YouTube);
# com arguments[0] = true, também as respostas já abertas (pai = posição do
# comentário respondido na lista)
_LER_JS = r"""
var comRespostas = arguments[0];
var out = [];
function ler(el) {
  var autor = el.querySelector('#author-text');
  var texto = el.querySelector('#content-text');
  var likes = el.querySelector('#vote-count-middle');
  // a data ("3 days ago"): o link para o próprio comentário (...&lc=<id>) nos dois layouts
  var quando = el.querySelector('#published-time-text') || el.querySelector('#header a[href*="lc="]')
               || el.querySelector('a[href*="&lc="]');
  if (!autor || !texto) return null;
  return {autor: (autor.textContent || '').trim(),
          texto: (texto.innerText || texto.textContent || '').trim(),
          likes: likes ? (likes.textContent || '').trim() : '',
          quando: quando ? (quando.textContent || '').trim() : ''};
}
var threads = document.querySelectorAll('ytd-comment-thread-renderer');
for (var i = 0; i < threads.length; i++) {
  var t = threads[i];
  var c = ler(t.querySelector('#comment') || t);
  if (!c) continue;
  var pai = out.length;
  out.push(c);
  if (!comRespostas) continue;
  var rs = t.querySelectorAll('ytd-comment-replies-renderer ytd-comment-view-model, '
                              + 'ytd-comment-replies-renderer ytd-comment-renderer');
  for (var j = 0; j < rs.length; j++) {
    var r = ler(rs[j]);
    if (r) { r.pai = pai; out.push(r); }
  }
}
return out;
"""
# Clica em até arguments[0] botões "N respostas" / "Mostrar mais respostas" VISÍVEIS
_ABRIR_RESPOSTAS_JS = r"""
var bs = Array.from(document.querySelectorAll(
    'ytd-comment-replies-renderer #more-replies button, '
    + 'ytd-comment-replies-renderer #more-replies-sub-thread button, '
    + 'ytd-comment-replies-renderer ytd-continuation-item-renderer button'))
  .filter(function (b) { var r = b.getBoundingClientRect();
                         return b.offsetParent !== null && r.top > 0 && r.bottom < innerHeight; });
bs.slice(0, arguments[0]).forEach(function (b) { b.click(); });
return bs.length;
"""
# Ainda há comentários para carregar: o "carregando" no fim da LISTA de comentários.
# Os "Mostrar mais respostas" dentro das respostas também são
# ytd-continuation-item-renderer e não contam (senão quase sempre haveria "mais")
_TEM_MAIS_JS = r"""
return Array.from(document.querySelectorAll('ytd-comments ytd-continuation-item-renderer'))
  .some(function (e) { return !e.closest('ytd-comment-thread-renderer, ytd-comment-replies-renderer'); });
"""


class ChaveAusente(RuntimeError):
    pass


def criar_chave() -> None:
    """Cria a chave HMAC. SÓ para começar do zero: com uma chave nova, nenhum pseudônimo
    bate com os já gravados (cache e coleta completa). Nunca é chamada sozinha."""
    if os.path.isfile(CHAVE_PATH):
        raise FileExistsError(f"já existe uma chave em {CHAVE_PATH}; não sobrescrevo")
    os.makedirs(os.path.dirname(CHAVE_PATH), exist_ok=True)
    with open(CHAVE_PATH, "w") as f:
        f.write(secrets.token_hex(32))
    os.chmod(CHAVE_PATH, 0o600)
    print(f"[comentarios] Chave nova criada em {CHAVE_PATH} (faça um backup fora do código).")


def _obter_chave() -> bytes:
    global _chave
    with _trava_chave:
        if _chave is None:
            if not os.path.isfile(CHAVE_PATH):
                # antes criava uma nova sem avisar: os pseudônimos deixavam de bater com o
                # que já estava gravado (foi o que separou o cache das caminhadas da coleta
                # completa). Agora para.
                raise ChaveAusente(
                    f"chave HMAC não encontrada em {CHAVE_PATH}. Sem ela os pseudônimos não batem "
                    f"com os já gravados. Restaure a chave do backup; só se for começar do zero: "
                    f"python3 -c 'import comentarios; comentarios.criar_chave()' (na pasta "
                    f"walk_helpers_code).")
            with open(CHAVE_PATH) as f:
                _chave = bytes.fromhex(f.read().strip())
    return _chave


def pseudonimo(autor: str) -> str:
    """Código estável e irreversível (sem a chave) para um @ de usuário."""
    autor = autor.strip().lstrip("@").lower()
    return hmac.new(_obter_chave(), autor.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def id_comentario(autor: str, texto: str) -> str:
    """Código do comentário (autor já pseudonimizado + texto)."""
    return hashlib.sha1(f"{autor}\n{texto}".encode("utf-8")).hexdigest()[:12]


# "há 3 dias", "3 days ago", "1 year ago (edited)", "há 1 mês (editado)"
_UNIDADES = {"segundo": ("segundo", 1), "second": ("segundo", 1),
             "minuto": ("minuto", 60), "minute": ("minuto", 60),
             "hora": ("hora", 3600), "hour": ("hora", 3600),
             "dia": ("dia", 86400), "day": ("dia", 86400),
             "semana": ("semana", 7 * 86400), "week": ("semana", 7 * 86400),
             "mês": ("mes", 30 * 86400), "mes": ("mes", 30 * 86400), "month": ("mes", 30 * 86400),
             "ano": ("ano", 365 * 86400), "year": ("ano", 365 * 86400)}
_QUANDO = re.compile(r"(\d+)\s*(segundo|second|minuto|minute|hora|hour|dia|day|semana|week|"
                     r"m[eê]s|meses|month|ano|year)", re.IGNORECASE)


def data_estimada(texto: str, lido_em: datetime) -> Optional[Tuple[str, str]]:
    """(data ISO, unidade) a partir de "há 3 dias" / "3 days ago" lido em `lido_em`."""
    m = _QUANDO.search(texto or "")
    if not m:
        return None
    unidade = m.group(2).lower()
    unidade = "mês" if unidade == "meses" else unidade
    nome, segundos = _UNIDADES[unidade]
    return (lido_em - timedelta(seconds=int(m.group(1)) * segundos)).date().isoformat(), nome


def ler_visiveis(driver, respostas: bool = False) -> List[Dict]:
    """
    Comentários já carregados na página, com o autor JÁ pseudonimizado. Com
    respostas=True, também as respostas abertas (com "resposta_de").
    """
    try:
        brutos = driver.execute_script(_LER_JS, respostas) or []
    except WebDriverException:
        return []
    saida = []
    lido_em = datetime.now()
    for c in brutos:
        autor = pseudonimo(c["autor"])
        c.update(autor=autor, id=id_comentario(autor, c["texto"]))
    for c in brutos:
        if not c.get("texto"):
            continue
        item = {"id": c["id"], "autor": c["autor"], "texto": c["texto"], "likes": c["likes"]}
        if c.get("quando"):
            item["data_texto"] = c["quando"]
            item["lido_em"] = lido_em.isoformat(timespec="seconds")
            estimada = data_estimada(c["quando"], lido_em)
            if estimada:
                item["data_estimada"], item["data_precisao"] = estimada
        if c.get("pai") is not None:
            item["resposta_de"] = brutos[c["pai"]]["id"]
        saida.append(item)
    return saida


def abrir_respostas(driver, n: int = 2) -> int:
    """Abre as respostas de até n comentários visíveis. Devolve quantos botões havia."""
    try:
        return int(driver.execute_script(_ABRIR_RESPOSTAS_JS, n) or 0)
    except WebDriverException:
        return 0


# Ordem "mais novos primeiro" na seção de comentários. Dois layouts: as fichas ("Top" /
# "Newest") ou o menu "Ordenar por" (Principais / Mais recentes). Acha pelo texto (en, pt,
# es); sem texto conhecido, o 2º item do menu (o YouTube sempre põe "mais novos" em 2º).
_NOVOS_RE = r"newest|mais recentes|recentes|más recientes|m\u00e1s recientes|newest first"
_ORDENAR_JS = r"""
var re = new RegExp(arguments[0], 'i'), fase = arguments[1];
var head = document.querySelector('ytd-comments ytd-comments-header-renderer') || document;
var chips = Array.from(head.querySelectorAll('yt-chip-cloud-chip-renderer, chip-shape button, '
                                              + 'button[role="tab"]'));
var chip = chips.find(function (c) { return re.test((c.innerText || c.textContent || '').trim()); });
if (chip) {
  var sel = chip.getAttribute('aria-selected') === 'true' || chip.hasAttribute('selected')
            || (chip.closest('[selected]') !== null);
  if (fase === 'conferir') return sel ? 'ok' : 'nao';
  if (!sel) chip.click();
  return 'ficha';
}
var menu = head.querySelector('#sort-menu');
if (!menu) return 'sem_menu';
var SEL = 'tp-yt-paper-listbox a, tp-yt-paper-listbox tp-yt-paper-item, '
          + 'yt-list-item-view-model, [role="menuitem"], [role="option"]';
var itens = Array.from(menu.querySelectorAll(SEL));
if (!itens.length || fase === 'clicar') {      // às vezes o menu abre num popup fora da seção
  var pop = Array.from(document.querySelectorAll('ytd-popup-container ' + SEL.split(', ').join(', ytd-popup-container ')))
    .filter(function (i) { return i.offsetParent !== null; });
  if (pop.length && !itens.filter(function (i) { return i.offsetParent !== null; }).length) itens = pop;
}
if (fase === 'conferir') {
  var marcado = itens.find(function (i) { return i.classList.contains('iron-selected')
                                          || i.getAttribute('aria-selected') === 'true'; });
  var rot = (menu.innerText || '');
  if (marcado) return (re.test(marcado.innerText || '') || itens.indexOf(marcado) === 1) ? 'ok' : 'nao';
  return re.test(rot) ? 'ok' : 'nao';
}
if (!itens.length || fase === 'abrir') {
  var gat = menu.querySelector('#trigger, tp-yt-paper-button, yt-dropdown-menu, button');
  if (!gat) return 'sem_botao';
  gat.click();
  return 'abriu';
}
var alvo = itens.find(function (i) { return re.test((i.innerText || i.textContent || '').trim()); })
           || itens[1];
if (!alvo) return 'sem_item';
alvo.click();
return 'menu';
"""


_PRIMEIRO_JS = r"""
var t = document.querySelector('ytd-comments ytd-comment-thread-renderer #content-text');
return t ? (t.innerText || t.textContent || '').trim().slice(0, 200) : null;
"""


def ordenar_mais_novos(driver, espera: float = 2.5) -> bool:
    """Põe os comentários em "mais novos primeiro". True se conferiu que ficou assim: o
    item/ficha marcado, ou a lista recarregou depois do clique (o 1º comentário mudou).
    A seção de comentários precisa já estar carregada (rolar até ela antes)."""
    try:
        antes = driver.execute_script(_PRIMEIRO_JS)
        r = driver.execute_script(_ORDENAR_JS, _NOVOS_RE, "clicar")
        if r in ("abriu", "sem_menu", "sem_item"):
            time.sleep(max(1.0, espera / 2))
            r = driver.execute_script(_ORDENAR_JS, _NOVOS_RE, "clicar")
            if r in ("abriu", "sem_item"):         # o menu abriu agora: escolhe o item
                time.sleep(max(1.0, espera / 2))
                r = driver.execute_script(_ORDENAR_JS, _NOVOS_RE, "clicar")
        if r not in ("ficha", "menu"):
            return False
        fim = time.time() + 4 * espera              # a lista recarrega na ordem nova
        while time.time() < fim:
            time.sleep(0.5)
            depois = driver.execute_script(_PRIMEIRO_JS)
            if driver.execute_script(_ORDENAR_JS, _NOVOS_RE, "conferir") == "ok":
                return True
            if antes and depois and depois != antes:
                return True
        return False
    except WebDriverException:
        return False


def tem_mais(driver) -> bool:
    try:
        return bool(driver.execute_script(_TEM_MAIS_JS))
    except WebDriverException:
        return True


def palavras(comentarios: List[Dict]) -> int:
    return sum(len(c["texto"].split()) for c in comentarios)


def ate_palavras(comentarios: List[Dict], limite: int) -> List[Dict]:
    """Os primeiros comentários até somar `limite` palavras (o que passa do limite entra inteiro)."""
    out, total = [], 0
    for c in comentarios:
        if total >= limite:
            break
        out.append(c)
        total += len(c["texto"].split())
    return out


def carregar_primeiros(driver, n: int, timeout: float = 15.0, parado_secs: float = 10.0):
    """
    Rola até a seção de comentários e vai descendo até os primeiros (ordem
    padrão do YouTube, "principais") somarem n PALAVRAS. Usado no navegador
    anônimo. Devolve (comentários, completo); completo = a lista acabou antes
    (nada novo em parado_secs e nada mais para carregar).
    """
    fim = time.time() + timeout
    comentarios: List[Dict] = []
    try:
        driver.execute_script(
            "var c = document.querySelector('ytd-comments#comments, #comments');"
            "if (c) { c.scrollIntoView({block: 'start'}); } else { window.scrollBy(0, 800); }")
    except WebDriverException:
        return comentarios, False
    ultimo_n, desde = 0, time.time()
    while time.time() < fim:
        time.sleep(1.5)
        comentarios = ler_visiveis(driver)
        if palavras(comentarios) >= n:
            return ate_palavras(comentarios, n), False
        if len(comentarios) > ultimo_n:
            ultimo_n, desde = len(comentarios), time.time()
        elif time.time() - desde > parado_secs and not tem_mais(driver):
            return comentarios, True
        try:
            driver.execute_script("window.scrollTo(0, document.documentElement.scrollHeight);")
        except WebDriverException:
            break
    return ate_palavras(comentarios, n), False


def carregar_ate(driver, n: int, timeout: float = 300.0, parado_secs: float = 10.0,
                 pausa: float = 1.5, parar_sem_novos: bool = False):
    """
    Como carregar_primeiros, mas conta COMENTÁRIOS (com as respostas, que vai
    abrindo) até n, em vez de palavras. Para a rede de comentaristas (projeto
    feminismo): quem respondeu também é comentarista. Devolve (comentários, completo).
    `pausa`: espera entre uma rolagem e a próxima. parar_sem_novos=True: para
    assim que passar parado_secs sem comentário novo, mesmo que a página ainda
    tenha mais para carregar (completo = a página não tinha mais).
    """
    fim = time.time() + timeout
    comentarios: List[Dict] = []
    try:
        driver.execute_script(
            "var c = document.querySelector('ytd-comments#comments, #comments');"
            "if (c) { c.scrollIntoView({block: 'start'}); } else { window.scrollBy(0, 800); }")
    except WebDriverException:
        return comentarios, False
    ultimo_n, desde = 0, time.time()
    while time.time() < fim:
        time.sleep(pausa)
        abrir_respostas(driver, n=5)
        comentarios = ler_visiveis(driver, respostas=True)
        if len(comentarios) >= n:
            return comentarios[:n], False
        if len(comentarios) > ultimo_n:
            ultimo_n, desde = len(comentarios), time.time()
        elif time.time() - desde > parado_secs and parar_sem_novos:
            return comentarios, not tem_mais(driver)
        elif (time.time() - desde > parado_secs and not tem_mais(driver)
              and not abrir_respostas(driver, n=0)):
            return comentarios, True
        try:
            driver.execute_script("window.scrollTo(0, document.documentElement.scrollHeight);")
        except WebDriverException:
            break
    return comentarios[:n], False


# ---------------------------------------------------------------------------
# Cache por vídeo
# ---------------------------------------------------------------------------

def _path(video_id: str) -> str:
    return os.path.join(COMENTARIOS_DIR, f"{video_id}.json")


def carregar(video_id: str) -> Optional[Dict]:
    if not os.path.isfile(_path(video_id)):
        return None
    with open(_path(video_id), encoding="utf-8") as f:
        return json.load(f)


def principais(dados: Optional[Dict]) -> List[Dict]:
    """Só os comentários (sem as respostas), na ordem do cache."""
    return [c for c in (dados or {}).get("comentarios", []) if not c.get("resposta_de")]


def salvar(video_id: str, comentarios: List[Dict], completo: bool = False,
           extra: Optional[Dict] = None) -> int:
    """
    Junta com o que já está no cache (sem repetir autor+texto) e grava.
    completo=True marca que o vídeo não tinha mais comentários para carregar.
    `extra`: campos a mais no topo do cache (ex.: "completo_ordem" do coletor_rapido).
    Devolve o total no cache.
    """
    with _trava_cache:
        atual = carregar(video_id) or {"video_id": video_id, "comentarios": []}
        atual.update(extra or {})
        if completo:
            atual["completo"] = True
        vistos = {(c["autor"], c["texto"]): c for c in atual["comentarios"]}
        for c in comentarios:
            antigo = vistos.get((c["autor"], c["texto"]))
            if antigo is None:
                atual["comentarios"].append(c)
                vistos[(c["autor"], c["texto"])] = c
            elif "data_texto" in c and "data_texto" not in antigo:
                # lido antes desta versão (sem data): ganha a data agora
                for k in ("data_texto", "lido_em", "data_estimada", "data_precisao"):
                    if k in c:
                        antigo[k] = c[k]
        atual["atualizado_em"] = datetime.now().isoformat(timespec="seconds")
        os.makedirs(COMENTARIOS_DIR, exist_ok=True)
        tmp = _path(video_id) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(atual, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _path(video_id))
        return len(atual["comentarios"])