"""API falsa no mesmo formato da API de Dados Abertos da Câmara, só para testes.
Uso: python3 testes/api_falsa.py 8765   (depois rode o coletor com CAMARA_API=http://localhost:8765)"""
import datetime as dt
import json
import random
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

random.seed(7)
PORTA = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
BASE = f"http://localhost:{PORTA}"
NOMES = ["Ana Ribeiro", "Bruno Alves", "Carla Dias", "Carlos Menezes", "Diego Rocha", "Elisa Prado", "Fábio Nunes",
         "Fernanda Souza", "Gustavo Reis", "Helena Martins", "Igor Barros", "Júlia Tavares", "Lucas Moura",
         "Luana Costa", "Marcos Pereira", "Marina Lopes", "Paulo Freitas", "Renata Cruz", "Roberto Lima", "Sofia Melo"]
PARTIDOS, UFS = ["PA", "PB", "PC", "PD"], ["SP", "MG", "RJ", "BA", "RS", "PE"]
DEPS = [{"id": 1000 + i, "nome": n, "siglaPartido": random.choice(PARTIDOS), "siglaUf": random.choice(UFS),
         "urlFoto": f"https://www.camara.leg.br/internet/deputado/bandep/{1000 + i}.jpg",
         "email": f"dep.{i}@camara.leg.br"} for i, n in enumerate(NOMES)]
EX_DEP = {"id": 999, "nome": "Ex Deputado", "siglaPartido": "PB", "siglaUf": "SP"}
EMENTAS = ["Aumenta a pena para crimes de estelionato praticados por meio eletrônico.",
           "Amplia a lista de medicamentos gratuitos do Programa Farmácia Popular.",
           "Proíbe a cobrança de taxa de religação de energia elétrica após o pagamento da fatura.",
           "Institui a educação financeira como tema transversal no ensino fundamental.",
           "Reserva vagas para pessoas idosas em estacionamentos privados de uso coletivo.",
           "Altera prazos para pagamento de multas ambientais."]
TIPOS = ["PL", "PL", "PLP", "PEC", "MPV", "PL"]

VOTACOES, VOTOS, DETALHES, PROPS = [], {}, {}, {}
dia = dt.date(2026, 9, 1)
k = 0
while dia <= dt.date(2026, 12, 5):
    if dia.weekday() in (1, 2):
        for j in range(3):
            k += 1
            pi = k % len(EMENTAS)
            pid = 2600000 + pi
            sigla = TIPOS[pi]
            PROPS[pid] = {"id": pid, "siglaTipo": sigla, "numero": 100 + pi * 37, "ano": 2026, "ementa": EMENTAS[pi],
                          "ementaDetalhada": "", "keywords": "teste", "urlInteiroTeor": f"{BASE}/texto/{pid}.pdf", "dataApresentacao": "2026-03-10T10:00",
                          "statusProposicao": {"descricaoSituacao": "Aguardando Apreciação pelo Senado Federal",
                                               "descricaoTramitacao": "Remessa ao Senado Federal", "siglaOrgao": "MESA",
                                               "despacho": "Remessa ao Senado Federal por meio do Of. nº 100/2026.",
                                               "dataHora": "2026-12-03T10:00", "regime": "Urgência (Art. 155, RICD)"}}
            vid = f"{pid}-{k}"
            nominal = j != 2  # a terceira de cada dia é simbólica (sem votos)
            desc = ["Aprovado o Projeto.", "Rejeitado o Requerimento de retirada de pauta.",
                    "Aprovada a Redação Final."][j]
            aprov = 1 if j != 1 else 0
            item = {"id": vid, "uri": f"{BASE}/votacoes/{vid}", "data": dia.isoformat(),
                    "dataHoraRegistro": f"{dia.isoformat()}T{15 + j}:00:00", "siglaOrgao": "PLEN",
                    "uriOrgao": f"{BASE}/orgaos/180", "uriEvento": "", "proposicaoObjeto": None,
                    "uriProposicaoObjeto": None, "descricao": desc, "aprovacao": aprov}
            VOTACOES.append(item)
            votos = []
            if nominal:
                pool = DEPS[:] + ([EX_DEP] if dia < dt.date(2026, 10, 1) else [])
                for d in pool:
                    if d["id"] == 1019 and dia < dt.date(2026, 11, 1):
                        continue  # Sofia assumiu em novembro
                    r = random.random()
                    if d["id"] == 1003:
                        r = r * 2  # Carlos falta muito
                    if r > 0.9:
                        continue
                    tv = "Sim" if r < 0.6 else "Não" if r < 0.8 else "Abstenção" if r < 0.85 else "Obstrução"
                    votos.append({"tipoVoto": tv, "dataRegistroVoto": item["dataHoraRegistro"],
                                  "deputado_": {"id": d["id"], "nome": d["nome"], "siglaPartido": d["siglaPartido"],
                                                "siglaUf": d["siglaUf"], "uri": "", "urlFoto": ""}})
            VOTOS[vid] = votos
            DETALHES[vid] = {**item, "proposicoesAfetadas": [
                {"id": pid, "siglaTipo": sigla, "numero": PROPS[pid]["numero"], "ano": 2026, "ementa": EMENTAS[pi]}],
                "objetosPossiveis": [{"id": 9, "siglaTipo": "REQ", "numero": 1, "ano": 2026, "ementa": "Requer urgência"}]}
    dia += dt.timedelta(days=1)


TEMAS = ["Saúde", "Segurança Pública", "Educação", "Economia", "Meio Ambiente", "Direitos Humanos", "Trabalho e Emprego"]
TEMAS_PROP = {pid: [TEMAS[pid % 7], TEMAS[(pid // 7) % 7]] for pid in list(PROPS) + list(range(2700000, 2700400))}
AUTORIA = []  # (dep_id, proposição)
for i, d in enumerate(DEPS):
    for j in range(8):
        pid = 2700000 + i * 20 + j
        data = (dt.date(2023, 2, 1) + dt.timedelta(days=(i * 37 + j * 113) % 1300)).isoformat()
        AUTORIA.append((d["id"], {"id": pid, "siglaTipo": ["PL", "PL", "PEC", "PLP", "REQ"][j % 5], "numero": 1000 + pid % 1000,
                                  "ano": int(data[:4]), "ementa": f"Projeto de teste {j} sobre {TEMAS_PROP[pid][0].lower()}.",
                                  "dataApresentacao": data + "T10:00"}))
for pid in PROPS:
    AUTORIA.append((1000, {"id": pid, "siglaTipo": PROPS[pid]["siglaTipo"], "numero": PROPS[pid]["numero"], "ano": 2026,
                           "ementa": PROPS[pid]["ementa"], "dataApresentacao": "2026-03-10T10:00"}))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responder(self, codigo, obj):
        b = json.dumps(obj).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b)

    def pagina(self, lista, q, caminho):
        itens = int(q.get("itens", ["15"])[0])
        pag = int(q.get("pagina", ["1"])[0])
        fatia = lista[(pag - 1) * itens: pag * itens]
        links = [{"rel": "self", "href": ""}]
        if pag * itens < len(lista):
            q2 = {k: v[0] for k, v in q.items()}
            q2["pagina"] = pag + 1
            links.append({"rel": "next", "href": f"{BASE}{caminho}?{urllib.parse.urlencode(q2)}"})
        self.responder(200, {"dados": fatia, "links": links})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        p = u.path.rstrip("/")
        if p == "/deputados":
            return self.pagina(DEPS, q, p)
        if p == "/proposicoes":
            a = dt.date.fromisoformat(q["dataApresentacaoInicio"][0]); b = dt.date.fromisoformat(q["dataApresentacaoFim"][0])
            if (b - a).days > 92:
                return self.responder(400, {"status": 400, "title": "intervalo muito grande"})
            tipos = q.get("siglaTipo", [""])[0].split(",")
            dep = int(q["idDeputadoAutor"][0])
            lista = [pr for did, pr in AUTORIA if did == dep and a.isoformat() <= pr["dataApresentacao"][:10] <= b.isoformat()
                     and (not tipos[0] or pr["siglaTipo"] in tipos)]
            return self.pagina(lista, q, p)
        if p == "/votacoes":
            a = dt.date.fromisoformat(q["dataInicio"][0])
            b = dt.date.fromisoformat(q["dataFim"][0])
            if (b - a).days > 92:
                return self.responder(400, {"status": 400, "title": "intervalo de datas muito grande"})
            lista = [v for v in VOTACOES if a.isoformat() <= v["data"] <= b.isoformat()]
            return self.pagina(lista, q, p)
        partes = p.split("/")
        if len(partes) == 4 and partes[1] == "votacoes" and partes[3] == "votos":
            return self.responder(200, {"dados": VOTOS.get(partes[2], []), "links": []})
        if len(partes) == 3 and partes[1] == "votacoes" and partes[2] in DETALHES:
            return self.responder(200, {"dados": DETALHES[partes[2]], "links": []})
        if len(partes) == 4 and partes[1] == "proposicoes" and partes[3] == "relacionadas":
            pid = int(partes[2])
            return self.responder(200, {"dados": [{"id": 9000000 + pid % 1000, "siglaTipo": "RDF", "numero": 1, "ano": 2026, "ementa": "Redação Final"},
                                                  {"id": 8000000 + pid % 1000, "siglaTipo": "REQ", "numero": 2, "ano": 2026, "ementa": "Requerimento"}], "links": []})
        if len(partes) == 3 and partes[1] == "proposicoes" and int(partes[2]) >= 9000000:
            return self.responder(200, {"dados": {"id": int(partes[2]), "siglaTipo": "RDF", "urlInteiroTeor": f"{BASE}/texto/{partes[2]}.pdf"}, "links": []})
        if len(partes) == 4 and partes[1] == "proposicoes" and partes[3] == "temas":
            return self.responder(200, {"dados": [{"codTema": 1, "tema": t, "relevancia": 0} for t in TEMAS_PROP.get(int(partes[2]), [])], "links": []})
        if len(partes) == 4 and partes[1] == "proposicoes" and partes[3] == "autores":
            return self.responder(200, {"dados": [{"nome": "Ana Ribeiro", "tipo": "Deputado(a)"}], "links": []})
        if len(partes) == 4 and partes[1] == "proposicoes" and partes[3] == "tramitacoes":
            return self.responder(200, {"dados": [
                {"dataHora": "2026-03-10T10:00", "sequencia": 1, "siglaOrgao": "PLEN", "descricaoTramitacao": "Apresentação de Proposição", "despacho": "Apresentação do PL"},
                {"dataHora": "2026-12-01T18:00", "sequencia": 2, "siglaOrgao": "PLEN", "descricaoTramitacao": "Votação", "despacho": "Aprovado o Projeto."},
                {"dataHora": "2026-12-03T10:00", "sequencia": 3, "siglaOrgao": "MESA", "descricaoTramitacao": "Remessa ao Senado Federal", "despacho": "Of. nº 100/2026"}], "links": []})
        if len(partes) == 3 and partes[1] == "texto":
            b = b"%PDF-1.4 texto falso do projeto"
            self.send_response(200); self.send_header("Content-Type", "application/pdf"); self.end_headers(); self.wfile.write(b)
            return
        if len(partes) == 3 and partes[1] == "proposicoes" and int(partes[2]) in PROPS:
            return self.responder(200, {"dados": PROPS[int(partes[2])], "links": []})
        self.responder(404, {"status": 404})


if __name__ == "__main__":
    print(f"API falsa em {BASE} com {len(VOTACOES)} votações")
    ThreadingHTTPServer(("", PORTA), H).serve_forever()
