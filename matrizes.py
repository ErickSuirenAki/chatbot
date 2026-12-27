"""Matrizes administrativas em dados simples e representação para a revisão selada."""
import ast
import csv
import hashlib
import io
import json
import math
import re
import uuid
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

CAMPOS = ("id", "codigo", "nome", "periodo", "natureza", "total", "teorica", "pratica",
          "outras", "creditos", "pre", "alternativas", "co", "equivalentes", "observacoes", "pagina")
RELACOES = ("pre", "alternativas", "co", "equivalentes")
NUMEROS = ("periodo", "pagina", "total", "teorica", "pratica", "creditos")


def serializar(dados):
    return json.dumps(dados, sort_keys=True, ensure_ascii=False, allow_nan=False)


def selo(dados):
    return hashlib.sha256(serializar(dados).encode()).hexdigest()


def _texto(s, limite=180):
    if (not isinstance(s, str) or len(s) > limite or any(ord(c) < 32 for c in s)
            or s.strip().startswith(("=", "+", "-", "@")) or "<" in s or ">" in s):
        raise ValueError("Texto inválido, excessivo ou com início de fórmula.")
    return s.strip()


def _numero(valor, campo):
    if valor in (None, ""):
        return None
    if isinstance(valor, str) and re.fullmatch(r"\d{1,10}(?:\.\d{1,6})?", valor):
        valor = float(valor) if "." in valor else int(valor)
    if (type(valor) not in (int, float) or not 0 <= valor <= 10**10 or not math.isfinite(valor)
            or campo in ("periodo", "pagina") and (type(valor) is not int or valor == 0)):
        raise ValueError(f"Valor inválido em {campo}.")
    return valor


def normalizar(linha):
    if not isinstance(linha, dict) or set(linha) - set(CAMPOS):
        raise ValueError("Campos desconhecidos na disciplina.")
    d = {k: _texto(linha.get(k, ""), 1500 if k == "observacoes" else 180)
         for k in ("id", "codigo", "nome", "natureza", "observacoes")}
    if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", d["id"]):
        raise ValueError("ID ausente ou inválido.")
    if not d["nome"] or d["natureza"] not in ("obrigatoria", "optativa"):
        raise ValueError("Informe nome e natureza obrigatoria ou optativa.")
    for k in NUMEROS:
        d[k] = _numero(linha.get(k), k)
    for k in RELACOES:
        ids = linha.get(k, [])
        if (not isinstance(ids, list) or any(not isinstance(x, str) for x in ids)
                or len(ids) != len(set(ids)) or len(ids) > 300):
            raise ValueError(f"Lista inválida em {k}.")
        d[k] = ids
    outras = linha.get("outras", {})
    if not isinstance(outras, dict) or len(outras) > 40:
        raise ValueError("Outras cargas devem ser um objeto de categoria e horas.")
    d["outras"] = {_texto(k, 80): _numero(v, "outras") for k, v in outras.items()}
    if ("" in d["outras"] or None in d["outras"].values() or len(d["outras"]) != len(outras)
            or any(k.casefold() in ("teorica","teórica","pratica","prática","total") for k in d["outras"])):
        raise ValueError("Categoria duplicada ou sem nome ou horas.")
    return d


def validar(linhas, paginas, aprovar=False):
    if not isinstance(linhas, list) or len(linhas) > 2000 or (aprovar and not linhas):
        raise ValueError("Informe uma matriz com até 2.000 disciplinas.")
    itens = [normalizar(d) for d in linhas]
    por_id = {d["id"]: d for d in itens}
    if len(por_id) != len(itens):
        raise ValueError("Identificador duplicado.")
    codigos, nomes, avisos = set(), set(), []
    grafo = TopologicalSorter()
    for d in itens:
        ident, nome = d["id"], d["nome"]
        codigo = d["codigo"].casefold()
        if codigo and codigo in codigos:
            raise ValueError(f"Código duplicado em {nome}.")
        codigos.add(codigo)
        if nome.casefold() in nomes:
            avisos.append(f"{nome} consta em mais de uma ficha. Confira os códigos.")
        nomes.add(nome.casefold())
        if d["pagina"] is not None and d["pagina"] not in paginas:
            raise ValueError(f"Página fora do escopo em {nome}.")
        if d["pagina"] is None:
            if aprovar:
                raise ValueError(f"Indique a página original de {nome} antes de aprovar.")
            avisos.append(f"{nome} sem página de referência.")
        for k in ("total", "codigo", "periodo"):
            if d[k] in (None, ""):
                avisos.append(f"{nome} sem {k} informado.")
        if d["total"] is not None and d["teorica"] is not None and d["pratica"] is not None:
            if not math.isclose(d["total"], d["teorica"] + d["pratica"] + sum(d["outras"].values())):
                avisos.append(f"{nome} com total diferente da soma dos componentes. Confira a composição no PPC.")
        for k in RELACOES:
            for destino in d[k]:
                if destino == ident or destino not in por_id:
                    raise ValueError(f"Relação inexistente ou autorreferência em {nome} ({k}).")
        grafo.add(ident, *d["pre"])
    try:
        ordem = list(grafo.static_order())
    except CycleError as erro:
        raise ValueError("Ciclo de pré-requisitos obrigatórios.") from erro
    # Alternativas são uma escolha. Só há bloqueio se nenhum caminho for viável.
    alcancaveis = set()
    while True:
        antes = len(alcancaveis)
        for ident in ordem:
            d = por_id[ident]
            if set(d["pre"]) <= alcancaveis and (not d["alternativas"] or alcancaveis.intersection(d["alternativas"])):
                alcancaveis.add(ident)
        if antes == len(alcancaveis):
            break
    if len(alcancaveis) != len(itens):
        raise ValueError("Ciclo sem alternativa viável de pré-requisitos.")
    return sorted(itens, key=lambda d: (d["periodo"] is None, d["periodo"], d["nome"], d["id"])), avisos


def exportar(itens, formato):
    if formato == "json":
        return serializar(itens)
    if formato != "csv":
        raise ValueError("Escolha CSV ou JSON.")
    arq = io.StringIO()
    w = csv.DictWriter(arq, fieldnames=CAMPOS, delimiter=";")
    w.writeheader()
    for d in itens:
        linha = normalizar(d)
        for k in RELACOES:
            linha[k] = "|".join(linha[k])
        linha["outras"] = serializar(linha["outras"])
        w.writerow(linha)
    return arq.getvalue()


def _unicos(pares):
    obj = dict(pares)
    if len(obj) != len(pares):
        raise ValueError("Campo JSON repetido.")
    return obj


def importar(conteudo, formato):
    if not isinstance(conteudo, bytes) or len(conteudo) > 2*1024**2:
        raise ValueError("Envie até 2 MiB.")
    texto = conteudo.decode("utf-8-sig")
    if formato == "json":
        linhas = json.loads(texto, object_pairs_hook=_unicos)
    elif formato == "csv":
        leitor = csv.DictReader(io.StringIO(texto), delimiter=";", strict=True)
        if not leitor.fieldnames or set(leitor.fieldnames) != set(CAMPOS) or len(leitor.fieldnames) != len(CAMPOS):
            raise ValueError("Use as colunas do modelo CSV.")
        linhas = []
        for d in leitor:
            if None in d or None in d.values():
                raise ValueError("Quantidade de colunas incorreta.")
            for k in RELACOES:
                d[k] = d[k].split("|") if d[k] else []
            d["outras"] = json.loads(d["outras"] or "{}", object_pairs_hook=_unicos)
            linhas.append(d)
    else:
        raise ValueError("Formato inválido.")
    if not isinstance(linhas, list) or not 1 <= len(linhas) <= 2000:
        raise ValueError("Lista de disciplinas vazia ou excessiva.")
    return [normalizar(d) for d in linhas]


def mesclar(atuais, novas, paginas):
    mapa = {d["id"]: d for d in atuais}
    if len({d["id"] for d in novas}) != len(novas):
        raise ValueError("ID repetido na importação.")
    mudancas = []
    for d in novas:
        antigo = mapa.get(d["id"])
        efeito = "Inserir" if not antigo else "Manter" if antigo == d else "Alterar"
        mudancas.append(dict(acao=efeito, antes=antigo, depois=d))
        mapa[d["id"]] = d
    itens, avisos = validar(list(mapa.values()), paginas)
    return dict(itens=itens, avisos=avisos, mudancas=mudancas, selo=selo(itens))


def legado(curso):
    # Apenas literais dos cadastros confiáveis. Nenhum import/exec do arquivo.
    from cursos_config import LEGADOS
    if curso not in LEGADOS:
        raise ValueError("Curso sem matriz legada.")
    pasta = Path(LEGADOS[curso]["pasta"])
    arquivo = pasta / "tabela.py"
    if not arquivo.is_file() or arquivo.is_symlink() or pasta.is_symlink():
        raise ValueError("Matriz local indisponível.")
    fontes = {}
    for no in ast.parse(arquivo.read_text(encoding="utf8")).body:
        alvo = no.target if isinstance(no, ast.AnnAssign) else no.targets[0] if isinstance(no, ast.Assign) else None
        if isinstance(alvo, ast.Name) and alvo.id in ("MATRIZ_CURRICULAR", "ELETIVAS"):
            fontes[alvo.id] = ast.literal_eval(no.value)
    itens, nomes, links = [], {}, {}
    for periodo, ds in [*fontes["MATRIZ_CURRICULAR"].items(), (None, fontes["ELETIVAS"])]:
        for d in ds:
            ident = uuid.uuid5(uuid.NAMESPACE_URL, f"{curso}/{periodo}/{len(itens)}").hex
            nomes.setdefault(d["disciplina"], []).append(ident)
            links[ident] = d.get("prereq")
            # O legado de Pedagogia marca estimativas em um laço após os literais.
            if d.get("cr_estimado") or (curso == "pedagogia" and periodo is None):
                d = dict(d, cr=None, prereq_condicao=(d.get("prereq_condicao", "") +
                         " Créditos estimados no legado. Conferir no PPC.").strip())
            itens.append(normalizar(dict(id=ident, nome=d["disciplina"], codigo=d.get("codigo", ""),
                natureza="optativa" if periodo is None else "obrigatoria", periodo=periodo or None,
                total=d.get("total"), teorica=d.get("ch"), pratica=d.get("apcc"), creditos=d.get("cr"),
                pagina=d.get("pagina_pdf"), observacoes=d.get("prereq_condicao", ""))))
    for d in itens:
        for nome in links[d["id"]] or []:
            if len(nomes.get(nome, [])) == 1:
                d["pre"].append(nomes[nome][0])
            else:
                d["observacoes"] += f" Conferir requisito legado {nome}."
    return itens


def documentos(itens, curso, titulo):
    from langchain_core.documents import Document
    from tabela_utils import _ficha
    nomes = {d["id"]: d["nome"] for d in itens}
    docs = []
    for d in itens:
        meta = dict(curso=curso, source="matriz.json", disciplina=d["nome"], disciplina_id=d["id"],
                    tipo="disciplina" if d["natureza"] == "obrigatoria" else "disciplina_eletiva",
                    registro=serializar(d), pagina_original=d["pagina"], codigo=d["codigo"])
        for origem, destino in (("teorica","ch"), ("pratica","apcc"), ("total","total"),
                                ("periodo","periodo"), ("creditos","cr")):
            if d[origem] is not None:
                meta[destino] = d[origem]
        requisitos = [nomes[x] for x in d["pre"]]
        if d["alternativas"]:
            requisitos.append("uma alternativa entre " + " ou ".join(nomes[x] for x in d["alternativas"]))
        meta["prereq"] = ", ".join(requisitos)
        linhas = [titulo, _ficha(dict(meta, prereq=requisitos or None)), d["natureza"]]
        if d["codigo"]:
            linhas.append(f"Código {d['codigo']}")
        if d["periodo"]:
            linhas.append(f"Período {d['periodo']}")
        for k, rotulo in (("co","Correquisitos"), ("equivalentes","Equivalências")):
            if d[k]:
                linhas.append(rotulo + " — " + ", ".join(nomes[x] for x in d[k]))
        linhas.extend(f"{k} — {v}h" for k,v in d["outras"].items())
        linhas.append(d["observacoes"])
        docs.append(Document(page_content="\n".join(linhas).strip(), metadata=meta))
    return docs


def sugestoes(relatorio):
    """Lê somente colunas explícitas. Nenhuma inferência de natureza ou vínculos."""
    from admin_documentos import texto_pagina
    candidatos = []
    for p in relatorio["diagnostico"]["paginas"]:
        if not p.get("tabelas"):
            continue
        cabecalho = None
        for linha in texto_pagina(relatorio, p).splitlines():
            if not linha.strip().startswith("|"):
                cabecalho = None
                continue
            valores = [v.strip() for v in linha.strip().strip("|").split("|")]
            rotulos = [v.casefold() for v in valores]
            if "disciplina" in rotulos or "componente curricular" in rotulos:
                cabecalho = rotulos
                continue
            if not cabecalho or len(valores) != len(cabecalho):
                continue
            campos = dict(zip(cabecalho, valores))
            nome = campos.get("disciplina") or campos.get("componente curricular")
            if not nome or not any(c.isalpha() for c in nome) or nome.casefold().startswith("total"):
                continue
            candidatos.append(dict(nome=nome, codigo=campos.get("código", ""), pagina=p["pagina"]))
    return candidatos
