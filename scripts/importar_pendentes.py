"""Carga inicial assistida. Nunca aprova, indexa ou publica."""
import argparse
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import admin_dados as auth
import admin_documentos as doc
import admin_servico as api
import publicacoes_ppc as pub
from extracao_ppc import sha_pdf
from indexacao_ppc import validar_curso

# Ordem de atendimento. A versão original é conferida separadamente do ID.
LOTE = (
    ("Porto Velho", "Pedagogia", "Pedagogia — Licenciatura", "PPC 2008",
     "pedagogia_licenciatura_porto_velho_ppc_2008"),
    ("Cacoal", "Direito", "Direito — Bacharelado", "PPC 2015",
     "direito_bacharelado_cacoal_ppc_2015"),
    ("Porto Velho", "Ciencias_sociais_licenciatura", "Ciências Sociais — Licenciatura", "PPC 2018",
     "ciencias_sociais_licenciatura_porto_velho_ppc_2018"),
    ("Ji-Paraná", "Fisica_bacharelado", "Física — Bacharelado", "PPC 2013",
     "fisica_bacharelado_ji_parana_ppc_2013"),
    ("Ji-Paraná", "Educação_Básica_Intercultural", "Educação Básica Intercultural — Licenciatura",
     "PPC 2007 — processo 2008", "educacao_basica_intercultural_licenciatura_ji_parana_ppc_2007"),
    ("Porto Velho", "Geografia_bacharelado", "Geografia — Bacharelado", "PPC com Resolução 255/2020",
     "geografia_bacharelado_porto_velho_ppc_2020"),
    ("Porto Velho", "Historia_bacharelado", "História — Bacharelado (pasta; identificação não confirmada)",
     "Processo 1999 — revisar conteúdo", None),
)


@dataclass(frozen=True)
class Item:
    curso: str
    pdf: Path
    sha: str
    total: int
    campos: dict


def ler_pdf(pdf):
    if pdf.resolve(strict=True) != pdf or not pdf.is_file():
        raise ValueError(f"Arquivo irregular ou link: {pdf}")
    limite = int(os.getenv("PPC_MAX_MB", "100")) * 1024**2
    if pdf.stat().st_size > limite:
        raise ValueError(f"PDF acima do limite: {pdf}")
    return pdf.read_bytes()


def planejar(raiz):
    raiz = Path(os.path.abspath(raiz))
    itens = []
    hashes = set()
    for campus, pasta, nome, versao, curso in LOTE:
        base = raiz / campus / pasta
        meta = base / "curso.json"
        pdf = base / "ppc.pdf"
        if meta.resolve(strict=True) != meta or not meta.is_file() or meta.stat().st_size > 65536:
            raise ValueError(f"Metadados irregulares: {meta}")
        dados = json.loads(meta.read_text(encoding="utf8"))
        if (not isinstance(dados, dict) or dados.get("nome") != nome or dados.get("campus") != campus
                or dados.get("versao") != versao or dados.get("requer_ocr") is not True):
            raise ValueError(f"Metadados divergentes: {meta}")
        sha, total = doc.validar_pdf(pdf.name, ler_pdf(pdf))
        if sha != dados.get("pdf_sha256") or sha in hashes:
            raise ValueError(f"SHA-256 divergente ou repetido: {pdf}")
        hashes.add(sha)
        print(f"{nome} | {campus} | {versao} | {total} páginas | SHA-256 {sha}")
        if curso is None:
            print("  História excluída da carga. Documento compartilhado, escopo pendente.")
            continue
        validar_curso(curso)
        if (curso in api.LEGADOS or pub.status(auth.banco(), curso)["estado"] != "nao_publicado"
                or pub.listar(auth.banco(), curso) or any(i.curso == curso for i in itens)):
            raise ValueError(f"Conflito de identificador, publicação ou revisão: {curso}")
        titulo, grau = dados["nome"].split(" — ")
        confirmado = titulo in ("Direito", "Geografia")
        campos = dict(nome=titulo, grau=grau, campus=dados["campus"], versao=dados["versao"],
                      modalidade="Presencial" if confirmado else "A confirmar",
                      observacoes="" if confirmado else "Modalidade provisória. Requer validação documental.")
        itens.append(Item(curso, pdf, sha, total, campos))
        print(f"  {curso} | {campos['modalidade']} | páginas 1–{total} | diagnóstico → extração automática")
    print(f"{len(itens)} fichas previstas, {sum(i.total for i in itens)} páginas. Aprovação humana pendente.")
    return itens


def conferir(token, itens):
    resumo = api.executar(token, "resumo")
    fichas = {}
    for i in itens:
        registros = [f for f in resumo["fichas"] if f["curso"] == i.curso or f["sha"] == i.sha]
        if api.executar(token, "revisoes", curso=i.curso)[0]:
            raise ValueError(f"Revisões existentes: {i.curso}")
        estado = resumo["cursos"].get(i.curso)
        if estado and (not registros or estado["estado"] != "nao_publicado"):
            raise ValueError(f"Curso em conflito: {i.curso}")
        documento = next((d for d in resumo["documentos"] if d["sha"] == i.sha), None)
        if documento and (documento["total"] != i.total or sha_pdf(doc.arquivo(i.sha)) != i.sha):
            raise ValueError(f"PDF armazenado inconsistente: {i.curso}")
        if registros:
            f = registros[0]
            dados = json.loads(f["dados"])
            if (len(registros) != 1 or not documento or f["sha"] != i.sha or f["curso"] != i.curso
                    or json.loads(f["paginas"]) != doc.paginas("todas", i.total)
                    or any(dados.get("titulo" if k == "nome" else k) != v for k, v in i.campos.items())):
                raise ValueError(f"Ficha ou PDF em conflito: {i.curso}")
            fichas[i.curso] = f["id"]
    return fichas


def cadastrar(token, i):
    conteudo = ler_pdf(i.pdf)
    if hashlib.sha256(conteudo).hexdigest() != i.sha:
        raise ValueError(f"Arquivo alterado após validação: {i.pdf}")
    api.executar(token, "upload", nome=i.pdf.name, conteudo=conteudo)
    return api.executar(token, "cadastrar", curso=i.curso, sha=i.sha, selecao="todas", campos=i.campos)


def rodada(token, itens, fichas, modo):
    tarefas = api.executar(token, "resumo")["tarefas"]  # mais recentes primeiro
    contagem = Counter()
    for i in itens:
        ficha = fichas.get(i.curso)
        if ficha is None and modo != "acompanhar":
            ficha = fichas[i.curso] = cadastrar(token, i)
        historico = [t for t in tarefas if t["ficha"] == ficha]
        t = historico[0] if historico else None
        tipo = None
        if ficha and modo != "acompanhar":
            if not t:
                tipo = "diagnosticar"
            elif (modo == "continuar" and t["tipo"] == "diagnosticar" and t["estado"] == "concluída"
                  and t["modo"] == "auto" and all(a["tipo"] == "diagnosticar" for a in historico)):
                tipo = "extrair"
        if tipo:
            ident = api.executar(token, "enfileirar", ficha=ficha, tipo=tipo, modo="auto", carga_inicial=True)
            estado, detalhe = "fila", f"{tipo} #{ident}"
        elif t:
            estado = t["estado"]
            detalhe = f"{t['tipo']} #{t['id']} {t['erro'] or t['progresso'] or ''}"
            if estado == "concluída":
                estado = "diagnóstico pronto" if t["tipo"] == "diagnosticar" else f"{t['tipo']} concluída"
        else:
            estado, detalhe = ("sem tarefa" if ficha else "sem ficha"), ""
        contagem[estado] += 1
        print(f"{i.curso} | ficha {ficha or '-'} | {estado} | {detalhe}")
    print("Resumo:", ", ".join(f"{k}={v}" for k, v in contagem.items()), flush=True)
    return contagem


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raiz", type=Path, help="Pasta pendencia")
    grupo = parser.add_mutually_exclusive_group(required=True)
    for modo in ("simular", "executar", "continuar", "acompanhar"):
        grupo.add_argument("--"+modo, action="store_const", dest="modo", const=modo)
    parser.add_argument("--intervalo", type=int, default=15, help="Segundos entre consultas. Zero faz uma rodada.")
    args = parser.parse_args()
    if args.intervalo < 0:
        parser.error("Intervalo negativo.")
    itens = planejar(args.raiz)
    if args.modo == "simular":
        print("Simulação offline. Fichas e fila privadas serão conferidas após login.")
        return 0
    if not sys.stdin.isatty():
        parser.error("Use um terminal interativo para autenticação.")
    if not (auth.diretorio() / "painel.sqlite3").is_file():
        parser.error("Banco do painel ausente. Confira PPC_ADMIN_DIR.")
    token = auth.autenticar(input("Usuário administrativo: "), getpass("Senha: "))
    try:
        fichas = conferir(token, itens)
        while True:
            estados = rodada(token, itens, fichas, args.modo)
            if (args.modo == "executar" or not args.intervalo
                    or not (estados["fila"] or estados["executando"])):
                return int(any(estados[k] for k in ("falha", "interrompida", "cancelada")))
            time.sleep(args.intervalo)
    finally:
        with suppress(PermissionError):
            auth.sair(token)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("Consulta interrompida. A fila persiste. Retome com --continuar.")
    except (ValueError, OSError, RuntimeError, sqlite3.Error, doc.pdfium.PdfiumError) as erro:
        sys.exit(f"{erro} Verifique a causa e retome com novo login e --continuar.")
