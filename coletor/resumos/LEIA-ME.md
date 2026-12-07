# Resumos em linguagem simples

Cada arquivo `<id-do-projeto>.json` aqui é o resumo de um projeto, criado pelo robô quando existe a chave `ANTHROPIC_API_KEY`.

Para revisar um resumo, edite o texto e troque `"revisado": false` por `"revisado": true`. O robô nunca sobrescreve um arquivo que já existe.

Você também pode escrever um resumo à mão, criando o arquivo com estes campos:

```json
{"titulo": "", "resumo": "", "muda": ["", ""], "a_favor": "", "contra": "", "revisado": true, "fonte": "equipe"}
```
