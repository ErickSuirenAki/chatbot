"""Fichas isoladas, OCR simulado e Chroma real com vetores sintéticos."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_painel
import admin_servico
import matrizes as mat
import publicacoes_ppc as pub
from qualidade_textual import alertas
from resposta_estruturada import responder_estruturado


def disciplina(ident, nome, **kw):
    return dict(id=ident, nome=nome, natureza="obrigatoria", pagina=1, **kw)


def grade():
    return [disciplina("a", "Álgebra", codigo="MAT01", total=60, teorica=40, pratica=20, periodo=1),
            disciplina("b", "Cálculo", codigo="MAT02", pre=["a"], periodo=2, total=80),
            disciplina("c", "Análise", pre=["b"], co=["a"], periodo=3, total=40)]


class ValidacoesTest(unittest.TestCase):
    def test_alertas_corrompido(self):
        trecho = "Já o Estado de Ron oii o aocio oc aoiia oaioa oc aocio bovinos, soja e milho."
        self.assertTrue(any("vogais" in a for a in alertas(trecho)))
        for t in ["a a a a a a a", "erro erro erro erro", "texto \ufffd", "60O h",
                  "Código MAT1O2", "|A|B|\n|A|", "|Teoria|Prática|Total|\n|20|20|80|"]:
            self.assertTrue(alertas(t), t)

    def test_legitimos(self):
        for t in ["UNIR, CNPq, PPC e BAAI", "Povo Paiter Suruí, Karitiana e Wari’",
                  "Escherichia coli e Orquídeas", "∑ x² + y² = 42", "Machado de Assis"]:
            self.assertEqual(alertas(t), [])

    def test_campos_invalidos(self):
        for erro in (dict(nome=""), dict(periodo=0), dict(total=-2), dict(total=float("nan")),
                     dict(outras={"Extensão":-3}), dict(pagina=2), dict(codigo="=CMD()"),
                     dict(creditos=True), dict(natureza="inexistente")):
            with self.subTest(erro=erro), self.assertRaises(ValueError):
                mat.validar([dict(grade()[0], **erro)], [1])

    def test_requisitos(self):
        for erro in (dict(pre=["c"]), dict(pre=["x"]), dict(co=["a"]), dict(pre=["a"]),
                     dict(codigo="mat02"), dict(alternativas=["b"])):
            linhas = grade()
            linhas[0].update(erro)
            with self.subTest(erro=erro), self.assertRaises(ValueError):
                mat.validar(linhas, [1])

    def test_avisos_e_alternativas(self):
        linhas = grade()
        linhas[1].update(pre=[], alternativas=["c","a"], co=["c"])
        linhas[0].update(total=75)
        itens, avisos = mat.validar(linhas, [1], True)
        self.assertEqual(len(itens),3)
        self.assertTrue(any("soma" in aviso for aviso in avisos))

    def test_csv_json(self):
        itens, _ = mat.validar(grade(), [1])
        for fmt in ("csv","json"):
            self.assertEqual(mat.importar(mat.exportar(itens, fmt).encode(), fmt), itens)
        for arquivo, fmt in [(b"a;b","csv"), (b"[]","json"), (b'[{"id":"a","id":"b"}]',"json"),
                             (b"print(1)", "py"), (b"x"*2100000,"csv")]:
            with self.assertRaises(ValueError):
                mat.importar(arquivo,fmt)

    def test_migracao_legada_sem_executar(self):
        with patch("runpy.run_path",side_effect=AssertionError):
            for curso, n in [("pedagogia",77),("ciencia_computacao",69)]:
                linhas = mat.legado(curso)
                self.assertEqual(len(mat.validar(linhas,[])[0]), n)
                if curso == "pedagogia":
                    self.assertTrue(all(d["creditos"] is None for d in linhas if d["natureza"] == "optativa"))
                with self.assertRaises(ValueError):
                    mat.validar(linhas,[],True)


class VersoesTest(unittest.TestCase):
    setUpClass = classmethod(test_painel.PainelTest.setUpClass.__func__)
    setUp = test_painel.PainelTest.setUp
    api = test_painel.PainelTest.api
    ficha = test_painel.PainelTest.ficha
    processar = test_painel.PainelTest.processar

    def relatorio(self, tarefa):
        return self.api("acompanhar", tarefa=tarefa)[0]

    def salvar(self, ficha, itens, versao=0):
        return self.api("salvar_matriz", ficha=ficha, itens=itens, versao=versao)

    def aprovar_matriz(self, ficha, v):
        return self.api("aprovar_matriz", ficha=ficha, versao=v, confirmar=True)

    def corrigir(self, t, n=1):
        return self.api("corrigir", tarefa=t, pagina=n, motivo="Conferência no original",
                        texto="Texto humano corrigido da página original sobre o projeto pedagógico do curso.")

    def test_rascunho_historico_e_restauracao(self):
        f = self.ficha()
        t = self.processar(f,"extrair")
        bruto = self.relatorio(t)
        self.api("aprovar", tarefa=t)
        nova = self.corrigir(t)
        self.assertEqual(self.relatorio(t), bruto)
        self.assertNotEqual(self.relatorio(nova)["texto_sha256"], bruto["texto_sha256"])
        for versao in (t,nova):
            with self.assertRaises(ValueError):
                self.api("enfileirar", ficha=f, origem=versao, tipo="indexar")
        restaurada = self.api("corrigir", tarefa=nova, pagina=1, motivo="Restaurar texto", restaurar=True)
        self.assertEqual(self.relatorio(restaurada)["markdown"], bruto["markdown"])
        eventos = self.api("edicoes",ficha=f)
        self.assertEqual(len(eventos),2)
        self.assertEqual(eventos[0]["usuario"],"gestor")
        self.assertEqual(eventos[0]["posterior"],eventos[1]["anterior"])

    def test_preserva_correcao_seletiva(self):
        f = self.ficha()
        t = self.corrigir(self.processar(f,"extrair"))
        with self.assertRaises(ValueError):
            self.api("enfileirar",ficha=f,tipo="refazer",origem=t,selecao="1")
        nova = self.processar(f,"refazer",origem=t,selecao="3")
        r = self.relatorio(nova)
        self.assertIn("Texto humano",r["markdown"])
        self.assertTrue(r["diagnostico"]["paginas"][0]["revisada"])
        self.assertIsNone(self.api("resumo")["tarefas"][0]["decisao"])

    def test_seguranca(self):
        f = self.ficha()
        for acao in ("edicoes","salvar_matriz","corrigir","importar_matriz","exportar_matriz","aprovar_matriz"):
            with self.assertRaises(PermissionError):
                admin_servico.executar("sem-sessao",acao,ficha=f)
        with self.assertRaises(ValueError):
            self.api("prever_matriz", ficha=f, versao=0, formato="legado")
        t = self.processar(f,"extrair")
        with self.assertRaises(ValueError):
            self.corrigir(t, 2)

    def test_importacao_confirmacao_conflitos(self):
        f = self.ficha()
        v = self.salvar(f,grade()[:1])
        novas = grade()
        novas[0]["total"] = 70
        dados = dict(ficha=f,versao=v,formato="json",conteudo=json.dumps(novas).encode())
        plano = self.api("prever_matriz", **dados)
        self.assertEqual([d["acao"] for d in plano["mudancas"]],["Alterar","Inserir","Inserir"])
        for aceite, selo in [(True,"alterado"), (False,plano["selo"])]:
            with self.assertRaises(ValueError):
                self.api("importar_matriz", confirmar=aceite, previa=selo, **dados)
        self.api("importar_matriz", confirmar=True, previa=plano["selo"], **dados)
        with self.assertRaises(ValueError):
            self.salvar(f,grade(),v)
        self.assertEqual(len(self.api("matriz",ficha=f)["itens"]),3)

    def test_isolamento_e_remocao(self):
        f, outro = self.ficha(), self.ficha("outro")
        v = self.aprovar_matriz(f,self.salvar(f,grade()))
        self.assertEqual(self.api("matriz", ficha=outro)["itens"],[])
        with self.assertRaises(ValueError):
            self.salvar(f,grade()[:2],v)
        self.api("salvar_matriz",ficha=f,itens=grade()[:2],versao=v,confirmar=True)
        self.assertEqual(self.api("matriz",ficha=f)["estado"],"rascunho")

    def test_matriz_publicacao_correcao_reversao(self):
        f = self.ficha()
        t = self.processar(f,"extrair")
        self.api("aprovar", tarefa=t)
        m = self.aprovar_matriz(f,self.salvar(f,grade()))

        def indexar(origem):
            return self.relatorio(self.processar(f,"indexar",origem=origem))["revisao_id"]

        def consultar(q):
            ref = pub.catalogo(self.banco)["teste"]
            base, _ = pub.fontes(self.banco,"teste",ref)
            return responder_estruturado(q,base,"teste")

        rev1 = indexar(t)
        self.api("publicar",curso="teste",revisao=rev1,confirmar=True)
        self.assertIn("60h",consultar("Qual a carga horária de MAT01?"))
        self.assertIn("Álgebra",consultar("Qual o pré-requisito de Cálculo?"))
        self.assertIn("Cálculo",consultar("Quais disciplinas dependem de Álgebra?"))
        self.assertIn("Álgebra",consultar("Qual a cadeia de pré-requisitos de Análise?"))
        self.assertIn("Álgebra",consultar("Quais são os correquisitos de Análise?"))
        outra = grade()
        outra[0]["total"] = 90
        v = self.salvar(f,outra,m)
        self.assertIn("60h",consultar("Qual a carga horária total de Álgebra?"))
        with self.assertRaises(ValueError):
            self.api("enfileirar",ficha=f,tipo="indexar",origem=t)
        self.aprovar_matriz(f,v)
        rev2 = indexar(t)
        self.assertNotEqual(rev1,rev2)
        self.assertIn("60h",consultar("Qual a carga horária total de Álgebra?"))
        self.api("publicar",curso="teste",revisao=rev2,confirmar=True)
        self.assertIn("90h",consultar("Qual a carga horária total de Álgebra?"))
        corrigida = self.corrigir(t)
        self.api("aprovar", tarefa=corrigida)
        rev3 = indexar(corrigida)
        self.assertNotEqual(rev2, rev3)
        self.api("publicar",curso="teste",revisao=rev3,confirmar=True)
        _,texto = pub.fontes(self.banco,"teste",pub.catalogo(self.banco)["teste"])
        self.assertIn("Texto humano",str(texto))
        self.assertNotIn("Página 1 Universidade",str(texto))
        self.api("reverter",curso="teste",revisao=rev1,confirmar=True)
        self.assertIn("60h",consultar("Qual a carga horária total de Álgebra?"))

    def test_sugestoes_exigem_conferencia(self):
        f = self.ficha()
        self.converter.side_effect = lambda *a: (
            "| Código | Disciplina |\n| --- | --- |\n| MAT01 | Álgebra |\n\n" + "Dados institucionais do curso.",1,.99)
        tarefa = self.processar(f, "extrair")
        sugestoes = self.api("sugestoes", tarefa=tarefa)
        self.assertEqual(sugestoes[0],dict(nome="Álgebra",codigo="MAT01",pagina=1))
        self.assertFalse(self.api("matriz",ficha=f)["itens"])

    def test_painel_correcao_e_cadastro(self):
        from streamlit.testing.v1 import AppTest
        f = self.ficha()
        self.processar(f,"extrair")
        app = AppTest.from_file("painel_admin.py",default_timeout=30)
        app.session_state.token = self.token
        app.run()
        app.sidebar.radio[0].set_value("Processamentos").run()
        self.assertFalse(app.exception)
        app.text_area[0].set_value("Conferência humana da página original e dos conteúdos da disciplina.")
        next(w for w in app.text_input if "Justificativa" in w.label).set_value("Original conferido")
        next(w for w in app.button if "Marcar página" in w.label or "Salvar página" in w.label).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(self.api("edicoes",ficha=f)),1)
        app.sidebar.radio[0].set_value("Matrizes curriculares").run()
        self.assertFalse(app.exception)
        next(w for w in app.text_input if w.label=="Nome da disciplina").set_value("Álgebra")
        next(w for w in app.selectbox if w.label=="Natureza").set_value("obrigatoria")
        next(w for w in app.number_input if w.label=="Página original").set_value(1)
        next(w for w in app.button if w.label=="Salvar como rascunho").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.api("matriz",ficha=f)["itens"][0]["nome"],"Álgebra")
