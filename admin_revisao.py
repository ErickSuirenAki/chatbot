"""Versões imutáveis de texto e de matriz, dentro da transação autenticada."""
import hashlib
import json
from copy import deepcopy

from admin_dados import agora
import admin_documentos as doc
from extracao_ppc import avaliar_texto
import matrizes as mat
from qualidade_textual import alertas

EXTRACOES = ("extrair", "refazer", "corrigir")


def validar_atual(db, t):
    if t["tipo"] not in EXTRACOES or t["estado"] != "concluída":
        raise ValueError("Selecione uma extração concluída.")
    if db.execute("""SELECT 1 FROM tarefas WHERE origem=? AND tipo IN ('corrigir','refazer')
                     AND estado IN ('fila','executando','concluída')""", (t["id"],)).fetchone():
        raise ValueError("Já existe uma versão posterior. Atualize a lista de processamentos.")


def editar(db, usuario, ficha, t, pagina, motivo, texto=None, restaurar=False):
    validar_atual(db, t)
    if (not isinstance(motivo, str) or not motivo.strip() or len(motivo) > 1000
            or type(pagina) is not int or type(restaurar) is not bool):
        raise ValueError("Informe a página e a justificativa da revisão.")
    r = doc.conferir(ficha, t["resultado"], t["selo"], exigir=False)
    paginas = r["diagnostico"]["paginas"]
    p = next((p for p in paginas if p["pagina"] == pagina), None)
    if not p or p["tipo"] == "branca":
        raise ValueError("Selecione uma página com conteúdo dentro do escopo.")
    antes = doc.texto_pagina(r, p)
    bruto = p.setdefault("bruto", dict(texto=antes, falha=p.get("falha", False)))
    if restaurar:
        texto = bruto["texto"]
    elif not isinstance(texto, str) or not texto.strip() or len(texto) > 100000 or "\x00" in texto:
        raise ValueError("Informe um texto válido de até 100 mil caracteres.")
    p["revisada"] = True
    p["saida"] = avaliar_texto(texto)
    p["alertas_textuais"] = alertas(texto)
    p["falha"] = bruto["falha"] if texto == bruto["texto"] else not p["saida"]["validos"]
    partes, inicio = [], 0
    for item in paginas:
        if item["tipo"] == "branca":
            continue
        parte = texto if item is p else doc.texto_pagina(r, item)
        item["intervalo_markdown"] = [inicio, inicio+len(parte)]
        inicio += len(parte)+2
        partes.append(parte)
    r["markdown"] = "\n\n".join(partes)
    r["texto_sha256"] = hashlib.sha256(r["markdown"].encode()).hexdigest()
    r["versao_anterior"] = t["selo"]
    r["resumo"].update(caracteres=len(r["markdown"]), falhas=sum(bool(i.get("falha")) for i in paginas),
                       validos=sum(i.get("saida", {}).get("validos", 0) for i in paginas),
                       fragmentos=len(doc.fragmentos(ficha["curso"], r)))
    resultado = mat.serializar(r)
    selo = hashlib.sha256(resultado.encode()).hexdigest()
    data = agora()
    nova = db.execute("""INSERT INTO tarefas(ficha,tipo,modo,origem,usuario,estado,criada,inicio,fim,resultado,selo)
                       VALUES(?,'corrigir',?,?,?,'concluída',?,?,?,?,?)""",
                      (ficha["id"],t["modo"],t["id"],usuario,data,data,data,resultado,selo)).lastrowid
    db.execute("INSERT INTO edicoes VALUES(?,?,?,?,?,?,?,?)",
               (nova, ficha["id"], usuario, data, pagina, antes, texto, motivo.strip()))
    return nova


def preservar_revisao(anterior, novo, mantidas):
    originais = {p["pagina"]: p for p in anterior["diagnostico"]["paginas"]}
    for p in novo["diagnostico"]["paginas"]:
        if p["pagina"] in mantidas:
            original = originais[p["pagina"]]
            for campo in ("bruto", "revisada", "saida", "falha"):
                if campo in original:
                    p[campo] = deepcopy(original[campo])
    novo["resumo"]["falhas"] = sum(bool(p.get("falha")) for p in novo["diagnostico"]["paginas"])


def atual(db, ficha):
    linha = db.execute("SELECT * FROM matrizes WHERE ficha=? ORDER BY id DESC LIMIT 1", (ficha,)).fetchone()
    if not linha:
        return dict(id=0, itens=[], estado="ausente", avisos=[])
    itens = json.loads(linha["dados"])
    if mat.selo(itens) != linha["selo"]:
        raise ValueError("Matriz inconsistente.")
    return dict(id=linha["id"], itens=itens, estado=linha["estado"], selo=linha["selo"],
                avisos=json.loads(linha["avisos"]), data=linha["data"], usuario=linha["usuario"])


def matriz_da_tarefa(db, tarefa, ficha):
    linha = db.execute("""SELECT m.* FROM vinculos v JOIN matrizes m ON m.id=v.matriz
                          WHERE v.tarefa=?""", (tarefa,)).fetchone()
    if not linha:
        return None
    itens, _ = mat.validar(json.loads(linha["dados"]), json.loads(ficha["paginas"]), aprovar=True)
    if (linha["ficha"] != ficha["id"] or linha["estado"] != "aprovada"
            or mat.selo(itens) != linha["selo"]):
        raise ValueError("Vínculo de matriz inválido.")
    return dict(id=linha["id"], itens=itens, selo=linha["selo"])


def salvar_matriz(db, usuario, ficha, acao, versao, *, itens=None, confirmar=False,
                  conteudo=None, formato=None, previa=None):
    anterior = atual(db, ficha["id"])
    if versao != anterior["id"]:
        raise ValueError("Matriz alterada por outra sessão. Atualize os dados antes de salvar.")
    paginas = json.loads(ficha["paginas"])
    aprovar = acao == "aprovar_matriz"
    if acao in ("importar_matriz", "prever_matriz"):
        novas = mat.legado(ficha["curso"]) if formato == "legado" else mat.importar(conteudo, formato)
        plano = mat.mesclar(anterior["itens"], novas, paginas)
        if acao == "prever_matriz":
            return plano
        if previa != plano["selo"] or confirmar is not True:
            raise ValueError("Confira a prévia e confirme a importação.")
        itens = plano["itens"]
    if aprovar:
        if anterior["estado"] != "rascunho" or confirmar is not True:
            raise ValueError("Confirme a aprovação do rascunho.")
        itens = anterior["itens"]
    itens, avisos = mat.validar(itens, paginas, aprovar=aprovar)
    removidos = {d["id"] for d in anterior["itens"]} - {d["id"] for d in itens}
    if removidos and confirmar is not True:
        raise ValueError("Confirme a remoção das disciplinas.")
    if not aprovar and itens == anterior["itens"]:
        raise ValueError("Nenhuma alteração na matriz.")
    estado = "aprovada" if aprovar else "rascunho"
    return db.execute("INSERT INTO matrizes VALUES(NULL,?,?,?,?,?,?,?)",
                      (ficha["id"], mat.serializar(itens), mat.selo(itens), estado, usuario,
                       agora(), mat.serializar(avisos))).lastrowid
