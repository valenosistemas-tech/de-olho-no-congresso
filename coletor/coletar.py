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
  ANTHROPIC_API_KEY  se existir, gera um resumo em linguagem simples de cada projeto
  CAMARA_API         endereço da API (só muda em testes)
  MAX_RESUMOS        quantos resumos novos gerar por execução (padrão: 40)
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("CAMARA_API", "https://dadosabertos.camara.leg.br/api/v2").rstrip("/")
RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "coletor" / "cache"
RESUMOS = RAIZ / "coletor" / "resumos"
SAIDA = RAIZ / "site" / "dados"
ID_PLENARIO = 180
PAUSA = float(os.environ.get("PAUSA", "0.15"))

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
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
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
    t = (descricao or "").lower()
    if "requerimento" in t:
        return "requerimento"
    if any(p in t for p in ("destaque", "emenda", "dvs", "mantido o texto", "suprimid")):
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
        lista = paginado("/votacoes", {"idOrgao": ID_PLENARIO, "dataInicio": a.isoformat(),
                                       "dataFim": b.isoformat(), "itens": 200,
                                       "ordem": "ASC", "ordenarPor": "dataHoraRegistro"})
        novas = sum(1 for i in lista if not (CACHE / "votacoes" / f"{i['id']}.json").exists())
        log(f"  {len(lista)} votações ({novas} novas)")
        todas += [coletar_votacao(i) for i in lista]
    return todas


def coletar_projeto(pid):
    arq = CACHE / "proposicoes" / f"{pid}.json"
    if arq.exists() and (time.time() - arq.stat().st_mtime) < 7 * 86400:
        return ler(arq)
    d = (get(f"/proposicoes/{pid}") or {}).get("dados")
    if not d:
        return ler(arq)
    st = d.get("statusProposicao") or {}
    proj = {"id": pid, "sigla": d.get("siglaTipo"), "numero": d.get("numero"), "ano": d.get("ano"),
            "ementa": d.get("ementa", ""), "ementaDetalhada": d.get("ementaDetalhada") or "",
            "palavras": d.get("keywords") or "", "texto": d.get("urlInteiroTeor") or "",
            "situacao": st.get("descricaoSituacao") or "", "tramitacao": st.get("descricaoTramitacao") or "",
            "orgaoAtual": st.get("siglaOrgao") or ""}
    gravar(arq, proj)
    return proj


# ---------------------------------------------------------------- resumo simples (opcional)

PEDIDO_RESUMO = """Você escreve para um app apartidário que explica projetos de lei do Congresso brasileiro para qualquer pessoa.
Use SÓ as informações abaixo. Não invente números, prazos ou detalhes que não estejam no texto. Se faltar informação, seja breve.
Linguagem simples, frases curtas, sem juridiquês, sem opinião e sem adjetivos de valor.

Projeto: {sigla} {numero}/{ano}
Ementa: {ementa}
Ementa detalhada: {ementaDetalhada}
Palavras-chave: {palavras}

Responda APENAS com um JSON neste formato:
{{"titulo": "título curto e claro, até 60 caracteres",
  "resumo": "o que o projeto faz, em até 2 frases",
  "muda": ["até 3 mudanças práticas, cada uma em uma frase curta"],
  "a_favor": "o principal argumento de quem defende, em 1 frase",
  "contra": "a principal crítica ou cuidado apontado por quem se opõe, em 1 frase"}}"""


def gerar_resumo(proj):
    chave = os.environ.get("ANTHROPIC_API_KEY")
    if not chave:
        return None
    corpo = json.dumps({"model": os.environ.get("MODELO_RESUMO", "claude-haiku-5-5"), "max_tokens": 700,
                        "messages": [{"role": "user", "content": PEDIDO_RESUMO.format(**proj)}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=corpo, method="POST", headers={
        "x-api-key": chave, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            texto = json.loads(r.read())["content"][0]["text"]
        js = json.loads(re.search(r"\{.*\}", texto, re.S).group(0))
        return {"titulo": str(js.get("titulo", ""))[:90], "resumo": js.get("resumo", ""),
                "muda": [str(x) for x in js.get("muda", [])][:3], "a_favor": js.get("a_favor", ""),
                "contra": js.get("contra", ""), "revisado": False, "fonte": "ia"}
    except Exception as e:  # um resumo que falha não deve parar a coleta
        log(f"  resumo falhou para {proj['id']}: {e}")
        return None


def resumo_do_projeto(proj, orcamento):
    """Resumo salvo em coletor/resumos/<id>.json. Edite o arquivo para revisar
    e mude "revisado" para true: a coleta nunca sobrescreve um resumo existente."""
    arq = RESUMOS / f"{proj['id']}.json"
    r = ler(arq)
    if r:
        return r
    if orcamento[0] > 0:
        r = gerar_resumo(proj)
        if r:
            orcamento[0] -= 1
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps(r, ensure_ascii=False, indent=2), "utf-8")  # legível para revisar
            return r
    return None


# ---------------------------------------------------------------- arquivos do site

def montar_saida(deputados, votacoes):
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
    orcamento = [int(os.environ.get("MAX_RESUMOS", "40"))]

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

    # Projetos: detalhes, resumo simples e a lista das votações de cada um.
    log(f"Montando {len(projetos)} projetos...")
    indice_proj = {}
    for pid, info in projetos.items():
        det = coletar_projeto(pid) or {**info["base"], "ementaDetalhada": "", "palavras": "", "texto": "",
                                       "situacao": "", "tramitacao": "", "orgaoAtual": ""}
        res = resumo_do_projeto(det, orcamento)
        det = {**det, "resumo": res, "votacoes": info["votacoes"]}
        gravar(SAIDA / "projeto" / f"{pid}.json", det)
        indice_proj[pid] = {"id": pid, "nome": f"{det['sigla']} {det['numero']}/{det['ano']}",
                            "titulo": (res or {}).get("titulo") or "", "ementa": det["ementa"],
                            "situacao": det.get("situacao", "")}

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
    montar_saida(deputados, votacoes)


if __name__ == "__main__":
    main()
