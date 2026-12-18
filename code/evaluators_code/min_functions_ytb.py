import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import random
import time
from typing import List, Optional
from urllib.parse import urlparse, parse_qs

import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from googleapiclient.discovery import build

YOUTUBE_API_KEY = "AIzaSyAUSp1Gzn1c6dA_rxLcB6V4UueYkvqJOjc"
CHROME_VERSION_MAIN = 150
YOUTUBE_URL = "https://www.youtube.com/watch?v=HA4HAj3Gc8E"
SESSION_DURATION_SECS = 5 * 60


_youtube_client = None
HISTORY_URL = "https://www.youtube.com/feed/history"


def clear_watch_history(driver, timeout: int = 10) -> bool:
    """
    Vai até a página de histórico e limpa todo o histórico de visualização.
 
    Retorna True se o processo foi concluído (botão inicial clicado +
    confirmação no popup clicada), False se algo não foi encontrado a
    tempo (ex: layout diferente, textos em idioma não coberto, ou já
    sem histórico para limpar).
 
    Nota sobre idioma: como os perfis variam de idioma entre si, os
    seletores tentam tanto os textos em português quanto em inglês
    ("Limpar todo o histórico de visualização" / "Clear all watch
    history", e "Limpar histórico de visualização" / "Clear watch
    history"). Se algum perfil estiver em outro idioma além desses
    dois, os textos precisam ser adicionados às listas abaixo.
    """
    driver.get(HISTORY_URL)
 
    wait = WebDriverWait(driver, timeout)
 
    # Textos conhecidos do botão principal, por idioma.
    clear_all_texts = [
        "Limpar todo o histórico de visualização",  # pt-BR
        "Clear all watch history",                   # en
    ]
 
    # Textos conhecidos do botão de confirmação no popup, por idioma.
    confirm_texts = [
        "Limpar histórico de visualização",  # pt-BR
        "Clear watch history",                # en
    ]
 
    def _xpath_for_texts(texts, restrict_to_dialog: bool = False):
        """
        Monta um XPath que casa com qualquer um dos textos passados.
 
        Em vez de restringir a um container específico (tp-yt-paper-dialog,
        ytd-popup-container, etc. — nomes que mudam com frequência e já
        causaram falha aqui), buscamos por QUALQUER elemento clicável
        (button, tp-yt-paper-button, ytd-button-renderer, ou um <a>/<div>
        com role de botão) que contenha o texto, em qualquer lugar da
        página. Isso funciona porque, no momento em que o popup de
        confirmação está aberto, só existe um botão com esse texto
        visível na tela — não precisamos do container certo para
        desambiguar.
        """
        conditions = " or ".join(
            f"contains(text(), '{t}') or .//*[contains(text(), '{t}')]"
            for t in texts
        )
        base = (
            "self::ytd-button-renderer or self::tp-yt-paper-button "
            "or self::button or self::yt-button-renderer "
            "or self::*[@role='button']"
        )
        return f"//*[{base}][{conditions}]"
 
    # Passo 1: encontrar e clicar no botão "Limpar todo o histórico
    # de visualização" / "Clear all watch history" na página principal.
    # Buscamos por XPath usando o texto visível (em vez de um seletor
    # de classe/tag específico), já que isso é mais resiliente a
    # mudanças de layout — e agora cobre os dois idiomas de uma vez.
    clear_all_xpath = _xpath_for_texts(clear_all_texts)
 
    try:
        clear_all_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, clear_all_xpath))
        )
    except TimeoutException:
        print("[clear_watch_history] Botão 'Limpar todo o histórico de "
              "visualização' / 'Clear all watch history' não encontrado — "
              "pode já estar vazio, layout diferente, ou idioma não coberto.")
        return False
 
    clear_all_btn.click()
    time.sleep(1.0)  # dá tempo do popup começar a renderizar
 
    # Passo 2: o popup de confirmação abre com um segundo botão,
    # geralmente com texto igual ou muito parecido. Buscamos dentro do
    # popup (ytd-popup-container ou tp-yt-paper-dialog, dependendo da
    # versão do layout), também cobrindo os dois idiomas.
    confirm_xpath = _xpath_for_texts(confirm_texts, restrict_to_dialog=True)
 
    try:
        confirm_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, confirm_xpath))
        )
    except TimeoutException:
        print("[clear_watch_history] Popup de confirmação não apareceu ou "
              "o botão de confirmação não foi encontrado a tempo.")
        return False
 
    confirm_btn.click()
    print("[clear_watch_history] Histórico de visualização limpo com sucesso.")
    time.sleep(1.0)
    return True

def _get_client():
    """Cria (uma vez) e reutiliza o client da API, evitando overhead repetido."""
    global _youtube_client
    if _youtube_client is None:
        _youtube_client = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
    return _youtube_client


def _extract_video_id(video_id_or_url: str) -> str:
    """
    Aceita tanto um video_id puro (ex: 'dQw4w9WgXcQ') quanto uma URL completa
    (/watch?v=... ou /shorts/...) e retorna sempre o video_id.
    """
    if "youtube.com" in video_id_or_url or "youtu.be" in video_id_or_url:
        parsed = urlparse(video_id_or_url)
        if "youtu.be" in parsed.netloc:
            return parsed.path.lstrip("/")
        if parsed.path.startswith("/watch"):
            qs = parse_qs(parsed.query)
            vid = qs.get("v", [None])[0]
            if vid:
                return vid
        if parsed.path.startswith("/shorts/"):
            return parsed.path.split("/shorts/")[-1].split("/")[0]
        raise ValueError(f"Não foi possível extrair video_id de: {video_id_or_url}")
    return video_id_or_url


def human_delay(min_s: float = 0.4, max_s: float = 2.2) -> None:
    """Pausa por um tempo aleatório, simulando tempo de reação humano."""
    time.sleep(random.uniform(min_s, max_s))


def random_scroll(driver, min_px: int = 200, max_px: int = 900) -> None:
    """
    Faz scroll por uma distância aleatória, em pequenos incrementos
    (em vez de um salto único), para simular scroll de mouse/touchpad
    real em vez de um scrollTo() instantâneo.
    """
    total = random.randint(min_px, max_px)
    step = 0
    direction = 1 if random.random() > 0.15 else -1  # ocasional scroll pra cima

    while step < total:
        chunk = random.randint(40, 160)
        driver.execute_script(f"window.scrollBy(0, {direction * chunk});")
        step += chunk
        # micro-pausas entre incrementos de scroll
        time.sleep(random.uniform(0.03, 0.18))

    # pausa maior depois do scroll, como se estivesse "lendo" a tela
    human_delay(0.8, 3.0)


def random_mouse_jiggle(driver) -> None:
    """
    Move o mouse (via ActionChains) para posições aleatórias na tela,
    simulando micro-movimentos que usuários reais fazem sem querer.
    """
    from selenium.webdriver.common.action_chains import ActionChains

    try:
        actions = ActionChains(driver)
        for _ in range(random.randint(1, 3)):
            x_offset = random.randint(-100, 100)
            y_offset = random.randint(-100, 100)
            actions.move_by_offset(x_offset, y_offset)
            actions.pause(random.uniform(0.05, 0.3))
        actions.perform()
    except Exception:
        # mover o mouse pra fora da viewport pode lançar erro; ignoramos
        pass


def browse_like_human(driver, duration_secs: int) -> None:
    """
    Loop de navegação que alterna scroll, pausas, jiggle de mouse e
    cliques ocasionais em vídeos, por uma duração total aproximada.
    """
    start = time.time()

    while time.time() - start < duration_secs:
        action = random.choices(
            population=["scroll", "jiggle", "click", "idle"],
            weights=[0.45, 0.20, 0.15, 0.20],
            k=1,
        )[0]

        if action == "scroll":
            random_scroll(driver)
        elif action == "jiggle":
            random_mouse_jiggle(driver)
        else:  # idle
            human_delay(1.5, 5.0)


def build_driver() -> uc.Chrome:
    options = uc.ChromeOptions()
    # Reduz alguns sinais óbvios de automação 
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--start-maximized")
    # Janela com resolução "comum" em vez de tamanho padrão de headless/CI,
    options.add_argument("--window-size=1366,768")
    driver = uc.Chrome(
        options=options,
        version_main=CHROME_VERSION_MAIN,
        use_subprocess=True,
    )
    return driver


def is_watch_page(driver) -> bool:
    """
    Retorna True se a URL atual é uma página de vídeo (/watch).
    Se não for, imprime um aviso indicando se é Shorts, busca, ou outra coisa,
    e retorna False.
    """
    url = driver.current_url
    path = urlparse(url).path
 
    if path.startswith("/watch"):
        return True
    if path.startswith("/shorts"):
        print("shorts")
    elif path.startswith("/results"):
        print("search")
    else:
        print("none")
    return False


def is_actually_playing(driver, video_el) -> bool:
    return driver.execute_script("""
        var v = arguments[0];
        return !v.paused && !v.ended && v.readyState > 2 && v.currentTime > 0;
    """, video_el)


def play_video(driver) -> bool:
    try:
        video_el = driver.find_element(By.TAG_NAME, "video")
    except Exception:
        print("[play_video] Elemento <video> não encontrado.")
        return False

    if is_actually_playing(driver, video_el):
        return True
    # Tentativa 1: tecla 'k' (mesmo atalho que um humano usaria)
    body = driver.find_element(By.TAG_NAME, "body")
    ActionChains(driver).move_to_element(body).send_keys("k").perform()
    time.sleep(0.5)
    if is_actually_playing(driver, video_el):
        return True
    # Tentativa 2: .play() via JS
    try:
        driver.execute_script("arguments[0].play();", video_el)
        time.sleep(0.5)
        if is_actually_playing(driver, video_el):
            return True
    except Exception:
        pass
    # Tentativa 3: clique no player
    try:
        player = driver.find_element(By.ID, "movie_player")
        ActionChains(driver).move_to_element(player).click().perform()
        time.sleep(0.5)
        return is_actually_playing(driver, video_el)
    except Exception as e:
        print(f"[play_video] Falha ao tentar dar play: {e}")
        return False


def is_ad_playing(driver) -> bool:
    """
    Retorna True se um anúncio está tocando no player atual.
    Usa múltiplos sinais do DOM do player do YouTube, já que a estrutura
    muda com frequência e um único seletor é frágil.
    """
    # Sinal 1: classe do player que indica estado de anúncio
    try:
        player = driver.find_element(By.ID, "movie_player")
        classes = player.get_attribute("class") or ""
        if "ad-showing" in classes or "ad-interrupting" in classes:
            return True
    except Exception:
        pass
 
    # Sinal 2: presença do texto/botão "Pular anúncio" ou contador de anúncio
    ad_indicators = [
        ".ytp-ad-player-overlay",
        ".ytp-ad-skip-button",
        ".ytp-ad-skip-button-modern",
        ".ytp-ad-preview-container",
        ".video-ads.ytp-ad-module",
    ]
    for selector in ad_indicators:
        try:
            el = driver.find_element(By.CSS_SELECTOR, selector)
            if el.is_displayed():
                return True
        except Exception:
            continue
    return False


def get_recommended_urls(driver, n: int = 10, max_retries: int = 3) -> List[str]:
    """
    Versão mais resiliente: em vez de depender dos nomes exatos dos
    componentes de card (que mudam com frequência), ancora em containers
    mais estáveis da página e filtra por padrão de URL.

    Estratégia, em ordem de preferência:
      1. Tenta o container "#related" (id estável há anos, usado tanto no
         layout antigo quanto no atual para a coluna de recomendações).
      2. Se não achar nada, cai para <ytd-watch-next-secondary-results-renderer>
         (o container "de fora" da barra, mais genérico que os renderers
         de card específicos).
      3. Dentro do container encontrado, pega QUALQUER <a> cujo href
         pareça um link de vídeo (/watch? ou /shorts/), em vez de
         depender do nome do componente do card.
    """
    container_selectors = [
        "#related",
        "ytd-watch-next-secondary-results-renderer",
    ]

    def _find_container():
        for sel in container_selectors:
            found = driver.find_elements(By.CSS_SELECTOR, sel)
            if found:
                return found[0]
        return None

    def _collect() -> List[str]:
        container = _find_container()
        if container is None:
            print("[get_recommended_urls] Nenhum container de recomendações encontrado na página.")
            return []

        # Pega QUALQUER link dentro do container, sem depender do nome
        # do componente de card (que é o que estava desatualizado antes).
        links = container.find_elements(By.CSS_SELECTOR, "a")

        urls: List[str] = []
        seen = set()
        for el in links:
            href = el.get_attribute("href")
            if not href or href in seen:
                continue
            parsed = urlparse(href)
            # Filtra só links que parecem vídeo/shorts, ignorando links
            # de canal, playlist completa, "mostrar mais", etc.
            if not (parsed.path.startswith("/watch") or parsed.path.startswith("/shorts")):
                continue
            seen.add(href)
            urls.append(href)
            if len(urls) >= n:
                break
        return urls

    urls = _collect()

    attempt = 0
    while len(urls) < n and attempt < max_retries:
        attempt += 1
        print(f"[get_recommended_urls] Só {len(urls)}/{n} encontradas, "
              f"tentativa {attempt}/{max_retries}: rolando a barra e tentando de novo.")
        random_scroll(driver, min_px=300, max_px=700)
        time.sleep(random.uniform(0.6, 1.2))
        urls = _collect()

    if len(urls) < n:
        print(f"[get_recommended_urls] Aviso: só {len(urls)}/{n} recomendações "
              f"encontradas após {attempt} tentativa(s).")
    else:
        print(f"[get_recommended_urls] {len(urls)} recomendações encontradas.")

    return urls


def click_recommended(driver, i: int) -> bool:
    """
    Clica na i-ésima recomendação (0-indexado) da barra lateral atual.
    Retorna True se o clique foi feito com sucesso.
    """
    selector = "ytd-watch-next-secondary-results-renderer ytd-compact-video-renderer a#thumbnail, " \
            "ytd-watch-next-secondary-results-renderer ytd-compact-radio-renderer a#thumbnail, " \
            "ytd-watch-next-secondary-results-renderer ytd-compact-playlist-renderer a#thumbnail"
    elements = driver.find_elements(By.CSS_SELECTOR, selector)
    if i < 0 or i >= len(elements):
        print(f"[click_recommended] Índice {i} fora do intervalo (0 a {len(elements) - 1}).")
        return False
    target = elements[i]
    href = target.get_attribute("href")
    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
        time.sleep(0.3)
        ActionChains(driver).move_to_element(target).pause(0.2).click().perform()
        print(f"[click_recommended] Clicado no índice {i}: {href}")
        return True
    except Exception as e:
        print(f"[click_recommended] Falha ao clicar no índice {i}: {e}")
        return False


def get_video_metadata(video_id_or_url: str) -> Optional[List]:
    """
    Retorna uma lista com, nesta ordem:
    [titulo, descricao, likes, views, comentarios, data_publicacao,
     canal, category_id, idioma, duracao, content_rating]
 
    Retorna None se o vídeo não for encontrado (ex: removido/privado).
 
    Notas:
    - likes pode ser None: alguns canais escondem a contagem de likes
      publicamente (o dado simplesmente não vem na resposta da API).
    - content_rating costuma vir vazio ({}) para a grande maioria dos
      vídeos — só é preenchido quando o uploader define uma classificação
      indicativa explícita (raro).
    - duracao vem no formato ISO 8601 (ex: 'PT4M13S' = 4min13s).
    """
    video_id = _extract_video_id(video_id_or_url)
    youtube = _get_client()
 
    response = youtube.videos().list(
        part="snippet,statistics,contentDetails,status",
        id=video_id,
    ).execute()
 
    items = response.get("items", [])
    if not items:
        print(f"[get_video_metadata] Vídeo não encontrado (removido/privado?): {video_id}")
        return None
 
    item = items[0]
    snippet = item.get("snippet", {})
    statistics = item.get("statistics", {})
    content_details = item.get("contentDetails", {})
 
    titulo = snippet.get("title")
    descricao = snippet.get("description")
    likes = statistics.get("likeCount")  # pode não existir -> None
    views = statistics.get("viewCount")
    comentarios = statistics.get("commentCount")
    data_publicacao = snippet.get("publishedAt")
    canal = snippet.get("channelTitle")
    category_id = snippet.get("categoryId")
    idioma = snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage")
    duracao = content_details.get("duration")
    content_rating = content_details.get("contentRating", {})
 
    return [
        titulo,
        descricao,
        likes,
        views,
        comentarios,
        data_publicacao,
        canal,
        category_id,
        idioma,
        duracao,
        content_rating,
    ]
 

def skip_ad(driver) -> bool:
    skip_selectors = [
        ".ytp-ad-skip-button-modern",
        ".ytp-ad-skip-button",
        ".ytp-skip-ad-button",
    ]
 
    for selector in skip_selectors:
        try:
            btn = driver.find_element(By.CSS_SELECTOR, selector)
            if btn.is_displayed() and btn.is_enabled():
                btn.click()
                print("[skip_ad] Anúncio pulado com sucesso.")
                return True
        except Exception:
            continue
 
    print("[skip_ad] Não foi possível pular (botão ausente/anúncio não pulável ainda).")
    return False



def set_playback_speed_2x(driver) -> bool:
    """
    Define a velocidade de reprodução do vídeo atual para 2x.
    Retorna True se a mudança foi confirmada, False caso contrário.
    """
    try:
        video_el = driver.find_element(By.TAG_NAME, "video")
    except Exception:
        print("[set_playback_speed_2x] Elemento <video> não encontrado.")
        return False
 
    try:
        driver.execute_script("arguments[0].playbackRate = 2.0;", video_el)
        time.sleep(0.2)
        current_rate = driver.execute_script("return arguments[0].playbackRate;", video_el)
        if current_rate == 2.0:
            print("[set_playback_speed_2x] Velocidade ajustada para 2x.")
            return True
        print(f"[set_playback_speed_2x] Velocidade ficou em {current_rate}, não 2x.")
        return False
    except Exception as e:
        print(f"[set_playback_speed_2x] Falha ao ajustar velocidade: {e}")
        return False


def truncated_geometric(p: float, N: int) -> List[float]:
    if not (0 < p <= 1):
        raise ValueError(f"p deve estar em (0, 1], recebido: {p}")
    if N <= 0:
        raise ValueError(f"N deve ser positivo, recebido: {N}")
    probs = []
    for i in range(N):
        prob = ((1 - p) ** i * p) / (1 - (1 - p) ** N)
        probs.append(prob)
    return probs



#fazer funcao para determinar se video chegou ao fim
#funcao para salvar a cada round, nao ao fim da caminhada, e outra para conseguir pick up from there
#enteder porque nao consegue rodar simultaneo e consertar!


def main() -> None:

    print(truncated_geometric(0.63, 5))
    #finally:
        #driver.quit()
        #pass


if __name__ == "__main__":
    main()