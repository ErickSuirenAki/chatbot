import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import admin_dados as auth
import admin_servico as api
from scripts import importar_pendentes as carga
from test_ocr import criar_pdf
import worker_ppc as worker


class CargaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.senha = secrets.token_urlsafe(20)
        cls.credencial = auth.gerar_hash(cls.senha)

    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.chroma = self.raiz / "chroma"
        self.chroma.mkdir()
        self.enterContext(patch.dict(os.environ, PPC_ADMIN_DIR=str(self.raiz / "admin"),
                                     PPC_CHROMA_DIR=str(self.chroma), PPC_ADMIN_USER="gestor",
                                     PPC_ADMIN_HASH=self.credencial))
        auth.iniciar()
        self.token = auth.autenticar("gestor", self.senha)
        for n, (campus, pasta, nome, versao, _) in enumerate(carga.LOTE, 1):
            base = self.raiz / campus / pasta
            base.mkdir(parents=True)
            pdf = base / "ppc.pdf"
            criar_pdf(pdf, ["pesquisavel"] * n)
            meta = dict(nome=nome, campus=campus, versao=versao, requer_ocr=True,
                        pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())
            (base / "curso.json").write_text(json.dumps(meta))
        self.historia = pdf
        self.itens = carga.planejar(self.raiz)

    def resumo(self):
        return api.executar(self.token, "resumo")

    def rodar(self, modo="executar"):
        fichas = carga.conferir(self.token, self.itens)
        return carga.rodada(self.token, self.itens, fichas, modo)

    def test_lote_idempotente_e_auditoria(self):
        self.rodar()
        self.rodar()
        r = self.resumo()
        for k in ("documentos", "fichas", "tarefas"):
            self.assertEqual(len(r[k]), 6)
        for i, f in zip(self.itens, reversed(r["fichas"])):
            self.assertEqual(i.curso, f["curso"])
            self.assertEqual(json.loads(f["paginas"]), list(range(1, i.total+1)))
            self.assertEqual(json.loads(f["dados"])["modalidade"],
                             "Presencial" if i.campos["nome"] in ("Direito", "Geografia") else "A confirmar")
        self.assertEqual(json.loads(r["fichas"][0]["dados"])["versao"], "PPC com Resolução 255/2020")
        self.assertTrue(all(t["tipo"] == "diagnosticar" and t["modo"] == "auto" for t in r["tarefas"]))
        logs = api.executar(self.token, "historico")
        self.assertEqual(sum(e["operacao"] == "enfileirar" for e in logs), 6)

    def test_hash_historia_bloqueia_todo_lote(self):
        self.historia.write_bytes(self.historia.read_bytes()+b" ")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            carga.planejar(self.raiz)
        self.assertEqual(self.resumo()["documentos"], [])

    def test_metadados_e_link(self):
        meta = self.historia.with_name("curso.json")
        meta.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Metadados"):
            carga.planejar(self.raiz)
        link = self.raiz / "link"
        link.symlink_to(self.itens[0].pdf)
        with self.assertRaises(ValueError):
            carga.ler_pdf(link)

    def test_retomada_apos_ficha_e_expiracao(self):
        carga.cadastrar(self.token, self.itens[0])
        with patch("admin_dados.time.time", return_value=10**10), self.assertRaises(PermissionError):
            self.rodar("continuar")
        self.token = auth.autenticar("gestor", self.senha)
        self.rodar("continuar")
        self.assertEqual(len(self.resumo()["tarefas"]), 6)
        self.assertEqual(len(self.resumo()["fichas"]), 6)

    def test_diagnostico_e_extracao_sem_publicar(self):
        ref = dict(revisao="a"*64, selo="b"*64, pdf_sha256="c"*64, nome="Outro", campus="Outro", versao="1")
        manifesto = dict(formato=1, versao=1, cursos={"outro": ref},
                         historico=[dict(curso="outro", acao="publicar", publicacao=ref)])
        (self.chroma / "publicacoes.json").write_text(json.dumps(manifesto))
        (self.chroma / "ativo.json").write_text('{"versao":"anterior"}')
        antes = {p: p.read_bytes() for p in self.chroma.iterdir()}
        self.rodar()
        self.assertTrue(worker.executar_uma())
        self.rodar("acompanhar")
        self.assertEqual(len(self.resumo()["tarefas"]), 6)
        self.rodar("continuar")
        self.rodar("continuar")
        self.assertEqual(len(self.resumo()["tarefas"]), 7)
        for _ in range(5):
            self.assertTrue(worker.executar_uma())
        self.rodar("continuar")
        with patch.object(worker, "_processar", return_value={"resumo": {}}):
            for _ in range(6):
                self.assertTrue(worker.executar_uma())
        self.rodar("continuar")
        ts = self.resumo()["tarefas"]
        self.assertEqual(len(ts), 12)
        self.assertEqual(sum(t["tipo"] == "extrair" for t in ts), 6)
        self.assertTrue(all(t["estado"] == "concluída" and not t["decisao"] for t in ts))
        self.assertEqual(antes, {p: p.read_bytes() for p in self.chroma.iterdir()})
        with self.assertRaises(ValueError):
            api.executar(self.token, "enfileirar", ficha=ts[0]["ficha"], tipo="extrair", carga_inicial=True)

    def test_falha_nao_dispara_extracao(self):
        self.rodar()
        with patch.object(worker, "diagnosticar", return_value={"classificacao": "invalido"}):
            worker.executar_uma()
        self.assertEqual(self.rodar("continuar")["falha"], 1)
        self.assertEqual(len(self.resumo()["tarefas"]), 6)

    def test_conflito_antes_de_upload(self):
        i = self.itens[-1]
        api.executar(self.token, "upload", nome="a.pdf", conteudo=i.pdf.read_bytes())
        api.executar(self.token, "cadastrar", sha=i.sha, curso=i.curso, selecao="1", campos=i.campos)
        with self.assertRaisesRegex(ValueError, "conflito"):
            self.rodar()
        self.assertEqual(len(self.resumo()["documentos"]), 1)
        self.assertFalse(self.resumo()["tarefas"])

    def test_revisao_individual(self):
        (self.chroma / "cursos" / self.itens[-1].curso / "versoes" / ("a"*64)).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "revisão"):
            carga.planejar(self.raiz)
