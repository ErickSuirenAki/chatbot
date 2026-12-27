"""Um processo por vez lê tarefas persistidas, sem aceitar comandos externos."""
import argparse
import fcntl
import hashlib
import json
import time

import admin_documentos as doc
import admin_revisao as rev
import matrizes
from admin_dados import agora, banco, conexao, diretorio, iniciar, registrar
from admin_servico import _ficha, _tarefa
from extracao_ppc import configuracao, diagnosticar, extrair, sha_pdf
from indexacao_ppc import caminho_seguro, construir_revisao


class Cancelada(Exception):
    pass


def _indexar(f, origem, caminho, progresso, matriz):
    from processar_pdf import entradas_revisao
    r = doc.conferir(f, origem["resultado"], origem["selo"])
    curso = f["curso"]
    info = json.loads(f["dados"])
    # Diretório de blobs não é um pacote de cursos. Nenhum módulo de matriz é carregado.
    info.update(arquivo_pdf=str(caminho), pdf_sha256=f["sha"])

    def entradas():
        e = entradas_revisao(curso, info, origem["modo"])
        if e["extracao"] != r["config"]:
            raise ValueError("Configuração alterada. Refaça a extração e a conferência.")
        if matriz:
            e.update(tabela_sha256=matriz["selo"], matriz_id=matriz["id"])
        return dict(e, campus=info["campus"], versao=info["versao"], grau=info["grau"],
                    modalidade=info["modalidade"], escopo=r["escopo"], total_original=f["total"],
                    relatorio_sha256=origem["selo"])

    def preparar():
        docs = doc.fragmentos(curso, r)
        brancas = [p["pagina"] for p in r["diagnostico"]["paginas"] if p["tipo"] == "branca"]
        if not docs or len(docs) != r["resumo"]["fragmentos"]:
            raise ValueError("Fragmentação diferente da conferida.")
        qualidade = dict(r["resumo"], paginas=r["escopo"], brancas_ids=brancas,
                         avisos=r["avisos"], pdf_sha256=r["sha256"], texto_sha256=r["texto_sha256"])
        if matriz:
            docs.extend(matrizes.documentos(matriz["itens"], curso, info["nome"]))
        docs[0].metadata["qualidade"] = json.dumps(qualidade, ensure_ascii=False)
        progresso(f"Preparados {len(docs)} fragmentos. Gerando embeddings.")
        return docs

    pasta = construir_revisao(banco(), curso, entradas, preparar, progresso)
    return json.loads((pasta / "revisao.json").read_text(encoding="utf8"))


def _processar(t, f, progresso):
    caminho = doc.arquivo(f["sha"])
    progresso("Verificando o SHA-256 do original.")
    if sha_pdf(caminho) != f["sha"]:
        raise ValueError("O PDF não corresponde ao cadastro.")
    escopo = json.loads(f["paginas"])
    if t["tipo"] == "diagnosticar":
        resultado = diagnosticar(caminho, progresso=progresso, escopo=escopo)
        if resultado["classificacao"] == "invalido":
            raise ValueError("Documento inválido ou sem conteúdo.")
        return resultado
    if t["tipo"] in ("extrair", "refazer"):
        cfg = configuracao(t["modo"])
        mantidas = None
        if t["refazer"]:
            with conexao() as db:
                origem = _tarefa(db, t["origem"])
            anterior = doc.conferir(f, origem["resultado"], origem["selo"], exigir=False)
            if anterior["config"] != cfg or origem["ficha"] != f["id"]:
                raise ValueError("Configuração diferente. Refaça o escopo inteiro.")
            refazer = set(doc.paginas(t["refazer"], f["total"]))
            mantidas = {p["pagina"]: (doc.texto_pagina(anterior, p), p.get("tabelas", 0), p.get("confianca_ocr"))
                        for p in anterior["diagnostico"]["paginas"] if p["pagina"] not in refazer}
        r = extrair(caminho, cfg, progresso=progresso, reutilizar=t["tipo"] == "extrair",
                    escopo=escopo, anteriores=mantidas)
        if mantidas is not None:
            rev.preservar_revisao(anterior, r, mantidas)
            r["reprocessamento"] = dict(anterior=origem["selo"], paginas=sorted(refazer))
        progresso("Calculando os fragmentos por página.")
        r["resumo"]["fragmentos"] = len(doc.fragmentos(f["curso"], r))
        return r
    if t["tipo"] == "indexar":
        with conexao() as db:
            origem = _tarefa(db, t["origem"])
            matriz = rev.matriz_da_tarefa(db, t["id"], f)
        if origem["decisao"] != "aprovada" or origem["ficha"] != f["id"]:
            raise ValueError("Aprovação ausente ou de outro cadastro.")
        return _indexar(f, origem, caminho, progresso, matriz)
    raise ValueError("Tipo de tarefa desconhecido.")


def _proxima():
    with conexao() as db:
        for antiga in db.execute("SELECT * FROM tarefas WHERE estado='executando'").fetchall():
            f = _ficha(db, antiga["ficha"])
            db.execute("UPDATE tarefas SET estado='interrompida',fim=?,erro=? WHERE id=?",
                       (agora(), "Worker encerrado antes da conclusão.", antiga["id"]))
            registrar(db, antiga["usuario"], antiga["tipo"], f["curso"], f["sha"],
                      resultado="interrompida", detalhe=f"Tarefa {antiga['id']}")
        t = db.execute("SELECT * FROM tarefas WHERE estado='fila' ORDER BY id LIMIT 1").fetchone()
        if t is None:
            return False
        ident = t["id"]
        f = _ficha(db, t["ficha"])
        db.execute("UPDATE tarefas SET estado='executando',inicio=? WHERE id=?", (agora(), ident))

    def progresso(msg):
        with conexao() as db:
            if db.execute("SELECT cancelar FROM tarefas WHERE id=?", (ident,)).fetchone()[0]:
                raise Cancelada()
            db.execute("INSERT INTO logs VALUES(?,?,?)", (ident, agora(), msg))
            db.execute("UPDATE tarefas SET progresso=? WHERE id=?", (msg, ident))

    erro = resultado = selo = revisao = None
    try:
        dados = _processar(t, f, progresso)
        resultado = json.dumps(dados, sort_keys=True, ensure_ascii=False, allow_nan=False)
        selo = hashlib.sha256(resultado.encode()).hexdigest()
        revisao = dados.get("revisao_id")
        estado = "concluída"
    except Cancelada:
        estado = "cancelada"
    except Exception as exc:
        estado = "falha"
        # Nunca persistir respostas HTTP, variáveis de ambiente ou rastros de bibliotecas.
        erro = str(exc)[:350] if isinstance(exc, ValueError) and type(exc) is ValueError else type(exc).__name__
    with conexao() as db:
        if _tarefa(db, ident)["cancelar"] and not revisao:
            estado, resultado, selo, erro = "cancelada", None, None, None
        db.execute("""UPDATE tarefas SET estado=?,fim=?,erro=?,resultado=?,selo=?,revisao=?
                   WHERE id=?""", (estado, agora(), erro, resultado, selo, revisao, ident))
        db.execute("INSERT INTO logs VALUES(?,?,?)", (ident, agora(), erro or estado))
        registrar(db, t["usuario"], t["tipo"], f["curso"], f["sha"], revisao, estado,
                  f"Tarefa {ident} • {erro or estado}")
    return True


def executar_uma():
    with caminho_seguro(diretorio(), "worker.lock").open("a") as trava:
        try:
            fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return _proxima()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uma", action="store_true")
    args = parser.parse_args()
    iniciar()
    while True:
        fez = executar_uma()
        if args.uma:
            break
        if not fez:
            time.sleep(3)
