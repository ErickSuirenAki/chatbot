"""Painel e worker isolados do armazenamento real, com PDFium e Chroma reais."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import admin_dados as auth
import admin_documentos as doc
import admin_servico as servico
import extracao_ppc
import publicacoes_ppc as pub
from test_ocr import criar_pdf, TEXTO
import worker_ppc as worker


class PainelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.senha = secrets.token_urlsafe(18)
        cls.credencial = auth.gerar_hash(cls.senha)

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.banco = self.tmp / "chroma"
        self.banco.mkdir()
        (self.banco / "ativo.json").write_bytes(b'{"versao":"abc"}')
        self.enterContext(patch.dict(os.environ, PPC_ADMIN_DIR=str(self.tmp / "privado"),
                                     PPC_CHROMA_DIR=str(self.banco), PPC_ADMIN_USER="gestor",
                                     PPC_ADMIN_HASH=self.credencial))
        auth.iniciar()
        self.token = auth.autenticar("gestor", self.senha)
        self.pdf = self.tmp / "teste.pdf"
        criar_pdf(self.pdf, ["pesquisavel", "digitalizado", "pesquisavel"])
        self.conteudo = self.pdf.read_bytes()
        self.sha = hashlib.sha256(self.conteudo).hexdigest()
        self.campos = dict(nome="Teste", campus="Cacoal", modalidade="Presencial", versao="2026")
        self.enterContext(patch.object(extracao_ppc, "conversor"))
        self.converter = self.enterContext(patch.object(extracao_ppc, "converter_pagina",
            side_effect=lambda motor, caminho, n: (f"Página {n} {TEXTO}", 0, .95)))
        self.emb = self.enterContext(patch("indexacao_ppc.carregar_embeddings")).return_value
        self.emb.embed_documents.side_effect = lambda textos: [[1.] + [0.] * 1023 for _ in textos]
        self.enterContext(patch("worker_ppc.extrair", side_effect=lambda *a, **kw:
                                extracao_ppc.extrair(*a, cache=self.tmp / "cache", **kw)))

    def api(self, acao, **kw):
        return servico.executar(self.token, acao, **kw)

    def ficha(self, curso="teste", selecao="1, 3", atualizar=False):
        self.api("upload", nome="a.pdf", conteudo=self.conteudo)
        return self.api("cadastrar", sha=self.sha, curso=curso, selecao=selecao,
                        campos=self.campos, atualizar=atualizar)

    def processar(self, ficha, tipo, **kw):
        tarefa = self.api("enfileirar", ficha=ficha, tipo=tipo, **kw)
        self.assertTrue(worker.executar_uma())
        t = self.api("resumo")["tarefas"][0]
        self.assertEqual(t["estado"], "concluída", str(t))
        return tarefa

    def indexar(self, ficha):
        origem = self.processar(ficha, "extrair")
        self.api("aprovar", tarefa=origem)
        job = self.processar(ficha, "indexar", origem=origem)
        return self.api("acompanhar", tarefa=job)[0]["revisao_id"]

    def test_acesso_e_expiracao(self):
        for acao in ("resumo", "publicar", "upload", "aprovar", "acompanhar", "historico"):
            with self.assertRaises(PermissionError):
                servico.executar("invalido", acao)
        with auth.conexao() as db:
            db.execute("UPDATE sessoes SET acesso=0")
        with self.assertRaises(PermissionError):
            self.api("resumo")

    def test_logout_e_auditoria(self):
        self.ficha()
        with self.assertRaises(ValueError):
            self.api("desativar", curso="teste", confirmar=False)
        self.assertEqual(self.api("historico")[0]["resultado"], "falha")
        auth.sair(self.token)
        with self.assertRaises(PermissionError):
            self.api("resumo")
        persistido = (auth.diretorio() / "painel.sqlite3").read_bytes()
        for segredo in (self.token, self.senha, self.credencial):
            self.assertNotIn(segredo.encode(), persistido)

    def test_tentativas_e_configuracao(self):
        with patch.dict(os.environ, PPC_ADMIN_HASH=""):
            with self.assertRaises(PermissionError):
                self.api("historico")
        for _ in range(5):
            with self.assertRaises(PermissionError):
                auth.autenticar("gestor", "")
        with self.assertRaisesRegex(PermissionError, "tentativas"):
            auth.autenticar("gestor", self.senha)

    def test_arquivos_invalidos(self):
        for nome, dados in [("../x.pdf", self.conteudo), ("x.py", self.conteudo),
                            ("x.pdf", b"falso"), ("x.pdf", b"%PDF-1.7\n%%EOF")]:
            with self.assertRaises(ValueError):
                self.api("upload", nome=nome, conteudo=dados)
        for var in ("PPC_MAX_MB", "PPC_MAX_PAGINAS"):
            with patch.dict(os.environ, {var:"0"}), self.assertRaises(ValueError):
                self.api("upload", nome="a.pdf", conteudo=self.conteudo)
        self.assertFalse(self.api("resumo")["documentos"])

    def test_link_e_traversal(self):
        destino = doc.arquivo(self.sha)
        destino.parent.mkdir()
        destino.symlink_to(self.pdf)
        with self.assertRaises(ValueError):
            self.api("upload", nome="teste.pdf", conteudo=self.conteudo)
        self.assertEqual(self.conteudo, self.pdf.read_bytes())
        with self.assertRaises(ValueError):
            doc.arquivo("../invalido")

    def test_duplicado_persistencia_e_compartilhamento(self):
        self.ficha()
        self.assertTrue(self.api("upload", nome="outro.pdf", conteudo=self.conteudo)["duplicado"])
        self.ficha("teste_b", "2")
        with self.assertRaises(ValueError):
            self.ficha("../curso")
        with self.assertRaises(ValueError):
            self.ficha("teste", "2")
        auth.iniciar()
        resumo = self.api("resumo")
        self.assertEqual(len(resumo["documentos"]), 1)
        self.assertEqual(len(resumo["fichas"]), 2)
        self.assertEqual(resumo["contagens"]["Disponíveis"], 62)
        self.assertEqual(resumo["contagens"]["Cursos cadastrados"], 64)
        self.assertEqual(doc.arquivo(self.sha).read_bytes(), self.conteudo)
        self.assertGreater(self.api("previa", sha=self.sha, numero=2).width, 0)

    def test_intervalos(self):
        self.assertEqual(doc.paginas("1-3, 5,7-8", 8), [1,2,3,5,7,8])
        self.assertEqual(doc.paginas("todas", 2), [1,2])
        for texto in ("", "0", "-1", "1-4,4", "4-1", "3,1", "1,9"):
            with self.assertRaises(ValueError):
                doc.paginas(texto, 8)

    def test_amostra_e_omissao(self):
        with self.assertRaises(ValueError):
            extracao_ppc.extrair(self.pdf, extracao_ppc.configuracao(), intervalo=(1,1), escopo=[1])
        ident = self.processar(self.ficha(), "extrair")
        with auth.conexao() as db:
            t = servico._tarefa(db, ident)
            r = json.loads(t["resultado"])
            r["diagnostico"]["paginas"].pop()
            alterado = json.dumps(r)
            db.execute("UPDATE tarefas SET resultado=?,selo=? WHERE id=?",
                       (alterado, hashlib.sha256(alterado.encode()).hexdigest(), ident))
        with self.assertRaises(ValueError):
            self.api("aprovar", tarefa=ident)

    def test_rejeicao_e_autorizacao(self):
        ficha = self.ficha()
        job = self.processar(ficha, "extrair")
        with self.assertRaises(ValueError):
            self.api("enfileirar", ficha=ficha, tipo="indexar", origem=job)
        self.api("rejeitar", tarefa=job)
        with self.assertRaises(ValueError):
            self.api("aprovar", tarefa=job)
        with self.assertRaises(ValueError):
            self.api("publicar", curso="teste", revisao="0"*64, confirmar=True)
        self.emb.embed_documents.assert_not_called()

    def test_repetir_apos_falha_de_fragmentacao_reusa_cache(self):
        ficha = self.ficha()
        self.converter.side_effect = lambda motor, caminho, n: (
            "# Formação Intercultural" if n == 1 else TEXTO, 0, .95)
        tarefa = self.api("enfileirar", ficha=ficha, tipo="extrair")
        with patch("admin_documentos.fragmentos", side_effect=ValueError("fragmentação")):
            self.assertTrue(worker.executar_uma())
        self.assertEqual(self.api("resumo")["tarefas"][0]["estado"], "falha")
        cache, = (self.tmp / "cache" / "extracao").glob("*.json")
        original = cache.read_bytes()
        self.converter.reset_mock()
        self.converter.side_effect = AssertionError("OCR repetido")
        nova = self.api("repetir", tarefa=tarefa)
        self.assertTrue(worker.executar_uma())
        r, logs = self.api("acompanhar", tarefa=nova)
        self.assertTrue(any("Cache de extração verificado" in l["mensagem"] for l in logs))
        self.converter.assert_not_called()
        self.assertEqual(cache.read_bytes(), original)
        self.assertEqual(r["resumo"]["fragmentos"], 2)
        self.assertIn("Página 1", r["avisos_fragmentacao"][0])
        self.assertFalse(self.api("resumo")["tarefas"][0]["decisao"])
        self.emb.embed_documents.assert_not_called()

    def test_pagina_sem_fragmentos_exige_correcao(self):
        self.converter.side_effect = lambda motor, caminho, n: ("###" if n == 1 else TEXTO, 0, .95)
        tarefa = self.processar(self.ficha(), "extrair")
        r, _ = self.api("acompanhar", tarefa=tarefa)
        self.assertEqual(r["sem_fragmentos"], [1])
        self.assertEqual(r["resumo"]["fragmentos"], 1)
        with self.assertRaises(ValueError):
            self.api("aprovar", tarefa=tarefa)

    def test_worker_e_publicacao(self):
        ficha = self.ficha()
        rev = self.indexar(ficha)
        self.assertEqual([c.args[2] for c in self.converter.call_args_list], [1,3])
        self.assertNotIn("teste", pub.catalogo(self.banco))
        with pub.abrir_copia(pub._pasta(self.banco, "teste", rev), "teste") as (colecao, dados, _):
            self.assertEqual({m["pagina_original"] for m in colecao.get()["metadatas"]}, {1,3})
            self.assertEqual(dados["entradas"]["escopo"], [1,3])
        with self.assertRaises(ValueError):
            self.api("publicar", curso="teste", revisao=rev, confirmar=False)
        self.api("publicar", curso="teste", revisao=rev, confirmar=True)
        self.assertEqual(pub.catalogo(self.banco)["teste"]["revisao"], rev)
        nova = self.indexar(self.ficha("teste", "2", True))
        self.assertNotEqual(nova, rev)
        self.api("publicar", curso="teste", revisao=nova, confirmar=True)
        self.api("reverter", curso="teste", revisao=rev, confirmar=True)
        self.assertEqual(pub.catalogo(self.banco)["teste"]["revisao"], rev)
        self.api("desativar", curso="teste", confirmar=True)
        self.assertNotIn("teste", pub.catalogo(self.banco))
        self.api("publicar", curso="teste", revisao=rev, confirmar=True)
        self.assertEqual((self.banco/"ativo.json").read_bytes(), b'{"versao":"abc"}')

    def test_falha_preserva_publicacao(self):
        rev = self.indexar(self.ficha())
        self.api("publicar", curso="teste", revisao=rev, confirmar=True)
        anterior = (self.banco / "publicacoes.json").read_bytes()
        self.converter.side_effect = RuntimeError("falha de OCR")
        self.api("enfileirar", ficha=self.ficha("teste", "2", True), tipo="extrair")
        worker.executar_uma()
        self.assertEqual(self.api("resumo")["tarefas"][0]["estado"], "falha")
        self.assertEqual((self.banco / "publicacoes.json").read_bytes(), anterior)

    def test_legado(self):
        self.api("desativar", curso="pedagogia", confirmar=True)
        self.assertNotIn("pedagogia", pub.catalogo(self.banco))
        self.api("reativar_legado", curso="pedagogia", confirmar=True)
        self.assertEqual(pub.status(self.banco, "pedagogia")["estado"], "legado")

    def test_interrupcao_e_nova_tentativa(self):
        job = self.api("enfileirar", ficha=self.ficha(), tipo="diagnosticar")
        with auth.conexao() as db:
            db.execute("UPDATE tarefas SET estado='executando'")
        auth.iniciar()
        worker.executar_uma()
        self.assertEqual(self.api("resumo")["tarefas"][0]["estado"], "interrompida")
        nova = self.api("repetir", tarefa=job)
        self.api("cancelar", tarefa=nova)
        self.assertFalse(worker.executar_uma())

    def test_concorrencia_e_cancelamento(self):
        ficha = self.ficha()
        job = self.api("enfileirar", ficha=ficha, tipo="extrair")
        with self.assertRaises(ValueError):
            self.api("enfileirar", ficha=ficha, tipo="extrair")
        iniciou, seguir = threading.Event(), threading.Event()

        def pausar(*args):
            iniciou.set()
            seguir.wait(10)
            return TEXTO, 0, None

        self.converter.side_effect = pausar
        with ThreadPoolExecutor(1) as pool:
            primeira = pool.submit(worker.executar_uma)
            self.assertTrue(iniciou.wait(10))
            self.assertFalse(worker.executar_uma())
            self.api("cancelar", tarefa=job)
            seguir.set()
            primeira.result()
        self.assertEqual(self.api("resumo")["tarefas"][0]["estado"], "cancelada")

    def test_streamlit_sessoes(self):
        self.processar(self.ficha(), "extrair")
        app = AppTest.from_file("painel_admin.py", default_timeout=20).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.sidebar.radio)
        app.text_input[0].set_value("gestor")
        app.text_input[1].set_value(self.senha)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.metric)
        for aba in app.sidebar.radio[0].options:
            app.sidebar.radio[0].set_value(aba).run()
            self.assertFalse(app.exception, aba)
        outra = AppTest.from_file("painel_admin.py").run()
        self.assertFalse(outra.sidebar.radio)
        publica = AppTest.from_file("appOllamaLocal.py", default_timeout=20).run()
        self.assertTrue(publica.chat_input)
        self.assertNotIn("token", publica.session_state)
        app.sidebar.button[1].click().run()
        self.assertFalse(app.sidebar.radio)

    def test_reprocessar_apenas_selecao(self):
        ficha = self.ficha()
        job = self.processar(ficha, "extrair")
        self.converter.reset_mock()
        with self.assertRaises(ValueError):
            self.api("enfileirar", ficha=ficha, tipo="refazer", origem=job, selecao="2")
        nova = self.processar(ficha, "refazer", origem=job, selecao="3")
        self.assertEqual([c.args[2] for c in self.converter.call_args_list], [3])
        dados, _ = self.api("acompanhar", tarefa=nova)
        self.assertIn("Página 1", dados["markdown"])
        self.assertIn("Página 3", dados["markdown"])
        self.assertNotIn("Página 2", dados["markdown"])
        self.assertIsNone(self.api("resumo")["tarefas"][0]["decisao"])
        self.api("aprovar", tarefa=nova)
