"""Sinais de conferência. Não corrigem nem reprovam o texto automaticamente."""
import re


def alertas(texto):
    achados = []

    def incluir(motivo, amostra):
        achados.append(f"{motivo} — {amostra.strip()[:130]}")

    for padrao, motivo in (
        (r"[\ufffd\x00-\x08\x0b\x0e-\x1f\ue000-\uf8ff]|\(cid:\d+\)", "Caractere ilegível"),
        (r"([a-záéíóúãõç])\1{5,}", "Caractere repetido"),
        (r"\b([a-zà-ÿ]{2,}(?: [a-zà-ÿ]{2,})?)\b(?:\s+\1\b){3,}", "Palavras repetidas"),
        (r"\b(?:[a-zà-ÿ][ \t]+){5,}[a-zà-ÿ]\b", "Palavra possivelmente fragmentada"),
        (r"\b[a-zà-ÿ]+-\s*\n\s*[a-zà-ÿ]+-\s*\n\s*[a-zà-ÿ]+", "Quebras de linha sucessivas"),
        (r"\b\d+[OoIl]\d*\s*(?:h\b|horas|créditos)|\b\d+[.,]{2,}\d+", "Número ambíguo"),
        (r"\b[Cc]ódigo\s*[:#]?\s*[A-Z]{2,}[- ]?\d+[IOl]\d+", "Conferir letras e dígitos do código"),
    ):
        m = re.search(padrao, texto)
        if m:
            incluir(motivo, texto[max(0, m.start()-20):m.end()+32])

    # Contexto local: várias sequências vocálicas e repetição, nunca um nome isolado.
    palavras = list(re.finditer(r"\b[a-zà-ÿ]+\b", texto))
    for i in range(len(palavras)):
        janela = palavras[i:i+9]
        termos = [p.group() for p in janela]
        if (sum(bool(re.search("[aeiou]{3}", t)) for t in termos) >= 3
                and len(set(termos)) < len(termos)):
            incluir("Sequência incomum de vogais e palavras repetidas",
                    texto[janela[0].start():janela[-1].end()])
            break

    colunas = None
    for linha in texto.splitlines():
        if not linha.strip().startswith("|"):
            colunas = None
            continue
        campos = [c.strip() for c in linha.strip().strip("|").split("|")]
        if colunas and len(campos) != len(colunas):
            incluir("Quantidade de colunas divergente", linha)
        elif colunas:
            valores = dict(zip(colunas, campos))
            if all(valores.get(k, "").isdecimal() and len(valores[k]) <= 8 for k in ("teoria", "prática", "total")):
                if int(valores["teoria"]) + int(valores["prática"]) != int(valores["total"]):
                    incluir("Conferir total e possíveis outras cargas", linha)
        else:
            colunas = [c.casefold() for c in campos]
        if len(achados) >= 16:
            break
    return achados
