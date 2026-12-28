"""Ensaio externo opcional. Exige Playwright e Chromium na máquina geradora."""
import argparse
import asyncio
import json
from pathlib import Path
import re
from time import monotonic

MARCA = re.compile(r"UNIRTESTE[0-9]{4}")


async def sessao(browser, args, n, barreira):
    contexto = await browser.new_context(accept_downloads=True)
    pagina = await contexto.new_page()
    pagina.set_default_timeout(90000)
    marca = f"UNIRTESTE{n:04d}"
    medicoes = []
    try:
        await pagina.goto(args.url)
        campo = pagina.locator('[data-testid="stChatInput"] textarea')
        await campo.wait_for()
        await pagina.get_by_text(re.compile("Curso ativo:.*Ciência da Computação")).first.wait_for()
        mensagens = pagina.locator('[data-testid="stChatMessage"]')
        await asyncio.wait_for(barreira.wait(), timeout=120)
        perguntas = [f"Qual a carga horária de Programação II? {marca}",
                     "Qual o pré-requisito de Programação II?",
                     "E qual a carga horária dessa disciplina?", "Programação II.",
                     "Qual é o objetivo geral do curso?"]
        for caso, pergunta in enumerate(perguntas, 1):
            anterior = await mensagens.count()
            await campo.fill(pergunta)
            t = monotonic()
            await campo.press("Enter")
            resposta = mensagens.nth(anterior+1)
            await resposta.locator('[data-testid="stMarkdownContainer"], [role="alert"]').first.wait_for()
            await pagina.wait_for_function("""() => {
                const m = [...document.querySelectorAll('[data-testid="stChatMessage"]')].at(-1)
                return m && m.innerText.trim() && !/Consultando o PPC|Elaborando resposta/.test(m.innerText)
            }""")
            primeira = monotonic()-t
            await resposta.locator('[data-testid="stStatusWidget"], [data-testid="stExpander"]').first.wait_for(state="hidden")
            await pagina.wait_for_function("""() => !document.querySelector('[data-testid="stApp"][data-test-script-state="running"]')""")
            duracao = monotonic()-t
            texto = await resposta.inner_text()
            if set(MARCA.findall(await pagina.locator("body").inner_text())) != {marca}:
                raise AssertionError("Mistura ou ausência de marcador no DOM")
            if caso == 4 and "100h" not in texto:
                raise AssertionError("Continuidade incorreta")
            if re.search("ocupado|tempo de espera|Não foi possível|indisponível", texto):
                raise AssertionError("Resposta técnica no navegador")
            medicoes.append(dict(caso=caso, primeira_visivel=primeira, segundos=duracao))
        async with pagina.expect_download() as evento:
            await pagina.get_by_text("Exportar minhas conversas", exact=False).first.click()
        arquivo = await (await evento.value).path()
        if set(MARCA.findall(arquivo.read_text())) != {marca}:
            raise AssertionError("Mistura ou ausência de marcador na exportação")
        return medicoes
    finally:
        await contexto.close()


async def main(args):
    from playwright.async_api import async_playwright
    async with async_playwright() as motor:
        browser = await motor.chromium.launch()
        barreira = asyncio.Barrier(args.usuarios)
        try:
            resultados = await asyncio.gather(*(sessao(browser, args, i, barreira)
                                                for i in range(args.usuarios)), return_exceptions=True)
        finally:
            await browser.close()
    falhas = [type(r).__name__ for r in resultados if isinstance(r, BaseException)]
    with args.saida.open("x") as f:
        json.dump(dict(usuarios=args.usuarios, falhas=falhas,
                       medicoes=[r for r in resultados if isinstance(r, list)]), f)
    if falhas:
        raise SystemExit(f"{len(falhas)} sessões falharam. Suspenda a progressão.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--usuarios", type=int, choices=(1, 5, 10, 20, 50), required=True)
    parser.add_argument("--saida", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
