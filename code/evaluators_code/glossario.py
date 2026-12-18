# -*- coding: utf-8 -*-
"""
glossario.py  —  EDITE À VONTADE

Como a caminhada eleitoral prepara o texto antes de traduzir (pt -> en) para
dar as notas. O texto ORIGINAL (com emojis etc.) continua guardado intacto em
traducoes/<id>.json e comentarios/<id>.json; isto só muda o que o tradutor lê.

Ordem aplicada:
  1. emojis removidos e pontuação repetida reduzida ("!!!!" -> "!");
  2. PADROES (expressões regulares: risadas, alongamentos...);
  3. OFENSAS e TERMOS: troca a palavra inteira, sem diferenciar maiúsculas,
     antes de traduzir. As mais longas são trocadas primeiro (ex.: "gado
     bolsonarista" antes de "bolsonarista").

Regras para escrever:
  - a chave é a palavra/expressão em português COMO APARECE (com acento);
    plural e feminino precisam de linha própria; chaves TODAS EM MAIÚSCULAS
    (siglas: PT, PL, STF) só trocam se aparecerem em maiúsculas;
  - o valor é o texto em inglês que o modelo deve ler. Nas ofensas, deixe a
    ofensa explícita em inglês ("fucking", "trash", "scum"...): é isso que
    faz o classificador de ódio/raiva perceber;
  - evite palavras com sentido comum além da ofensa (ex.: "gado" sozinho é
    também boi de verdade; "mortadela" é também comida).

Mudar este arquivo cria uma NOVA versão de tradução: os vídeos avaliados
daqui para frente são retraduzidos (uma vez cada); as versões antigas ficam
guardadas no cache e as caminhadas já feitas não mudam.
"""

# ---------------------------------------------------------------------------
# Nomes, siglas e jargão político (o tradutor erra: "bolsonarismo" virava
# "pocket politics", "Alcolumbre" virava "Alcohol")
# ---------------------------------------------------------------------------
import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
TERMOS = {
    "bolsonarismo": "Bolsonarism",
    "bolsonarista": "Bolsonarist",
    "bolsonaristas": "Bolsonarists",
    "antibolsonarismo": "anti-Bolsonarism",
    "lulismo": "Lulism",
    "lulista": "Lula supporter",
    "lulistas": "Lula supporters",
    "petismo": "PT-ism",
    "antipetismo": "anti-PT sentiment",
    "antipetista": "anti-PT voter",
    "petista": "PT supporter",
    "petistas": "PT supporters",
    "PT": "Workers' Party (PT)",
    "PL": "Liberal Party (PL)",
    "centrão": "Centrão (centrist bloc)",
    "STF": "Supreme Court (STF)",
    "Supremo": "Supreme Court",
    "TSE": "Electoral Court (TSE)",
    "Xandão": "Justice Alexandre de Moraes",
    "Alcolumbre": "Senator Alcolumbre",
    "Janja": "Janja (Lula's wife)",
    "Taxad": "Haddad (the taxer)",
    "segundo turno": "runoff election",
    "primeiro turno": "first round of the election",
    "urna": "ballot box",
    "urnas": "ballot boxes",
    "SUS": "public health system (SUS)",
    "Bolsa Família": "Bolsa Família welfare program",
    "isentão": "spineless fence-sitter",
    "isentões": "spineless fence-sitters",
}

# ---------------------------------------------------------------------------
# Ofensas políticas: traduzidas para uma ofensa EXPLÍCITA em inglês
# ---------------------------------------------------------------------------
OFENSAS = {
    "bolsolixo": "fucking Bolsonarist trash",
    "bolsolixos": "fucking Bolsonarist trash",
    "bolsominion": "brainless Bolsonaro minion",
    "bolsominions": "brainless Bolsonaro minions",
    "bolsonazi": "Bolsonaro Nazi",
    "bolsonazis": "Bolsonaro Nazis",
    "bolsotário": "stupid Bolsonarist idiot",
    "bolsotários": "stupid Bolsonarist idiots",
    "bozo": "Bolsonaro the clown",
    "gado bolsonarista": "brainless Bolsonarist cattle",
    "gadolândia": "land of brainless Bolsonarist cattle",
    "minion": "brainless minion",
    "minions": "brainless minions",
    "petralha": "PT thief scum",
    "petralhas": "PT thief scum",
    "petista ladrão": "thieving PT scum",
    "esquerdopata": "psychopathic leftist",
    "esquerdopatas": "psychopathic leftists",
    "esquerdalha": "leftist scum",
    "esquerdista vagabundo": "lazy leftist bum",
    "comunista vagabundo": "lazy communist bum",
    "luladrão": "Lula the thief",
    "lularápio": "Lula the thief",
    "nove dedos": "nine-fingered thief Lula",
    "molusco": "Lula the slug",
    "descondenado": "unconvicted criminal",
    "ladrão de nove dedos": "nine-fingered thief",
    "mortadela": "PT sheep",          # ATENÇÃO: também é comida; tire se der falso positivo
    "mortadelas": "PT sheep",
    "isentão de merda": "fucking spineless fence-sitter",
}

# ---------------------------------------------------------------------------
# Padrões (expressões regulares) aplicados antes dos termos
# ---------------------------------------------------------------------------
PADROES = [
    (r"\b[kK]{3,}\b", "haha"),               # kkkkkk
    (r"\b(?:rs){2,}\b", "lol"),              # rsrsrs
    (r"\b(?:ha|he|hu){3,}\b", "haha"),       # hahaha, hehehe
    (r"([^\W\d_])\1{3,}", r"\1"),           # alongamentos: "Esquerdaaaaa" -> "Esquerda"
]