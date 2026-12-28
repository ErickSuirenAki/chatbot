"""Operações permitidas ao painel. Cada chamada verifica a sessão no servidor."""
import json
import sqlite3

import admin_documentos as doc
import admin_revisao as rev
import matrizes as mat
import publicacoes_ppc as pub
from admin_dados import agora, autorizar, banco, conexao, registrar
from cursos_config import LEGADOS
from extracao_ppc import configuracao
from indexacao_ppc import validar_curso


def _um(db, sql, chave):
    item = db.execute(sql, (chave,)).fetchone()
    if not item:
        raise ValueError("Registro inexistente.")
    return item


def _ficha(db, ident):
    return _um(db, "SELECT f.*, d.total FROM fichas f JOIN documentos d ON d.sha=f.sha WHERE f.id=?", ident)


def _tarefa(db, ident):
    return _um(db, "SELECT * FROM tarefas WHERE id=?", ident)


def _lista(db, sql, *args):
    return [dict(r) for r in db.execute(sql, args)]


def _resumo(db):
    fichas = _lista(db, "SELECT * FROM fichas ORDER BY id DESC")
    tarefas = _lista(db, """SELECT t.id, ficha, curso, sha, tipo, modo, origem, usuario, estado,
                        criada, inicio, fim, erro, cancelar, selo, decisao, revisao, progresso,
                        (SELECT matriz FROM vinculos WHERE tarefa=t.id) AS matriz
                        FROM tarefas t JOIN fichas f ON t.ficha=f.id ORDER BY t.id DESC""")
    disponiveis = pub.catalogo(banco())
    ids = set(LEGADOS) | set(disponiveis) | {f["curso"] for f in fichas}
    pasta = banco() / "cursos"
    if pasta.is_dir() and not pasta.is_symlink():
        ids.update(p.name for p in pasta.iterdir() if p.is_dir() and not p.is_symlink())
    cursos = {}
    for curso in sorted(ids):
        estado = pub.status(banco(), curso)
        ultima = next((json.loads(f["dados"]) for f in fichas if f["curso"] == curso), {})
        info = disponiveis.get(curso, ultima or LEGADOS.get(curso, {}))
        cursos[curso] = dict(id=curso, nome=info.get("nome", curso), campus=info.get("campus", ""),
                             estado=estado["estado"], revisao=estado.get("revisao"))
    documentos = _lista(db, "SELECT * FROM documentos ORDER BY criado DESC")
    aguardando = sum(not any(t["ficha"] == f["id"] and t["tipo"] == "extrair"
                              and t["estado"] in ("fila", "executando", "concluída") for t in tarefas)
                     for f in fichas)
    pendentes = 0
    for curso in cursos:
        anteriores = {e["publicacao"]["revisao"] for e in pub.historico(banco(), curso) if e["publicacao"]}
        pendentes += len(set(pub.listar(banco(), curso)) - anteriores)
    contagens = {
        "Cursos cadastrados": len(cursos), "Disponíveis": len(disponiveis),
        "Índice legado": sum(c["estado"] == "legado" for c in cursos.values()),
        "Índice individual": sum(c["estado"] == "publicado" for c in cursos.values()),
        "Desativados": sum(c["estado"] == "desativado" for c in cursos.values()),
        "Aguardando extração": aguardando, "Na fila": sum(t["estado"] == "fila" for t in tarefas),
        "Em andamento": sum(t["estado"] == "executando" for t in tarefas),
        "Falhas ou interrupções": sum(t["estado"] in ("falha", "interrompida") for t in tarefas),
        "Revisões inéditas": pendentes,
        "PDFs sem cadastro": len(documentos) - len({f["sha"] for f in fichas}),
    }
    return dict(cursos=cursos, fichas=fichas, tarefas=tarefas, documentos=documentos, contagens=contagens)


def _cadastrar(db, curso, sha, selecao, campos, atualizar=False):
    validar_curso(curso)
    total = _um(db, "SELECT total FROM documentos WHERE sha=?", sha)["total"]
    paginas = doc.paginas(selecao, total)
    existe = (curso in LEGADOS or db.execute("SELECT 1 FROM fichas WHERE curso=?", (curso,)).fetchone()
              or pub.listar(banco(), curso))
    if bool(existe) != atualizar:
        raise ValueError("Identificador já utilizado ou atualização sem cadastro original.")
    dados = {}
    for k in ("nome", "campus", "modalidade", "grau", "versao", "observacoes"):
        valor = campos.get(k, "").strip()
        if not valor and k not in ("grau", "observacoes"):
            raise ValueError(f"Preencha o campo {k}.")
        if (len(valor) > (2000 if k == "observacoes" else 160) or any(c in valor for c in "<>")
                or (valor and k != "observacoes" and not pub._metadado(valor))):
            raise ValueError(f"Valor inválido em {k}.")
        dados[k] = valor
    dados["titulo"] = dados["nome"]
    dados["nome"] = " — ".join(dados[k] for k in ("nome", "grau", "modalidade", "campus", "versao") if dados[k])
    return db.execute("INSERT INTO fichas VALUES(NULL,?,?,?,?,?)",
                      (curso, json.dumps(dados, ensure_ascii=False), sha, json.dumps(paginas), agora())).lastrowid


def _enfileirar(db, usuario, ficha, tipo, modo="auto", origem=None, selecao=None, confirmar=False, versao=None,
                carga_inicial=False):
    if carga_inicial:
        # A leitura e a inserção participam do mesmo BEGIN IMMEDIATE.
        anterior = db.execute("SELECT * FROM tarefas WHERE ficha=? ORDER BY id DESC LIMIT 1",
                              (ficha,)).fetchone()
        if not ((tipo == "diagnosticar" and anterior is None) or
                (tipo == "extrair" and anterior and anterior["tipo"] == "diagnosticar"
                 and anterior["estado"] == "concluída" and anterior["modo"] == "auto")):
            raise ValueError("A fila da ficha mudou. Consulte novamente antes de continuar.")
    matriz = None
    if tipo not in ("diagnosticar", "extrair", "refazer", "indexar"):
        raise ValueError("Operação de processamento inválida.")
    refazer = None
    if tipo == "refazer" and origem is not None:
        anterior = _tarefa(db, origem)
        if (anterior["ficha"] != ficha or anterior["tipo"] not in rev.EXTRACOES
                or anterior["estado"] != "concluída"):
            raise ValueError("Escolha uma extração completa desta ficha.")
        f = _ficha(db, ficha)
        numeros = doc.paginas(selecao, f["total"])
        if not set(numeros).issubset(json.loads(f["paginas"])):
            raise ValueError("Página fora do escopo autorizado.")
        rev.validar_atual(db, anterior)
        anterior_r = doc.conferir(f, anterior["resultado"], anterior["selo"], exigir=False)
        if confirmar is not True and any(p.get("revisada") and p["pagina"] in numeros
                                         for p in anterior_r["diagnostico"]["paginas"]):
            raise ValueError("Confirme a repetição de páginas revisadas. O rascunho anterior será preservado.")
        refazer = selecao
        modo = anterior["modo"]
    elif tipo == "indexar":
        anterior = _tarefa(db, origem)
        if (anterior["ficha"] != ficha or anterior["decisao"] != "aprovada"
                or anterior["estado"] != "concluída"):
            raise ValueError("Aprove a extração selecionada antes de indexar.")
        rev.validar_atual(db, anterior)
        m = rev.atual(db, ficha)
        if versao is not None and versao != m["id"]:
            raise ValueError("A matriz mudou. Confira novamente.")
        if m["estado"] == "rascunho":
            raise ValueError("Aprove a matriz da ficha antes de indexar.")
        matriz = m["id"] or None
        if db.execute("""SELECT 1 FROM tarefas t LEFT JOIN vinculos v ON v.tarefa=t.id
                         WHERE t.tipo='indexar' AND t.origem=? AND t.estado='concluída'
                         AND v.matriz IS ?""", (origem, matriz)).fetchone():
            raise ValueError("Esta combinação de texto e matriz já foi indexada.")
        modo = anterior["modo"]
    else:
        origem = None
    configuracao(modo)
    ident = db.execute("""INSERT INTO tarefas(ficha,tipo,modo,origem,usuario,estado,criada,refazer)
                      VALUES(?,?,?,?,?,'fila',?,?)""", (ficha, tipo, modo, origem, usuario, agora(), refazer)).lastrowid
    if matriz:
        db.execute("INSERT INTO vinculos VALUES(?,?)", (ident, matriz))
    return ident


def _publicar(db, acao, curso, revisao, confirmar):
    if confirmar is not True:
        raise ValueError("Confirme a alteração da disponibilidade pública.")
    validar_curso(curso)
    if acao == "desativar":
        return pub.desativar(banco(), curso)
    if acao == "reativar_legado":
        return pub.reativar_legado(banco(), curso)
    if not revisao or not pub.HEX.fullmatch(revisao):
        raise ValueError("Selecione uma revisão válida.")
    anterior = any(e["publicacao"] and e["publicacao"]["revisao"] == revisao
                   for e in pub.historico(banco(), curso))
    if not anterior:
        linha = db.execute("""SELECT t.id, t.origem FROM tarefas t JOIN fichas f ON t.ficha=f.id
                            JOIN tarefas a ON t.origem=a.id WHERE f.curso=? AND t.revisao=?
                            AND a.decisao='aprovada' AND t.estado='concluída'
                            AND t.tipo='indexar' AND a.ficha=t.ficha AND a.estado='concluída' """, (curso, revisao)).fetchone()
        if not linha:
            raise ValueError("Revisão sem aprovação administrativa.")
        origem = _tarefa(db, linha["origem"])
        ficha = _ficha(db, origem["ficha"])
        if doc.sha_pdf(doc.arquivo(ficha["sha"])) != ficha["sha"]:
            raise ValueError("O PDF original diverge da ficha aprovada.")
        doc.conferir(ficha, origem["resultado"], origem["selo"])
        dados, _ = pub._ler_revisao(pub._pasta(banco(), curso, revisao), curso)
        entradas = dados["entradas"]
        campos = json.loads(ficha["dados"])
        if (entradas["pdf_sha256"] != ficha["sha"] or entradas.get("escopo") != json.loads(ficha["paginas"])
                or entradas.get("total_original") != ficha["total"]
                or any(entradas.get(k) != campos[k] for k in ("nome", "campus", "versao", "grau", "modalidade"))):
            raise ValueError("A revisão não corresponde à ficha aprovada.")
        m = rev.matriz_da_tarefa(db, linha["id"], ficha)
        if (dados["entradas"].get("matriz_id") != (m and m["id"])
                or dados["entradas"].get("tabela_sha256") != (m and m["selo"])):
            raise ValueError("A matriz não corresponde à aprovação.")
        if dados["entradas"]["relatorio_sha256"] != origem["selo"]:
            raise ValueError("A aprovação não corresponde à revisão.")
    funcao = pub.reverter if acao == "reverter" else pub.publicar
    return funcao(banco(), curso, revisao)


def executar(token, acao, *, curso=None, sha=None, revisao=None, ficha=None, tarefa=None, **args):
    """API fechada. O chamador não fornece caminho, SQL, identidade ou função."""
    with conexao() as db:
        usuario = autorizar(db, token)
        db.execute("SAVEPOINT operacao")
        try:
            if acao == "resumo":
                return _resumo(db)
            if acao == "historico":
                return _lista(db, "SELECT * FROM auditoria ORDER BY id DESC LIMIT 500")
            if acao == "revisoes":
                return pub.listar(banco(), curso), pub.historico(banco(), curso)
            if acao == "previa":
                _um(db, "SELECT sha FROM documentos WHERE sha=?", sha)
                return doc.previa(sha, args["numero"])
            if tarefa is not None:
                t = _tarefa(db, tarefa)
                ficha = t["ficha"]
            if ficha is not None:
                f = _ficha(db, ficha)
                curso, sha = f["curso"], f["sha"]
            detalhe = ""
            if acao == "sugestoes":
                if t["tipo"] not in rev.EXTRACOES or t["estado"] != "concluída":
                    raise ValueError("Selecione uma extração concluída.")
                return mat.sugestoes(doc.conferir(f, t["resultado"], t["selo"], exigir=False))
            if acao == "matriz":
                return rev.atual(db, f["id"])
            if acao == "versoes_matriz":
                return _lista(db, "SELECT id,estado,usuario,data,selo FROM matrizes WHERE ficha=? ORDER BY id DESC", ficha)
            if acao == "exportar_matriz":
                return mat.exportar(rev.atual(db, f["id"])["itens"], args["formato"])
            if acao == "edicoes":
                return _lista(db, "SELECT * FROM edicoes WHERE ficha=? ORDER BY tarefa DESC", f["id"])
            if acao in ("salvar_matriz", "aprovar_matriz", "prever_matriz", "importar_matriz"):
                retorno = rev.salvar_matriz(db, usuario, f, acao, **args)
                if acao == "prever_matriz":
                    return retorno
                detalhe = f"Ficha {ficha} • Matriz {retorno}"
            elif acao == "corrigir":
                retorno = rev.editar(db, usuario, f, t, **args)
                detalhe = f"Página {args['pagina']} • Versão {retorno}"
            elif acao == "upload":
                sha, total = doc.guardar(args["nome"], args["conteudo"])
                novo = db.execute("INSERT OR IGNORE INTO documentos VALUES(?,?,?,?)",
                                  (sha, total, len(args["conteudo"]), agora())).rowcount
                retorno = dict(sha=sha, total=total, duplicado=not novo)
            elif acao == "cadastrar":
                retorno = _cadastrar(db, curso, sha, **args)
                detalhe = f"Ficha {retorno}"
            elif acao == "enfileirar":
                retorno = _enfileirar(db, usuario, f["id"], **args)
                detalhe = f"Tarefa {retorno}"
            elif acao == "acompanhar":
                logs = _lista(db, "SELECT data,mensagem FROM logs WHERE tarefa=? ORDER BY rowid DESC LIMIT 200", tarefa)
                return json.loads(t["resultado"] or "null"), logs
            elif acao == "repetir":
                if t["estado"] not in ("interrompida", "falha", "cancelada"):
                    raise ValueError("Tarefa não elegível para nova tentativa.")
                retorno = _enfileirar(db, usuario, ficha, t["tipo"], t["modo"], t["origem"], t["refazer"], confirmar=args.get("confirmar", False))
                detalhe = f"Tarefa {tarefa} repetida em {retorno}"
            elif acao == "cancelar":
                if t["estado"] == "fila":
                    db.execute("UPDATE tarefas SET estado='cancelada', fim=? WHERE id=?", (agora(), tarefa))
                elif t["estado"] == "executando":
                    db.execute("UPDATE tarefas SET cancelar=1 WHERE id=?", (tarefa,))
                else:
                    raise ValueError("Tarefa encerrada.")
                retorno = None
                detalhe = f"Tarefa {tarefa}"
            elif acao in ("aprovar", "rejeitar"):
                rev.validar_atual(db, t)
                if t["tipo"] not in rev.EXTRACOES or t["estado"] != "concluída" or t["decisao"]:
                    raise ValueError("Esta tarefa não pode receber uma decisão.")
                if acao == "aprovar":
                    relatorio = doc.conferir(f, t["resultado"], t["selo"])
                    if relatorio["resumo"].get("fragmentos", 0) <= 0:
                        raise ValueError("A extração não gerou fragmentos.")
                retorno = "aprovada" if acao == "aprovar" else "rejeitada"
                db.execute("UPDATE tarefas SET decisao=? WHERE id=?", (retorno, tarefa))
                detalhe = f"Extração {tarefa} • {t['selo']}"
            elif acao in ("publicar", "reverter", "desativar", "reativar_legado"):
                if acao == "desativar":
                    ativa = pub.status(banco(), curso)
                    revisao = ativa.get("revisao")
                    sha = ativa.get("pdf_sha256")
                retorno = _publicar(db, acao, curso, revisao, args.get("confirmar"))
                sha = retorno.get("pdf_sha256") or sha or LEGADOS.get(curso, {}).get("pdf_conferido")
            else:
                raise ValueError("Operação não permitida.")
            registrar(db, usuario, acao, curso, sha, revisao, detalhe=detalhe)
            return retorno
        except Exception as erro:
            db.execute("ROLLBACK TO operacao")
            if isinstance(erro, sqlite3.IntegrityError):
                motivo = "Já existe um cadastro idêntico ou uma tarefa ativa para esta ficha."
            elif isinstance(erro, ValueError):
                motivo = str(erro)
            else:
                motivo = f"Operação não concluída ({type(erro).__name__}). Confira os dados e a integridade do PDF."
            # Não copiar para a auditoria mensagens de bibliotecas ou dados de formulário.
            registrar(db, usuario, acao, curso, sha, revisao, "falha", type(erro).__name__)
    raise ValueError(motivo)
