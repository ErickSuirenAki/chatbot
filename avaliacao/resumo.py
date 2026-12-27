"""Agrega somente os rótulos revisados das execuções incluídas no repositório."""
import json
from pathlib import Path
from statistics import mean, median

for versao in ("antes", "final"):
    dados = json.loads(Path(__file__).with_name(versao + ".json").read_text())
    print(versao)
    for campo in ("correto", "completo", "relevante", "sem_suporte", "evidencia"):
        itens = [d[campo] for d in dados if d[campo] is not None]
        print(campo, sum(itens), "/", len(itens))
    grupos = {
        "todos": dados,
        "sem primeira chamada": [d for d in dados if d["id"] != 2],
        "com Ollama": [d for d in dados if d["geracao"]],
        "sem Ollama": [d for d in dados if not d["geracao"]],
        "reserva": [d for d in dados if d["id"] >= 34],
        "ausência": [d for d in dados if d["id"] in (29,30,31,39)],
        "conversa": [d for d in dados if d["id"] in (21,27,33)],
    }
    for nome, grupo in grupos.items():
        tempos = [d["segundos"] for d in grupo]
        print(nome, sum(d["correto"] for d in grupo), "/", len(grupo),
              "média", round(mean(tempos), 4), "mediana", round(median(tempos), 4))
