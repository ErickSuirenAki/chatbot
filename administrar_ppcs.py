"""Administração local dos PPCs publicados."""
import argparse
import json

import publicacoes_ppc as ppc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raiz", default="chroma_db")
    comandos = parser.add_subparsers(required=True)
    for funcao in (ppc.listar, ppc.status, ppc.publicar, ppc.historico, ppc.reverter, ppc.desativar):
        cmd = comandos.add_parser(funcao.__name__)
        cmd.set_defaults(funcao=funcao)
        cmd.add_argument("--curso", required=True)
        if funcao in (ppc.publicar, ppc.reverter):
            cmd.add_argument("--revisao", required=True)
    args = vars(parser.parse_args(argv))
    funcao = args.pop("funcao")
    try:
        print(json.dumps(funcao(**args), ensure_ascii=False, indent=2))
    except Exception as erro:
        parser.error(str(erro))


if __name__ == "__main__":
    main()
