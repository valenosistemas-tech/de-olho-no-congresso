# De Olho no Congresso

Um site que mostra, em linguagem simples, **como cada deputado federal votou em cada projeto**. Os dados vêm da API oficial de Dados Abertos da Câmara dos Deputados e são atualizados sozinhos todo dia.

O que o site tem:

- **Início:** os seus representantes (você escolhe o estado) e as votações mais recentes, com o placar.
- **Votação/projeto:** um resumo "Em 30 segundos", o contexto (por que o assunto está em discussão), o que muda na prática, quem é mais afetado, o argumento de quem defende e o de quem critica, **em que pé o projeto está** (Câmara → Senado → Sanção → Lei, com a última movimentação oficial), quem propôs, o placar e a lista de como cada deputado votou, com filtros.
- **Deputado:** presença, como costuma votar, quanto vota igual ao partido, a lista dos votos e o e-mail oficial para cobrar.
- **Ranking:** quem mais aparece para votar e quem mais falta, com filtro por estado e partido.
- **Seguindo:** os deputados que você marcou (ficam salvos no celular).
- **Partidos e Estados:** para cada partido e cada bancada estadual, um resumo descritivo, como a maioria votou (Sim/Não), em quantas votações ficou do lado do resultado final, os temas em que mais votou a favor e contra, os projetos que os deputados apresentaram (quantos, quantos chegaram ao Plenário, quantos foram aprovados e os temas mais frequentes), com quais partidos ou estados vota mais e menos parecido e a lista de deputados por presença.
- **Deputado:** além dos votos, os temas em que mais votou a favor e contra e os projetos que apresentou.

## Como funciona

```
API da Câmara ──> robô diário (coletor/coletar.py) ──> arquivos JSON (site/dados) ──> site (site/index.html)
                         │
                         └──> resumo simples de cada projeto (opcional, com a API do Claude)
```

O site se adapta: no celular é um app de uma coluna com menu embaixo; no computador ganha menu lateral e colunas.

Tudo roda de graça no GitHub: o **GitHub Actions** executa o robô todo dia às 06:17 e o **GitHub Pages** hospeda o site.

## Colocar no ar (passo a passo, sem programar)

1. **Crie uma conta** em [github.com](https://github.com) (é grátis).
2. **Crie um repositório:** botão **New**, nome `de-olho-no-congresso`, marque **Public** e clique em **Create repository**.
3. **Envie os arquivos:** na página do repositório, clique em **uploading an existing file**, arraste as pastas `coletor`, `site` e `testes` e os arquivos `README.md` e `robo-atualizar.yml`, e clique em **Commit changes**.
4. **Ligue o site:** **Settings › Pages**, em *Source* escolha **GitHub Actions**.
5. **Deixe o robô salvar dados:** **Settings › Actions › General**, em *Workflow permissions* marque **Read and write permissions** e salve.
6. **(Opcional) Resumos em linguagem simples:** crie uma chave em [console.anthropic.com](https://console.anthropic.com) e salve em **Settings › Secrets and variables › Actions › New repository secret**, com o nome `ANTHROPIC_API_KEY`. Sem a chave o site funciona igual, mas mostra a ementa oficial no lugar do resumo.
7. **Crie o robô:** **Add file › Create new file**, escreva o nome `.github/workflows/atualizar.yml` (com o ponto no começo), cole todo o conteúdo do arquivo `robo-atualizar.yml` e clique em **Commit changes**. O GitHub só reconhece o robô nessa pasta. A cópia `robo-atualizar.yml` pode ficar no repositório, porque não atrapalha.
8. **Rode a primeira vez:** aba **Actions**, clique em **Atualizar dados e publicar o site** e depois em **Run workflow**. A primeira coleta busca a legislatura inteira (desde fevereiro de 2023) e pode levar de 30 a 60 minutos. As próximas levam poucos minutos.
9. **Pronto:** o site fica em `https://SEU-USUARIO.github.io/de-olho-no-congresso/`.

## Resumos feitos por IA

Com a chave `ANTHROPIC_API_KEY`, o robô:

1. **Baixa o texto completo de cada projeto** (o PDF oficial) e manda para a IA junto com a ementa, os autores e as votações. Assim, mesmo quando a ementa diz só "Altera a Lei nº X", o resumo explica o que muda de verdade.
2. Escreve **título claro, resumo, contexto, o que muda, quem é afetado, quem defende diz e quem critica diz**. Fica em `coletor/resumos/<id>.json`.
3. Escreve **"em que pé está"** a partir das últimas movimentações oficiais, e refaz esse texto sozinho sempre que o projeto anda. Fica em `coletor/resumos/situacao/<id>.json`.

Os projetos votados mais recentemente são resumidos primeiro: até 120 resumos e 80 "em que pé está" por execução (variáveis `MAX_RESUMOS` e `MAX_SITUACOES`). O resumo usa o modelo `claude-sonnet-5-5`, que lê melhor textos longos (PDFs acima de 3 MB não são anexados, para controlar o custo; nesses casos a IA usa a ementa e os dados oficiais); para gastar menos, defina a variável `MODELO_RESUMO` como `claude-haiku-5-5` no arquivo do robô.

**Para revisar:** abra o arquivo no GitHub, clique no lápis, corrija o texto e troque `"revisado": false` por `"revisado": true`. O robô nunca sobrescreve um texto revisado, e o site passa a mostrar "Resumo revisado pela equipe". Vale revisar os projetos mais importantes antes de divulgar.

## Busca e apelidos dos projetos

A busca do site procura pelo número (ex.: "PEC 221"), pelo título e resumo, pela ementa, pelas palavras-chave e pelos temas oficiais, e aceita "6x1", "6 x 1" ou "6×1". Muita gente procura um projeto pelo nome que ele tem na imprensa ("fim da escala 6x1"), que não aparece no texto oficial. Para isso existe o arquivo `coletor/apelidos.json`: coloque o nome oficial e os apelidos, por exemplo `"PEC 221/2019": ["fim da escala 6x1", "jornada de 40 horas"]`. A IA também sugere apelidos quando escreve cada resumo novo.

## Como os números são calculados

- **Temas** são os temas oficiais que a Câmara dá a cada projeto (Saúde, Educação, Segurança Pública...).
- **Voto da maioria** de um partido ou estado é o voto (Sim ou Não) da maioria dos seus deputados naquela votação; empates não contam. Não é a orientação oficial da liderança.
- **Projetos apresentados** inclui os que o deputado assinou junto com outros. Na primeira semana a lista vai sendo completada aos poucos (no máximo `MAX_CHAMADAS_AUTORIA` buscas por dia), e a página avisa quando ainda falta.
- **"Em poucas palavras"** dos partidos e estados é escrito pela IA só a partir dos números da página, com a regra de descrever o que o grupo fez, sem dizer o que ele "defende" e sem adjetivos. É refeito uma vez por semana e fica em `coletor/resumos/perfil/`.

- **Só votações nominais do Plenário.** Nas votações simbólicas o presidente anuncia só o resultado geral, sem registrar o voto de cada um, então elas não entram.
- **Presença** = votações nominais em que o deputado registrou voto (Sim, Não, Abstenção, Obstrução, ou presidindo a sessão), contadas a partir da primeira votação em que ele aparece. Assim, quem assumiu no meio do mandato não é contado como ausente antes de assumir.
- **Ausente** inclui faltas justificadas (licença médica, missão oficial). A API não diz o motivo da ausência na votação; isso está avisado no site.
- **Igual ao partido** compara o voto Sim/Não do deputado com o voto da maioria do partido naquela votação. Não é a orientação oficial da liderança.
- **Textos principais** são as votações do projeto em si. As votações de requerimentos (por exemplo, adiar a votação) e de destaques ou emendas aparecem na opção **Todas**.

## Próximos passos sugeridos

- **Senado:** a API de Dados Abertos do Senado (`legis.senado.leg.br/dadosabertos`) tem a lista de senadores e as votações nominais. A ideia é um segundo coletor no mesmo formato, ligando o botão "Senado".
- **Gastos da cota parlamentar** no perfil de cada deputado (endpoint `/deputados/{id}/despesas`).
- **Alertas:** avisar quem segue um deputado quando ele votar.

## Para quem programa

- Coletor: `coletor/coletar.py`, Python 3.9+ sem dependências. Variáveis de ambiente: `DATA_INICIO`, `ANTHROPIC_API_KEY`, `MAX_RESUMOS`, `MODELO_RESUMO`, `CAMARA_API`, `PAUSA`.
- O cache em `coletor/cache/` evita baixar de novo votações já coletadas. Votações do dia só entram no cache no dia seguinte.
- Se a API da Câmara falhar no meio, o robô tenta de novo e, se não der, pula aquele item e segue; ele é buscado na próxima execução. Cada execução para de baixar coisas novas depois de 200 minutos (`TEMPO_MAX_MIN`) e publica o que já tem, então a primeira coleta pode levar mais de um dia para ficar completa.
- Testar sem internet, com uma API falsa no mesmo formato:

```bash
python3 testes/api_falsa.py 8765 &
CAMARA_API=http://localhost:8765 DATA_INICIO=2026-09-01 PAUSA=0 python3 coletor/coletar.py
cd site && python3 -m http.server 8000   # abra http://localhost:8000
```

Depois de testar, apague `coletor/cache` e `site/dados` antes de enviar ao GitHub, para os dados de teste não se misturarem com os reais.

Fonte dos dados: [Dados Abertos da Câmara dos Deputados](https://dadosabertos.camara.leg.br).
