# Caminhos para a Radicalização

Código da iniciação científica *Caminhos para a Radicalização*: caminhadas automatizadas no
YouTube com contas de pesquisa logadas, que coletam as recomendações ("a seguir" e home) e
os comentários dos vídeos, e agrupam os vídeos pelo público (comentaristas em comum).

Só o código está aqui. Os dados coletados (caminhadas, comentários, screenshots, notas) não
estão no repositório.

## Organização (pasta `code/`)

| Arquivo | O que faz |
|---|---|
| `caminhada_eleicoes.py` | o programa das caminhadas (`--projeto clusters`, `dynamic`, `hierarquico`, ...) |
| `dinamico.py` | a clusterização dinâmica do projeto `dynamic` (grafo e direções compartilhados) |
| `interesse.py`, `votante.py`, `hierarquia.py` | grupos, redes de comentaristas e a árvore hierárquica |
| `coletor_rapido.py`, `comentarios.py` | coleta de comentários (yt-dlp, sem login) e o cache pseudonimizado |
| `account_cookies.py`, `browser_session.py`, `proxies.py` | navegador (Selenium), login das contas e o proxy de cada conta |
| `grading.py`, `grading_comments.py`, `caracteristicas.py`, `modelos.py` | notas de conteúdo (moral, emoções, ódio, ofensivo, pronomes) |
| `simular.py`, `varrer_p.py`, `comparar_e.py`, `avaliar_clusters.py` | simulação do critério dinâmico com os dados coletados e avaliação dos clusters |
| `visualizar.py` | página interativa com as árvores de clusters |

## Como rodar

```bash
pip install -r requirements.txt
export YOUTUBE_API_KEY=AIzaSyA1xuwlHTW_p_jLWIIYNNNJ3nu8RseSKeM            # chave da YouTube Data API v3 (nunca no código)
cd code
python3 account_cookies.py capture conta1 --email <email>   # login manual de cada conta
python3 caminhada_eleicoes.py --projeto dynamic
```

`code/account_cookies/` (cookies das contas, `perfis.json`, `proxies.json` e a chave dos
pseudônimos) fica só na máquina e está no `.gitignore`.

## Privacidade

Os autores dos comentários são guardados apenas como pseudônimos (HMAC-SHA256 com uma chave
local). O JSON bruto do yt-dlp, que tem os nomes, é apagado assim que é lido.
