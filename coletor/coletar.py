#!/usr/bin/env python3
"""
De Olho no Congresso: coletor de dados da Câmara dos Deputados.

Busca na API oficial de Dados Abertos (https://dadosabertos.camara.leg.br):
  - a lista de deputados em exercício;
  - as votações do Plenário (só as nominais, que registram o voto de cada um);
  - o projeto votado em cada votação.
Depois gera os arquivos JSON que o site lê, na pasta site/dados.

Roda só com a biblioteca padrão do Python 3.9+. Variáveis de ambiente opcionais:
  DATA_INICIO        primeiro dia a coletar (padrão: 2023-02-01, início da legislatura)
  ANTHROPIC_API_KEY  se existir, a IA lê o texto completo de cada projeto e escreve um
                     resumo simples, o contexto e "em que pé está"
  MODELO_RESUMO      modelo do resumo (padrão: claude-sonnet-5-5)
  MODELO_SITUACAO    modelo do "em que pé está" (padrão: claude-haiku-5-5)
  MAX_RESUMOS        quantos resumos novos por execução (padrão: 120)
  MAX_SITUACOES      quantos "em que pé está" novos por execução (padrão: 80)
  CAMARA_API         endereço da API (só muda em testes)
"""
import base64
import datetime as dt
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

API = os.environ.get("CAMARA_API", "https://dadosabertos.camara.leg.br/api/v2").rstrip("/")
RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "coletor" / "cache"
RESUMOS = RAIZ / "coletor" / "resumos"
SITUACOES = RESUMOS / "situacao"
# Nomes populares dos projetos, para a busca do site (edite à vontade): {"PEC 221/2019": ["fim da escala 6x1"]}
APELIDOS = {k: v for k, v in (json.loads((RAIZ / "coletor" / "apelidos.json").read_text("utf-8"))
                              if (RAIZ / "coletor" / "apelidos.json").exists() else {}).items() if not k.startswith("_")}
SAIDA = RAIZ / "site" / "dados"
ID_PLENARIO = 180
PAUSA = float(os.environ.get("PAUSA", "0.15"))
INICIO_EXECUCAO = time.time()
TEMPO_MAX = float(os.environ.get("TEMPO_MAX_MIN", "200")) * 60  # o GitHub para o robô em 300 min

# Códigos curtos para cada tipo de voto, para os arquivos ficarem pequenos.
CODIGO_VOTO = {"sim": "S", "não": "N", "nao": "N", "abstenção": "A", "abstencao": "A",
               "obstrução": "O", "obstrucao": "O", "artigo 17": "P"}
TIPOS_DE_PROJETO = ["PEC", "PLP", "PL", "MPV", "PLV", "PDL", "PRC"]


def log(*a):
    print(*a, flush=True)


def get(caminho, params=None, tentativas=4):
    """GET na API com novas tentativas em caso de falha temporária."""
    url = caminho if caminho.startswith("http") else API + caminho
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    for n in range(tentativas):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "User-Agent": "DeOlhoNoCongresso/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                time.sleep(PAUSA)
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                log(f"  aviso: {e.code} em {url}")
                return None
            espera = 2 ** n * 3
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, OSError, json.JSONDecodeError):
            # conexão caiu no meio, resposta cortada, tempo esgotado...: tenta de novo
            espera = 2 ** n * 3
        log(f"  falhou, tentando de novo em {espera}s: {url}")
        time.sleep(espera)
    raise RuntimeError(f"A API não respondeu: {url}")


def paginado(caminho, params):
    """Percorre todas as páginas de uma lista da API."""
    dados, url, p = [], caminho, dict(params)
    while url:
        resp = get(url, p)
        if not resp:
            break
        dados += resp.get("dados", [])
        url = next((l["href"] for l in resp.get("links", []) if l.get("rel") == "next"), None)
        p = None  # o link "next" já traz os parâmetros
    return dados


def ler(caminho, padrao=None):
    try:
        return json.loads(Path(caminho).read_text("utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def gravar(caminho, obj):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), "utf-8")


def fmt_data(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else (d or "")


def meses(inicio, fim):
    """Janelas de um mês: a API recusa intervalos de datas longos."""
    a = inicio
    while a <= fim:
        prox = (a.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        yield a, min(prox - dt.timedelta(days=1), fim)
        a = prox


# ---------------------------------------------------------------- coleta

def coletar_deputados():
    log("Buscando deputados em exercício...")
    lista = paginado("/deputados", {"itens": 100, "ordem": "ASC", "ordenarPor": "nome"})
    return [{"id": d["id"], "nome": d.get("nome", ""), "partido": d.get("siglaPartido", ""),
             "uf": d.get("siglaUf", ""), "foto": d.get("urlFoto", ""), "email": d.get("email") or ""}
            for d in lista]


def tipo_da_votacao(descricao):
    """Separa a votação do texto do projeto das votações de requerimentos e de destaques.
    Cuidado com falsos sinais: "Proposta de Emenda à Constituição" não é emenda de Plenário,
    e "ressalvados os destaques" aparece na votação do texto principal."""
    t = (descricao or "").lower()
    t = re.sub(r"ressalvad[oa]s? (os |o |as |a )?destaques?", "", t)
    t = t.replace("proposta de emenda à constituição", "pec").replace("proposta de emenda a constituição", "pec")
    if "requerimento" in t:
        return "requerimento"
    if ("mantido o texto" in t or "destaque" in t or "dvs" in t or "suprimid" in t
            or re.search(r"\bemendas? (de plenário|n\s*[º°o.])", t)):
        return "destaque"
    return "principal"


def proposicao_principal(detalhe):
    """Escolhe o projeto de lei de que a votação trata, se houver um."""
    candidatas = (detalhe.get("proposicoesAfetadas") or []) + (detalhe.get("objetosPossiveis") or [])
    for sigla in TIPOS_DE_PROJETO:
        for p in candidatas:
            if p.get("siglaTipo") == sigla and p.get("ano"):
                return p
    return candidatas[0] if candidatas else None


def coletar_votacao(item):
    """Baixa detalhes e votos de uma votação e guarda no cache."""
    vid = item["id"]
    arq = CACHE / "votacoes" / f"{vid}.json"
    if arq.exists():
        return ler(arq)
    votos = get(f"/votacoes/{vid}/votos") or {}
    votos = votos.get("dados", [])
    registro = {"id": vid, "data": item.get("data"), "hora": item.get("dataHoraRegistro"),
                "descricao": item.get("descricao", ""), "aprovacao": item.get("aprovacao"),
                "nominal": bool(votos), "votos": [], "prop": None}
    if votos:
        detalhe = (get(f"/votacoes/{vid}") or {}).get("dados", {})
        p = proposicao_principal(detalhe)
        if p:
            registro["prop"] = {"id": p.get("id"), "sigla": p.get("siglaTipo"), "numero": p.get("numero"),
                                "ano": p.get("ano"), "ementa": p.get("ementa", "")}
        for v in votos:
            dep = v.get("deputado_") or v.get("deputado") or {}
            cod = CODIGO_VOTO.get((v.get("tipoVoto") or "").strip().lower())
            if dep.get("id") and cod:
                registro["votos"].append([dep["id"], cod, dep.get("nome", ""),
                                          dep.get("siglaPartido", ""), dep.get("siglaUf", "")])
    # Votações de hoje podem ainda mudar: só entram no cache no dia seguinte.
    if (registro["data"] or "") < dt.date.today().isoformat():
        gravar(arq, registro)
    return registro


def coletar_votacoes(inicio, fim):
    todas = []
    for a, b in meses(inicio, fim):
        log(f"Votações do Plenário de {a} a {b}...")
        try:
            lista = paginado("/votacoes", {"idOrgao": ID_PLENARIO, "dataInicio": a.isoformat(),
                                           "dataFim": b.isoformat(), "itens": 200,
                                           "ordem": "ASC", "ordenarPor": "dataHoraRegistro"})
        except RuntimeError as e:
            log(f"  pulando este mês por enquanto: {e}")
            lista = [ler(f) for f in sorted((CACHE / "votacoes").glob("*.json"))
                     if (ler(f) or {}).get("data", "")[:7] == a.isoformat()[:7]]
            todas += [x for x in lista if x]
            continue
        novas = sum(1 for i in lista if not (CACHE / "votacoes" / f"{i['id']}.json").exists())
        log(f"  {len(lista)} votações ({novas} novas)")
        for i in lista:
            if time.time() - INICIO_EXECUCAO > TEMPO_MAX:
                log("  tempo máximo desta execução atingido: o resto fica para a próxima.")
                return todas
            try:
                todas.append(coletar_votacao(i))
            except RuntimeError as e:  # uma votação com problema não derruba a coleta
                log(f"  pulando {i['id']} por enquanto: {e}")
    return todas


def coletar_projeto(pid, recente=True):
    """Detalhes, autores e tramitação de um projeto. Projetos votados nos últimos
    6 meses são atualizados todo dia; os mais antigos, uma vez por semana."""
    arq = CACHE / "proposicoes" / f"{pid}.json"
    validade = 20 * 3600 if recente else 7 * 86400
    if arq.exists() and (time.time() - arq.stat().st_mtime) < validade:
        cache = ler(arq)
        if cache and "textoAprovado" in cache:
            return cache
    d = (get(f"/proposicoes/{pid}") or {}).get("dados")
    if not d:
        return ler(arq)
    st = d.get("statusProposicao") or {}
    autores = (get(f"/proposicoes/{pid}/autores") or {}).get("dados", [])
    aprovado = texto_aprovado(pid)
    tram = (get(f"/proposicoes/{pid}/tramitacoes") or {}).get("dados", [])
    tram.sort(key=lambda t: (t.get("dataHora") or "", t.get("sequencia") or 0))
    proj = {"id": pid, "sigla": d.get("siglaTipo"), "numero": d.get("numero"), "ano": d.get("ano"),
            "ementa": d.get("ementa", ""), "ementaDetalhada": d.get("ementaDetalhada") or "",
            "palavras": d.get("keywords") or "", "texto": d.get("urlInteiroTeor") or "",
            "apresentacao": (d.get("dataApresentacao") or "")[:10],
            "situacao": st.get("descricaoSituacao") or "", "tramitacao": st.get("descricaoTramitacao") or "",
            "despacho": st.get("despacho") or "", "orgaoAtual": st.get("siglaOrgao") or "",
            "regime": st.get("regime") or "", "dataStatus": (st.get("dataHora") or "")[:10],
            "textoAprovado": aprovado[0], "tipoTextoAprovado": aprovado[1],
            "autores": [{"nome": a.get("nome", ""), "tipo": a.get("tipo", "")} for a in autores[:5]],
            "nAutores": len(autores),
            "historico": [{"data": (t.get("dataHora") or "")[:10], "orgao": t.get("siglaOrgao") or "",
                           "texto": t.get("descricaoTramitacao") or "", "despacho": (t.get("despacho") or "")[:400]}
                          for t in tram[-8:]]}
    gravar(arq, proj)
    return proj


# Documentos que trazem o texto que foi de fato votado, do melhor para o pior:
# redação final, emenda aglutinativa substitutiva, substitutivo adotado, substitutivo.
PREFERENCIA_TEXTO = ["RDF", "EMA", "SBT-A", "SBT"]
NOMES_TEXTO = {"RDF": "redação final aprovada", "EMA": "emenda aglutinativa substitutiva (texto que substituiu o original)",
               "SBT-A": "substitutivo adotado", "SBT": "substitutivo do relator"}


def texto_aprovado(pid):
    """Procura, entre os documentos ligados ao projeto, o texto que foi votado.
    O texto original muitas vezes muda bastante até a votação (ex.: a PEC do fim da 6x1
    foi apresentada com 36 horas e aprovada com 40)."""
    try:
        rel = (get(f"/proposicoes/{pid}/relacionadas") or {}).get("dados", [])
    except RuntimeError:
        return None, None
    for sigla in PREFERENCIA_TEXTO:
        docs = sorted((r for r in rel if r.get("siglaTipo") == sigla), key=lambda r: r.get("id", 0), reverse=True)
        for doc in docs[:2]:
            try:
                det = (get(f"/proposicoes/{doc['id']}") or {}).get("dados") or {}
            except RuntimeError:
                continue
            if det.get("urlInteiroTeor"):
                return det["urlInteiroTeor"], sigla
    return None, None


def etapa_do_projeto(proj):
    """Em que fase o projeto está, pelos textos oficiais de situação."""
    s = " ".join([proj.get("situacao", ""), proj.get("tramitacao", ""), proj.get("despacho", "")]).lower()
    if "transformad" in s and ("lei" in s or "norma" in s) or "promulgad" in s:
        return "lei"
    if "vetad" in s and "total" in s:
        return "vetado"
    if "arquivad" in s or "retirad" in s or "prejudicad" in s:
        return "arquivado"
    if "sanção" in s or "sancao" in s or "promulgação" in s:
        return "sancao"
    if "senado" in s:
        return "senado"
    return "camara"


# ---------------------------------------------------------------- IA (opcional)

def config_modelo(modelo, max_tokens):
    """Os modelos novos pensam antes de responder, e esse pensamento conta no max_tokens.
    Para resumos não precisamos disso: desligamos o pensamento prévio e deixamos folga."""
    if "sonnet-5-5" in modelo:
        return {"max_tokens": max(max_tokens, 4000), "thinking": {"type": "between_tools"},
                "output_config": {"effort": "medium"}}
    if "haiku-5-5" in modelo:
        return {"max_tokens": max(max_tokens, 2000), "thinking": {"type": "disabled"},
                "output_config": {"effort": "medium"}}
    return {"max_tokens": max(max_tokens, 8000)}


def chamar_claude(conteudo, modelo, max_tokens=1500):
    chave = os.environ.get("ANTHROPIC_API_KEY")

    def enviar(extra):
        corpo = json.dumps({"model": modelo, **extra,
                            "messages": [{"role": "user", "content": conteudo}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=corpo, method="POST", headers={
            "x-api-key": chave, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=240) as r:
            return json.loads(r.read())

    try:
        resp = enviar(config_modelo(modelo, max_tokens))
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        # Configuração recusada por este modelo: tenta só com bastante espaço de resposta.
        log(f"  aviso: a API recusou a configuração ({e.read()[:200]!r}); tentando sem ela")
        resp = enviar({"max_tokens": max(max_tokens, 8000)})
    texto = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    inicio = texto.find("{")
    if inicio < 0:
        raise ValueError(f"resposta sem JSON (stop_reason={resp.get('stop_reason')}, "
                         f"blocos={[b.get('type') for b in resp.get('content', [])]}, texto={texto[:120]!r})")
    try:
        # raw_decode lê só o primeiro objeto JSON e ignora o que vier depois dele
        return json.JSONDecoder().raw_decode(texto[inicio:])[0]
    except json.JSONDecodeError:
        return consertar_json(texto[inicio:])


def consertar_json(txt):
    """Conserta o erro mais comum: aspas duplas dentro de um texto ("fim da "6x1""),
    trocando-as por aspas simples. Só mexe em aspas que não abrem nem fecham um valor."""
    saida, dentro = [], False
    for i, c in enumerate(txt):
        if c == '"' and (i == 0 or txt[i - 1] != "\\"):
            if not dentro:
                dentro = True
            else:
                resto = txt[i + 1:].lstrip()
                if resto[:1] in (",", "}", "]", ":"):
                    dentro = False
                else:
                    saida.append("'")
                    continue
        saida.append(c)
    return json.JSONDecoder().raw_decode("".join(saida))[0]


def baixar_pdf(url, limite=3 * 1024 * 1024):
    """Baixa o texto completo do projeto (PDF). Devolve None se não der."""
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DeOlhoNoCongresso/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            dados = r.read(limite + 1)
        if len(dados) > limite or not dados.startswith(b"%PDF"):
            return None
        return dados
    except Exception as e:
        log(f"  não baixou o texto completo ({e})")
        return None


PEDIDO_RESUMO = """Você escreve para um app apartidário que explica projetos do Congresso brasileiro para qualquer pessoa, inclusive quem nunca acompanhou política.

Leia o texto completo do projeto (quando anexado) e os dados abaixo. Explique o que ele faz NA PRÁTICA, para a vida das pessoas.
Regras:
- Se a ementa só diz "Altera a Lei nº X", descubra no texto o que muda de verdade e diga isso em palavras simples. Pode explicar do que trata a lei alterada.
- Linguagem de conversa, frases curtas, sem juridiquês. Se precisar usar um termo técnico, explique entre parênteses.
- Não invente números, prazos ou valores que não estejam no texto. Sem opinião e sem adjetivos de valor.
- "a_favor" e "contra" devem trazer argumentos que os dois lados realmente usam sobre este tipo de medida, com o mesmo cuidado e tamanho.

Projeto: {sigla} {numero}/{ano} (apresentado em {apresentacao})
Autoria: {autoria}
Ementa oficial: {ementa}
Ementa detalhada: {ementaDetalhada}
Palavras-chave: {palavras}
Votações no Plenário da Câmara: {votacoes}

Responda APENAS com um JSON válido neste formato. Dentro dos textos, use aspas simples ('assim'), nunca aspas duplas:
{{"titulo": "título claro do que o projeto faz, até 70 caracteres, sem número de lei",
  "resumo": "o que o projeto faz e para quê, em 2 ou 3 frases simples",
  "contexto": "por que esse assunto está em discussão: como é hoje e qual problema o projeto quer resolver, em 2 ou 3 frases",
  "muda": ["até 4 mudanças práticas, cada uma em uma frase curta"],
  "quem_afeta": "quem é mais afetado, em 1 frase",
  "a_favor": "o principal argumento de quem defende, em 1 ou 2 frases",
  "contra": "a principal crítica ou preocupação de quem se opõe, em 1 ou 2 frases",
  "apelidos": ["até 4 nomes ou expressões curtas pelas quais as pessoas procurariam este assunto, ex.: 'fim da escala 6x1', 'jornada de trabalho'"]}}"""


def gerar_resumo(proj, votacoes_txt):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    autoria = ", ".join(f"{a['nome']} ({a['tipo']})" for a in proj.get("autores", [])) or "não informada"
    if proj.get("nAutores", 0) > 5:
        autoria += f" e mais {proj['nAutores'] - 5}"
    texto = PEDIDO_RESUMO.format(autoria=autoria, votacoes=votacoes_txt or "nenhuma", **{
        k: proj.get(k, "") for k in ("sigla", "numero", "ano", "apresentacao", "ementa", "ementaDetalhada", "palavras")})
    fonte = "aprovado" if proj.get("textoAprovado") else "original"
    pdf = baixar_pdf(proj.get("textoAprovado")) or None
    if pdf is None:
        fonte = "original"
        pdf = baixar_pdf(proj.get("texto"))
    nota = ""
    if fonte == "aprovado":
        nota = (f"\n\nO documento anexado é a {NOMES_TEXTO.get(proj.get('tipoTextoAprovado'), 'versão votada')}: "
                  "é o texto que os deputados aprovaram. Descreva ESTE texto, não a proposta original.")
    else:
        nota = ("\n\nO documento anexado é o texto ORIGINAL apresentado. Se as votações citarem "
                  "substitutivo, emenda aglutinativa ou redação final, o texto aprovado pode ser diferente: "
                  "nesse caso não afirme números ou prazos do original como se fossem os aprovados, e diga que "
                  "o texto foi modificado durante a votação.")
    modelo = os.environ.get("MODELO_RESUMO", "claude-sonnet-5-5")
    tentativas = [True, False] if pdf else [False]
    for com_pdf in tentativas:
        conteudo = ([{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                     "data": base64.b64encode(pdf).decode()}}] if com_pdf else [])
        conteudo.append({"type": "text", "text": texto + (nota if com_pdf else
                         "\n\nVocê só tem a ementa e os dados acima, não o texto. Se as votações citarem substitutivo "
                         "ou emenda aglutinativa, diga que o texto foi modificado durante a votação.")})
        try:
            js = chamar_claude(conteudo, modelo)
            return {"titulo": str(js.get("titulo", ""))[:90], "resumo": js.get("resumo", ""),
                    "contexto": js.get("contexto", ""), "muda": [str(x) for x in js.get("muda", [])][:4],
                    "quem_afeta": js.get("quem_afeta", ""), "a_favor": js.get("a_favor", ""),
                    "contra": js.get("contra", ""), "leu_texto_completo": com_pdf,
                    "apelidos": [str(x) for x in js.get("apelidos", [])][:4],
                    "revisado": False, "fonte": "ia", "versao": 3, "texto_base": fonte if com_pdf else "ementa"}
        except Exception as e:  # um resumo que falha não deve parar a coleta
            log(f"  resumo falhou para {proj['id']} ({'com' if com_pdf else 'sem'} texto completo): {e}")
    return None


def resumo_do_projeto(proj, votacoes_txt, orcamento):
    """Resumo salvo em coletor/resumos/<id>.json. Para revisar, edite o arquivo e mude
    "revisado" para true: a coleta nunca sobrescreve um resumo revisado. Resumos de IA
    de uma versão antiga (sem contexto) são refeitos."""
    arq = RESUMOS / f"{proj['id']}.json"
    r = ler(arq)
    if r and (r.get("revisado") or r.get("versao", 1) >= 3
              or (r.get("versao") == 2 and not proj.get("textoAprovado"))):
        return r
    if orcamento[0] > 0 and os.environ.get("ANTHROPIC_API_KEY"):
        orcamento[0] -= 1
        novo = gerar_resumo(proj, votacoes_txt)
        if novo:
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps(novo, ensure_ascii=False, indent=2), "utf-8")  # legível para revisar
            return novo
    return r


PEDIDO_SITUACAO = """Você explica, para qualquer pessoa, em que pé está um projeto no Congresso brasileiro.
Use só os dados abaixo. Linguagem simples, sem siglas sem explicar (CCJC = Comissão de Constituição e Justiça, etc.), sem opinião.

Projeto: {sigla} {numero}/{ano}: {ementa}
Situação oficial: {situacao}
Fase calculada: {etapa}
Votações no Plenário da Câmara: {votacoes}
Últimas movimentações (da mais antiga para a mais recente):
{historico}

Responda APENAS com um JSON: {{"texto": "2 ou 3 frases: onde o projeto está agora, o que já aconteceu de importante e qual é o próximo passo"}}"""

NOMES_ETAPA = {"camara": "ainda na Câmara", "senado": "no Senado", "sancao": "esperando sanção do Presidente",
               "lei": "virou lei", "vetado": "vetado", "arquivado": "arquivado"}


def situacao_do_projeto(proj, etapa, votacoes_txt, orcamento):
    """Texto simples de "em que pé está". É refeito quando a tramitação muda."""
    hist = proj.get("historico", [])
    assinatura = f"{proj.get('situacao')}|{hist[-1]['data'] if hist else ''}|{len(hist)}"
    arq = SITUACOES / f"{proj['id']}.json"
    s = ler(arq)
    if s and (s.get("assinatura") == assinatura or s.get("revisado")):
        return s
    if orcamento[0] > 0 and os.environ.get("ANTHROPIC_API_KEY"):
        orcamento[0] -= 1
        linhas = "\n".join(f"- {h['data']} ({h['orgao']}): {h['texto']}. {h['despacho']}" for h in hist) or "sem dados"
        try:
            js = chamar_claude(PEDIDO_SITUACAO.format(
                etapa=NOMES_ETAPA.get(etapa, etapa), votacoes=votacoes_txt or "nenhuma", historico=linhas,
                **{k: proj.get(k, "") for k in ("sigla", "numero", "ano", "ementa", "situacao")}),
                os.environ.get("MODELO_SITUACAO", "claude-haiku-5-5"), max_tokens=400)
            novo = {"texto": js.get("texto", ""), "assinatura": assinatura, "fonte": "ia", "revisado": False}
            gravar(arq, novo)
            return novo
        except Exception as e:
            log(f"  situação falhou para {proj['id']}: {e}")
    return s if s and s.get("revisado") else None


# ---------------------------------------------------------------- temas e projetos apresentados

TIPOS_AUTORIA = ["PL", "PLP", "PEC", "PDL"]


def trimestres(inicio, fim):
    """Janelas de 3 meses: a busca de proposições recusa intervalos maiores."""
    a = dt.date(inicio.year, 3 * ((inicio.month - 1) // 3) + 1, 1)
    while a <= fim:
        m = a.month + 3
        prox = dt.date(a.year + (m > 12), (m - 1) % 12 + 1, 1)
        yield f"{a.year}-{(a.month - 1) // 3 + 1}", max(a, inicio), min(prox - dt.timedelta(days=1), fim)
        a = prox


def coletar_autoria(deputados, inicio):
    """Projetos (PL, PLP, PEC, PDL) que cada deputado apresentou ou assinou junto.
    É coletado aos poucos: cada execução faz no máximo MAX_CHAMADAS_AUTORIA chamadas,
    começando pelos deputados com dados mais antigos. Trimestres que já acabaram há
    mais de um mês não são buscados de novo."""
    arq = CACHE / "autoria.json"
    aut = ler(arq, {})
    limite = int(os.environ.get("MAX_CHAMADAS_AUTORIA", "1200"))
    hoje = dt.date.today()
    chamadas, completos = 0, 0
    fila = sorted(deputados, key=lambda d: aut.get(str(d["id"]), {}).get("ts", 0))
    for d in fila:
        reg = aut.setdefault(str(d["id"]), {"ts": 0, "q": {}, "buscado": {}})
        parou = False
        for chave, a, b in trimestres(inicio, hoje):
            buscado = reg["buscado"].get(chave)
            if buscado and dt.date.fromisoformat(buscado) - b > dt.timedelta(days=31):
                continue  # trimestre fechado e já coletado
            if buscado == hoje.isoformat():
                continue
            if chamadas >= limite or time.time() - INICIO_EXECUCAO > TEMPO_MAX:
                parou = True
                break
            try:
                lista = paginado("/proposicoes", {"idDeputadoAutor": d["id"], "siglaTipo": ",".join(TIPOS_AUTORIA),
                                                  "dataApresentacaoInicio": a.isoformat(),
                                                  "dataApresentacaoFim": b.isoformat(), "itens": 100})
            except RuntimeError as e:
                log(f"  autoria de {d['id']} ({chave}) fica para depois: {e}")
                parou = True
                break
            chamadas += 1 + len(lista) // 100
            reg["q"][chave] = [[p["id"], p.get("siglaTipo"), p.get("numero"), p.get("ano"), (p.get("ementa") or "")[:160]]
                               for p in lista if p.get("siglaTipo") in TIPOS_AUTORIA]
            reg["buscado"][chave] = hoje.isoformat()
        if not parou:
            reg["ts"] = time.time()
            completos += 1
        if chamadas >= limite:
            break
    gravar(arq, aut)
    faltam = sum(1 for d in deputados if not aut.get(str(d["id"]), {}).get("ts"))
    log(f"Projetos apresentados: {completos} deputados atualizados ({chamadas} chamadas); faltam {faltam}.")
    return aut


def coletar_temas(ids_prioritarios, ids_resto):
    """Temas oficiais da Câmara (Saúde, Educação...) de cada projeto. Guardado para sempre."""
    arq = CACHE / "temas.json"
    temas = ler(arq, {})
    limite = int(os.environ.get("MAX_TEMAS", "1500"))
    n = 0
    vistos = set()
    for pid in list(ids_prioritarios) + list(ids_resto):
        k = str(pid)
        if k in temas or k in vistos:
            continue
        vistos.add(k)
        if n >= limite or time.time() - INICIO_EXECUCAO > TEMPO_MAX:
            break
        try:
            dados = (get(f"/proposicoes/{pid}/temas") or {}).get("dados", [])
        except RuntimeError:
            continue
        temas[k] = [t.get("tema") for t in dados if t.get("tema")]
        n += 1
    gravar(arq, temas)
    log(f"Temas: {n} projetos novos ({len(temas)} no total).")
    return temas


# ---------------------------------------------------------------- perfis de partido, estado e deputado

def slug(txt):
    return re.sub(r"[^a-z0-9]+", "-", (txt or "").lower()).strip("-") or "sem-partido"


def top(contador, n=6):
    return [[k, v] for k, v in contador.most_common(n)]


PEDIDO_PERFIL = """Você escreve para um app apartidário que mostra o que os grupos de deputados federais fazem na Câmara.
Escreva um resumo DESCRITIVO de 3 frases sobre o grupo abaixo, usando só os números dados.
Regras obrigatórias:
- Descreva o que o grupo FEZ: temas dos projetos que apresentou, temas das votações em que a maioria votou a favor ou contra, presença.
- Não diga o que o grupo "defende", "acredita", "luta por" ou "é contra". Não use adjetivos de valor (bom, ruim, progressista, conservador, radical etc.).
- Não compare o grupo com outros de forma elogiosa ou crítica.
- Linguagem simples, como numa conversa.

Grupo: {nome}
Dados (JSON): {dados}

Responda APENAS com um JSON: {{"texto": "as 3 frases"}}"""


def texto_do_perfil(tipo, chave, nome, dados, orcamento):
    """Resumo descritivo feito pela IA, refeito uma vez por semana."""
    semana = dt.date.today().strftime("%G-%V")
    arq = RESUMOS / "perfil" / f"{tipo}-{chave}.json"
    r = ler(arq)
    if r and (r.get("revisado") or r.get("semana") == semana):
        return r.get("texto", "")
    if orcamento[0] > 0 and os.environ.get("ANTHROPIC_API_KEY"):
        orcamento[0] -= 1
        try:
            js = chamar_claude(PEDIDO_PERFIL.format(nome=nome, dados=json.dumps(dados, ensure_ascii=False)),
                               os.environ.get("MODELO_SITUACAO", "claude-haiku-5-5"), max_tokens=500)
            gravar(arq, {"texto": js.get("texto", ""), "semana": semana, "fonte": "ia", "revisado": False})
            return js.get("texto", "")
        except Exception as e:
            log(f"  texto do perfil {tipo} {chave} falhou: {e}")
    return (r or {}).get("texto", "")


def montar_perfis(deputados_saida, nominais, lista_votacoes, por_dep, temas, aut):
    info = {v["id"]: v for v in lista_votacoes}
    principais = [v for v in nominais if info[v["id"]]["tipo"] == "principal" and info[v["id"]]["aprovacao"] in (0, 1)]
    temas_de = lambda pid: temas.get(str(pid), []) if pid else []

    # Resultado do projeto no Plenário: a última votação do texto principal.
    resultado_proj = {}
    for v in principais:
        i = info[v["id"]]
        if i["prop"]:
            resultado_proj[i["prop"]] = i["aprovacao"]

    def vazio():
        return {"votacoes": 0, "S": 0, "N": 0, "com_resultado": 0, "tema_S": Counter(), "tema_N": Counter(),
                "ex_S": {}, "ex_N": {}, "maiorias": {}}

    grupos = {"partido": {}, "uf": {}}
    for v in principais:
        i = info[v["id"]]
        ts = temas_de(i["prop"])
        for tipo, pos in (("partido", 3), ("uf", 4)):
            cont = {}
            for reg in v["votos"]:
                if reg[1] in "SN":
                    cont.setdefault(reg[pos], Counter())[reg[1]] += 1
            for g, c in cont.items():
                if c["S"] == c["N"]:
                    continue
                m = "S" if c["S"] > c["N"] else "N"
                r = grupos[tipo].setdefault(g, vazio())
                r["votacoes"] += 1
                r[m] += 1
                r["com_resultado"] += (m == "S") == (i["aprovacao"] == 1)
                r["maiorias"][v["id"]] = m
                for t in ts:
                    r["tema_" + m][t] += 1
                    ex = r["ex_" + m].setdefault(t, [])
                    if len(ex) < 3:
                        ex.append(v["id"])

    def apresentados(dep_ids):
        props = {}
        for did in dep_ids:
            for q in aut.get(str(did), {}).get("q", {}).values():
                for p in q:
                    props[p[0]] = p
        agenda = Counter(t for pid in props for t in temas_de(pid))
        votados = [pid for pid in props if pid in resultado_proj]
        return {"total": len(props), "por_tipo": dict(Counter(p[1] for p in props.values())),
                "votados": len(votados), "aprovados": sum(1 for p in votados if resultado_proj[p] == 1),
                "rejeitados": sum(1 for p in votados if resultado_proj[p] == 0),
                "agenda": top(agenda, 8), "com_tema": sum(1 for pid in props if str(pid) in temas)}, props

    def afinidade(tipo, g):
        meus = grupos[tipo][g]["maiorias"]
        lista = []
        for outro, r in grupos[tipo].items():
            if outro == g:
                continue
            comuns = [vid for vid in meus if vid in r["maiorias"]]
            if len(comuns) >= 10:
                lista.append([outro, round(100 * sum(meus[x] == r["maiorias"][x] for x in comuns) / len(comuns))])
        lista.sort(key=lambda x: -x[1])
        return {"mais": lista[:4], "menos": lista[::-1][:4]}

    orc = [int(os.environ.get("MAX_PERFIS", "60"))]
    for tipo, campo, pasta in (("partido", "partido", "partido"), ("uf", "uf", "estado")):
        resumo_lista = []
        nomes = sorted({d[campo] for d in deputados_saida if d[campo]})
        for g in nomes:
            membros = [d for d in deputados_saida if d[campo] == g]
            pres = [d["presenca"] for d in membros if d["presenca"] is not None]
            r = grupos[tipo].get(g, vazio())
            ap, _ = apresentados([d["id"] for d in membros])
            chave = slug(g) if tipo == "partido" else g
            dados = {
                "nome": g, "chave": chave, "deputados": len(membros),
                "presenca": round(sum(pres) / len(pres)) if pres else None,
                "votacoes": r["votacoes"], "maioria_sim": r["S"], "maioria_nao": r["N"],
                "com_resultado": round(100 * r["com_resultado"] / r["votacoes"]) if r["votacoes"] else None,
                "temas_a_favor": [[t, n, r["ex_S"].get(t, [])] for t, n in r["tema_S"].most_common(6)],
                "temas_contra": [[t, n, r["ex_N"].get(t, [])] for t, n in r["tema_N"].most_common(6)],
                "apresentados": ap, "afinidade": afinidade(tipo, g) if g in grupos[tipo] else {"mais": [], "menos": []},
                "membros": [d["id"] for d in sorted(membros, key=lambda d: d["nome"])],
            }
            if tipo == "uf":
                dados["partidos"] = top(Counter(d["partido"] for d in membros), 30)
            base_ia = {k: dados[k] for k in ("deputados", "presenca", "votacoes", "maioria_sim", "maioria_nao")}
            base_ia["temas_votou_a_favor"] = [x[:2] for x in dados["temas_a_favor"]]
            base_ia["temas_votou_contra"] = [x[:2] for x in dados["temas_contra"]]
            base_ia["projetos_apresentados"] = {k: ap[k] for k in ("total", "votados", "aprovados", "rejeitados", "agenda")}
            nome = f"Partido {g}" if tipo == "partido" else f"Bancada de {NOMES_UF.get(g, g)} na Câmara"
            dados["texto"] = texto_do_perfil(tipo, chave, nome, base_ia, orc) if r["votacoes"] else ""
            gravar(SAIDA / pasta / f"{chave}.json", dados)
            resumo_lista.append({k: dados[k] for k in ("nome", "chave", "deputados", "presenca", "votacoes",
                                                        "maioria_sim", "com_resultado")}
                                | {"apresentados": ap["total"], "aprovados": ap["aprovados"],
                                   "tema": (dados["apresentados"]["agenda"] or dados["temas_a_favor"] or [[""]])[0][0]})
        gravar(SAIDA / ("partidos.json" if tipo == "partido" else "estados.json"), resumo_lista)

    # Deputados: temas em que votou a favor/contra e projetos que apresentou.
    for d in deputados_saida:
        cs, cn, ex = Counter(), Counter(), {}
        for vid, cod in por_dep.get(d["id"], []):
            i = info.get(vid)
            if not i or i["tipo"] != "principal" or cod not in "SN":
                continue
            for t in temas_de(i["prop"]):
                (cs if cod == "S" else cn)[t] += 1
        ap, props = apresentados([d["id"]])
        ultimos = sorted(props.values(), key=lambda p: p[0], reverse=True)[:15]
        extra = {"temas_a_favor": top(cs), "temas_contra": top(cn), "apresentados": ap,
                 "ultimos_projetos": [{"id": p[0], "nome": f"{p[1]} {p[2]}/{p[3]}", "ementa": p[4],
                                       "resultado": resultado_proj.get(p[0])} for p in ultimos],
                 "autoria_completa": bool(aut.get(str(d["id"]), {}).get("ts"))}
        arq = SAIDA / "deputado" / f"{d['id']}.json"
        atual = ler(arq, {})
        gravar(arq, {**atual, **extra})
        d["apresentados"] = ap["total"]


NOMES_UF = {"AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará",
            "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais",
            "MS": "Mato Grosso do Sul", "MT": "Mato Grosso", "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco",
            "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RO": "Rondônia",
            "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo",
            "TO": "Tocantins"}


# ---------------------------------------------------------------- arquivos do site

def montar_saida(deputados, votacoes, aut=None):
    nominais = [v for v in votacoes if v and v.get("nominal")]
    nominais.sort(key=lambda v: v.get("hora") or v.get("data") or "")
    em_exercicio = {d["id"] for d in deputados}

    # Primeira votação registrada de cada deputado: antes disso ele não estava no cargo.
    primeira = {}
    pessoas = {}
    for i, v in enumerate(nominais):
        for dep_id, _cod, nome, partido, uf in v["votos"]:
            primeira.setdefault(dep_id, i)
            pessoas[dep_id] = [nome, partido, uf]
    for d in deputados:
        pessoas[d["id"]] = [d["nome"], d["partido"], d["uf"]]

    por_dep = {d["id"]: [] for d in deputados}
    alinhado = {d["id"]: [0, 0] for d in deputados}  # [votos Sim/Não, iguais à maioria do partido]
    lista_votacoes, projetos = [], {}
    orcamento = [int(os.environ.get("MAX_RESUMOS", "120"))]

    for i, v in enumerate(nominais):
        mapa = {dep_id: cod for dep_id, cod, *_ in v["votos"]}
        placar = {"S": 0, "N": 0, "A": 0, "O": 0}
        for cod in mapa.values():
            if cod in placar:
                placar[cod] += 1
        # Voto da maioria de cada partido (Sim ou Não), para medir quem segue o partido.
        contagem = {}
        for dep_id, cod, _n, partido, _uf in v["votos"]:
            if cod in "SN":
                contagem.setdefault(partido, {"S": 0, "N": 0})[cod] += 1
        maioria = {pt: ("S" if c["S"] > c["N"] else "N") for pt, c in contagem.items() if c["S"] != c["N"]}
        partido_de = {dep_id: partido for dep_id, _c, _n, partido, _uf in v["votos"]}
        lista_aus = []
        for dep_id in em_exercicio:
            if i < primeira.get(dep_id, len(nominais)):
                continue  # ainda não tinha assumido
            cod = mapa.get(dep_id, "X")
            if cod == "X":
                lista_aus.append(dep_id)
            por_dep[dep_id].append([v["id"], cod])
            m = maioria.get(partido_de.get(dep_id))
            if m and cod in "SN":
                alinhado[dep_id][0] += 1
                alinhado[dep_id][1] += cod == m
        ausentes = len(lista_aus)
        p = v.get("prop") or {}
        item = {"id": v["id"], "data": v["data"], "descricao": v["descricao"], "aprovacao": v["aprovacao"],
                "tipo": tipo_da_votacao(v["descricao"]), "placar": placar, "ausentes": ausentes,
                "prop": p.get("id")}
        lista_votacoes.append(item)
        gravar(SAIDA / "votacao" / f"{v['id']}.json", {"id": v["id"], "votos": [[a, b] for a, b, *_ in v["votos"]],
                                                       "ausentes": sorted(lista_aus)})
        if p.get("id") and p.get("sigla") in TIPOS_DE_PROJETO:
            projetos.setdefault(p["id"], {"base": p, "votacoes": []})["votacoes"].append(v["id"])

    # Projetos: detalhes, resumo simples, situação e a lista das votações de cada um.
    log(f"Montando {len(projetos)} projetos...")
    orc_sit = [int(os.environ.get("MAX_SITUACOES", "80"))]
    por_vid = {x["id"]: x for x in lista_votacoes}
    seis_meses = (dt.date.today() - dt.timedelta(days=183)).isoformat()
    indice_proj = {}
    # Os projetos votados mais recentemente recebem os resumos primeiro.
    ordem = sorted(projetos.items(), key=lambda kv: max(por_vid[v]["data"] or "" for v in kv[1]["votacoes"]), reverse=True)
    for pid, info in ordem:
        vots = [por_vid[v] for v in info["votacoes"]]
        recente = max(v["data"] or "" for v in vots) >= seis_meses
        try:
            det = coletar_projeto(pid, recente)
        except RuntimeError as e:
            log(f"  projeto {pid} sem detalhes por enquanto: {e}")
            det = ler(CACHE / "proposicoes" / f"{pid}.json")
        det = det or {**info["base"], "ementaDetalhada": "", "palavras": "", "texto": "",
                                                 "situacao": "", "tramitacao": "", "orgaoAtual": "", "despacho": "",
                                                 "autores": [], "nAutores": 0, "historico": [], "apresentacao": ""}
        vtxt = "; ".join(f"{fmt_data(v['data'])}: {v['descricao']} ({v['placar']['S']} sim, {v['placar']['N']} não)"
                         for v in vots[-6:])
        etapa = etapa_do_projeto(det)
        res = resumo_do_projeto(det, vtxt, orcamento)
        sit = situacao_do_projeto(det, etapa, vtxt, orc_sit)
        hist = det.get("historico") or []
        ultima = hist[-1] if hist else {"data": det.get("dataStatus", ""), "orgao": det.get("orgaoAtual", ""),
                                        "texto": det.get("tramitacao", ""), "despacho": det.get("despacho", "")}
        saida = {**det, "resumo": res, "etapa": etapa, "situacao_simples": (sit or {}).get("texto") or "",
                 "ultima": ultima, "votacoes": info["votacoes"]}
        gravar(SAIDA / "projeto" / f"{pid}.json", saida)
        indice_proj[pid] = {"id": pid, "nome": f"{det['sigla']} {det['numero']}/{det['ano']}",
                            "titulo": (res or {}).get("titulo") or "", "resumo": (res or {}).get("resumo") or "",
                            "ementa": det["ementa"], "etapa": etapa, "palavras": det.get("palavras", ""),
                            "apelidos": APELIDOS.get(f"{det['sigla']} {det['numero']}/{det['ano']}", [])
                            + (res or {}).get("apelidos", [])}

    # Estatísticas de cada deputado.
    saida_deps = []
    for d in deputados:
        votos = por_dep[d["id"]]
        c = {k: 0 for k in "SNAOPX"}
        for _vid, cod in votos:
            c[cod] += 1
        total = len(votos)
        presenca = round(100 * (total - c["X"]) / total) if total else None
        saida_deps.append({**d, "total": total, "presenca": presenca,
                           "sim": c["S"], "nao": c["N"], "abst": c["A"], "obstr": c["O"], "aus": c["X"],
                           "partidario": round(100 * alinhado[d["id"]][1] / alinhado[d["id"]][0])
                           if alinhado[d["id"]][0] else None})
        gravar(SAIDA / "deputado" / f"{d['id']}.json", {"id": d["id"], "votos": votos[::-1]})

    # Temas (primeiro dos projetos votados, depois dos apresentados) e perfis.
    aut = aut or {}
    ids_apresentados = [p[0] for reg in aut.values() for q in reg.get("q", {}).values() for p in q]
    temas = coletar_temas(list(projetos.keys()), sorted(set(ids_apresentados), reverse=True))
    for pid in indice_proj:
        ts = temas.get(str(pid), [])
        indice_proj[pid]["temas"] = ts
        arq = SAIDA / "projeto" / f"{pid}.json"
        gravar(arq, {**ler(arq, {}), "temas": ts})
    montar_perfis(saida_deps, nominais, lista_votacoes, por_dep, temas, aut)

    lista_votacoes.reverse()  # mais recentes primeiro
    gravar(SAIDA / "deputados.json", saida_deps)
    gravar(SAIDA / "votacoes.json", lista_votacoes)
    gravar(SAIDA / "projetos.json", indice_proj)
    gravar(SAIDA / "pessoas.json", pessoas)
    gravar(SAIDA / "meta.json", {
        "atualizado": dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M"),
        "inicio": nominais[0]["data"] if nominais else None,
        "votacoes": len(lista_votacoes), "projetos": len(indice_proj), "deputados": len(saida_deps)})
    log(f"Pronto: {len(lista_votacoes)} votações nominais, {len(indice_proj)} projetos, {len(saida_deps)} deputados.")


def main():
    inicio = dt.date.fromisoformat(os.environ.get("DATA_INICIO", "2023-02-01"))
    fim = dt.date.today()
    deputados = coletar_deputados()
    if not deputados:
        sys.exit("A API não devolveu nenhum deputado; nada foi alterado.")
    votacoes = coletar_votacoes(inicio, fim)
    aut = coletar_autoria(deputados, inicio)
    montar_saida(deputados, votacoes, aut)


if __name__ == "__main__":
    main()
