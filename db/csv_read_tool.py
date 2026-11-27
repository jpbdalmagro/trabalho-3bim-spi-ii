"""Importa as duas bases do Executivo Federal e conserva as colunas de cada fonte."""
import argparse
import gzip
import hashlib
import os
import re
import sys
import traceback
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DIRETORIO = Path(__file__).resolve().parent


class ErroImportador(Exception):
    """Mensagem de operação que pode ser mostrada sem expor dados da conexão."""


class ErroDados(ValueError):
    """Diagnóstico do CSV que contém apenas a identificação da fonte e da linha."""


@dataclass(frozen=True)
class Fonte:
    arquivo: str
    tabela: str
    # Rótulo no cabeçalho, coluna no PostgreSQL e largura publicada do campo.
    campos: tuple[tuple[str, str, int], ...]
    preambulo: str | None = None


CARREIRAS = Fonte("CARREIRA_082026.csv", "carreiras", (
    ("Nome", "nome", 60),
    ("CPF", "cpf", 11),
    ("Código da carreira", "codigo_carreira", 3),
    ("Descrição do cargo emprego", "cargo", 40),
    ("UF da UPAG de vinculação", "uf", 2),
    ("Denominação do órgão de atuação", "orgao", 40),
    ("Mês de referência", "mes_referencia", 2),
    ("Valor da remuneração", "remuneracao", 18),
), preambulo="CARREIRA.082026")

APOSENTADOS = Fonte("APOSENTADOS_082025_FULL.csv", "aposentadorias", (
    ("Nome", "nome", 60),
    ("CPF", "cpf", 11),
    ("Matricula", "matricula", 12),
    ("Orgao", "orgao", 40),
    ("Sigla Orgao", "sigla_orgao", 10),
    ("Orgao vinculacao", "orgao_vinculacao", 5),
    ("Cargo emprego", "cargo", 40),
    ("Classe", "classe", 1),
    ("Padrao", "padrao", 3),
    ("Referencia", "referencia", 2),
    ("Nivel", "nivel", 3),
    ("Tipo aposentadoria", "tipo_aposentadoria", 27),
    ("Fund legal aposentadoria", "fundamento_legal", 40),
    ("Portaria aposentadoria", "portaria", 60),
    ("Dt ocorrencia inatividade", "data_inatividade", 8),
    ("Nome ocorrencia", "ocorrencia", 50),
    ("Dt ingresso servico publico", "data_ingresso_servico_publico", 8),
    ("Valor aposentadoria", "valor_aposentadoria", 14),
))

VALOR_BR = re.compile(r"-?(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]{2}")
ROTULO_TOTAL = re.compile(r"TOTAL (?:DA CARREIRA [0-9]{3}|GERAL):")


def localizar(fonte, diretorio):
    compactado = diretorio / (fonte.arquivo + ".gz")
    return compactado if compactado.is_file() else diretorio / fonte.arquivo


def abrir(caminho, modo, **kwargs):
    return (gzip.open if caminho.suffix == ".gz" else open)(caminho, modo, **kwargs)


def ler_registros(fonte, caminho):
    # Os separadores têm posição fixa. Um ';' ou uma aspa dentro de uma
    # portaria integra o texto original e não pode deslocar datas e proventos.
    padrao = ";".join(f"(.{{{largura}}})" for _, _, largura in fonte.campos)
    layout = re.compile(padrao + (";" if fonte == CARREIRAS else ""))
    with abrir(caminho, "rt", encoding="latin-1", newline="") as arquivo:
        if fonte.preambulo and arquivo.readline().strip() != fonte.preambulo:
            raise ErroDados(f"{fonte.arquivo}: identificação da edição inesperada")
        cabecalho = arquivo.readline().strip().removesuffix(";").split(";")
        if [c.strip() for c in cabecalho] != [c for c, _, _ in fonte.campos]:
            raise ErroDados(f"{fonte.arquivo}: cabeçalho incompatível")
        for numero, linha in enumerate(arquivo, 3 if fonte.preambulo else 2):
            m = layout.fullmatch(linha.rstrip("\r\n"))
            if not m:
                raise ErroDados(f"{fonte.arquivo}, linha {numero}: estrutura de campos inválida")
            campos = [s.strip() or None for s in m.groups()]
            valor = campos[-1]
            if valor is not None:
                if not VALOR_BR.fullmatch(valor):
                    raise ErroDados(f"{fonte.arquivo}, linha {numero}: valor monetário inválido")
                campos[-1] = valor.replace(".", "").replace(",", ".")
            # Dois vínculos de carreiras têm CPF, mas vieram sem nome.
            campos[0] = campos[0] or ""
            if fonte == APOSENTADOS:
                for i in (14, 16):
                    if campos[i]:
                        d = campos[i]
                        try:
                            campos[i] = date(int(d[4:]), int(d[2:4]), int(d[:2]))
                        except ValueError as exc:
                            raise ErroDados(f"{fonte.arquivo}, linha {numero}: data inválida") from exc
            yield campos


def importar(cur, fonte, caminho, assinatura, *, substituir=True):
    cur.execute("SELECT sha256 FROM importacoes WHERE fonte = %s", (fonte.tabela,))
    if cur.fetchone() == (assinatura,):
        print(f"{fonte.arquivo} já está carregado.", flush=True)
        return False

    print(f"Importando {fonte.arquivo}…", flush=True)
    # Os identificadores SQL abaixo vêm exclusivamente dos dois layouts acima.
    if substituir:
        cur.execute(f"TRUNCATE {fonte.tabela}")
    colunas = ", ".join(coluna for _, coluna, _ in fonte.campos)
    totais = []
    quantidade = 0
    with cur.copy(f"COPY {fonte.tabela} ({colunas}) FROM STDIN") as copia:
        for campos in ler_registros(fonte, caminho):
            if fonte == CARREIRAS and not any(campos[1:-1]) and ROTULO_TOTAL.fullmatch(campos[0]):
                totais.append((campos[0], campos[-1]))
            else:
                copia.write_row(campos)
                quantidade += 1
    if not quantidade:
        raise ErroDados(f"{fonte.arquivo} não contém registros de servidores")
    if fonte == CARREIRAS:
        if substituir:
            cur.execute("TRUNCATE totais_carreira")
        cur.executemany("INSERT INTO totais_carreira (rotulo, valor) VALUES (%s, %s)", totais)
    cur.execute("""
        INSERT INTO importacoes (fonte, arquivo, sha256, registros) VALUES (%s, %s, %s, %s)
        ON CONFLICT (fonte) DO UPDATE SET arquivo = EXCLUDED.arquivo, sha256 = EXCLUDED.sha256,
            registros = EXCLUDED.registros, importado_em = now()
    """, (fonte.tabela, fonte.arquivo, assinatura, quantidade))
    print(f"{quantidade} vínculos lidos de {fonte.arquivo}.", flush=True)
    return True


def configurar_conexao(url, destino, etapa, ler_conninfo):
    if not url and destino == "neon":
        raise ErroImportador("Defina DATABASE_URL para usar o destino Neon.")
    if url:
        if not url.startswith(("postgresql://", "postgres://")):
            raise ErroImportador("DATABASE_URL deve ser uma URL PostgreSQL.")
        parametros = ler_conninfo(url)
        host = parametros.get("host", "")
        banco = parametros.get("dbname", "")
        if not host or not banco or "," in host or parametros.get("hostaddr") or parametros.get("service"):
            raise ErroImportador("Informe um único host e o banco na DATABASE_URL, sem hostaddr ou service.")
        neon = host.rstrip(".").lower().endswith(".neon.tech")
        if destino == "neon" and not neon:
            raise ErroImportador("Destino recusado. A DATABASE_URL deve apontar para o Neon.")
        if destino == "local" and host not in {"localhost", "127.0.0.1", "::1", "db"}:
            raise ErroImportador("Destino recusado. Para Neon, selecione --destino neon.")
        if etapa == "automatico" and neon:
            raise ErroImportador("No Neon, use as etapas esquema e carga-inicial.")
        opcoes = {"connect_timeout": 10}
        if neon:
            modo_ssl = parametros.get("sslmode")
            opcoes["sslmode"] = modo_ssl if modo_ssl in {"require", "verify-ca", "verify-full"} else "require"
        return (url,), opcoes, host, banco

    host = os.getenv("DB_HOST", "localhost")
    banco = os.getenv("DB_NAME", "spi")
    if not host or "," in host or host.rstrip(".").lower().endswith(".neon.tech") or not banco:
        raise ErroImportador("Destino local inválido. Para Neon, use DATABASE_URL e --destino neon.")
    return (), {
        "host": host, "port": os.getenv("DB_PORT", "5432"), "dbname": banco,
        "user": os.getenv("DB_USER", "spi"), "password": os.getenv("DB_PASSWORD", "spi"),
        "connect_timeout": 10,
    }, host, banco


def criar_esquema(cur, *, neon):
    if neon:
        cur.execute("SELECT relkind FROM pg_class WHERE oid = to_regclass('public.servidores')")
        tipo = cur.fetchone()
        if tipo is not None and tipo != ("v",):
            raise ErroImportador("O destino já tem uma relação servidores que não é a visão esperada.")
    cur.execute((DIRETORIO / "db.sql").read_text(encoding="utf-8"))


def garantir_carga_inicial(cur):
    cur.execute("""
        LOCK TABLE carreiras, aposentadorias, totais_carreira, importacoes
        IN ACCESS EXCLUSIVE MODE NOWAIT
    """)
    cur.execute("""
        SELECT EXISTS (SELECT FROM carreiras) OR EXISTS (SELECT FROM aposentadorias)
            OR EXISTS (SELECT FROM totais_carreira) OR EXISTS (SELECT FROM importacoes)
    """)
    if cur.fetchone()[0]:
        raise ErroImportador("Carga inicial cancelada. Já existem registros ou marcas de importação.")


def carregar(cur, *, inicial):
    if inicial:
        garantir_carga_inicial(cur)
    dados = Path(os.getenv("DATA_DIR", DIRETORIO))
    alteradas = []
    for fonte in (CARREIRAS, APOSENTADOS):
        caminho = localizar(fonte, dados)
        with abrir(caminho, "rb") as arquivo:
            assinatura = hashlib.file_digest(arquivo, "sha256").hexdigest()
        if importar(cur, fonte, caminho, assinatura, substituir=not inicial):
            alteradas.append(fonte.tabela)
    print("Verificando índices de consulta…", flush=True)
    cur.execute((DIRETORIO / "indices.sql").read_text(encoding="utf-8"))
    if alteradas:
        cur.execute("REFRESH MATERIALIZED VIEW orgaos")
        for tabela in [*alteradas, "orgaos"]:
            cur.execute(f"ANALYZE {tabela}")


def validar_destino(conn, cur, host, banco, *, neon):
    if conn.info.host != host or (neon and not conn.pgconn.ssl_in_use):
        raise ErroImportador("Host conectado difere do configurado ou está sem SSL no Neon.")
    cur.execute("SELECT current_database()")
    if cur.fetchone() != (banco,):
        raise ErroImportador("Banco conectado difere do configurado.")


def diagnosticar_erro(exc):
    # Mensagens do driver e do interpretador podem conter URLs, SQL ou dados do CSV.
    # Mostre a pilha sem código-fonte ou variáveis e use apenas causas estruturadas.
    vistos = set()
    while exc is not None and id(exc) not in vistos:
        vistos.add(id(exc))
        print(f"Debug: {type(exc).__name__}", file=sys.stderr)
        frames = list(traceback.walk_tb(exc.__traceback__))
        for frame, linha in frames:
            codigo = frame.f_code
            print(f"  {Path(codigo.co_filename).name}:{linha} em {codigo.co_name}", file=sys.stderr)
        if isinstance(exc, ErroDados):
            print(f"  {exc}", file=sys.stderr)
        elif isinstance(exc, AttributeError) and any(exc.name in f.f_code.co_names for f, _ in frames):
            print(f"  Atributo indisponível: {exc.name}", file=sys.stderr)
        elif isinstance(exc, OSError) and isinstance(exc.errno, int):
            print(f"  Erro do sistema: {os.strerror(exc.errno)} (errno {exc.errno})", file=sys.stderr)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("etapa", nargs="?", default="automatico",
                        choices=("esquema", "carga-inicial", "automatico"),
                        help="cria o esquema, carrega tabelas vazias ou mantém a atualização automática local")
    parser.add_argument("--destino", choices=("local", "neon"), default="local",
                        help="destino esperado da conexão (padrão: local)")
    parser.add_argument("--debug", action="store_true",
                        help="mostra a pilha de erro sem URLs, credenciais ou dados do CSV")
    args = parser.parse_args(argv)

    try:
        import psycopg
        from dotenv import load_dotenv
        from psycopg.conninfo import conninfo_to_dict

        load_dotenv(DIRETORIO.parent / ".env.local", override=False)
        if os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE"):
            raise ErroImportador("Remova PGHOSTADDR e PGSERVICE para validar o destino da conexão.")
        url = os.getenv("DATABASE_URL", "").strip()
        pos, opcoes, host, banco = configurar_conexao(url, args.destino, args.etapa, conninfo_to_dict)
        neon = args.destino == "neon"

        # Uma transação para os dois arquivos, os índices e o catálogo.
        with psycopg.connect(*pos, **opcoes) as conn, conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            validar_destino(conn, cur, host, banco, neon=neon)
            if neon:
                cur.execute("SET LOCAL search_path TO public")
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('spi.importar_servidores'))")
            if args.etapa != "carga-inicial":
                criar_esquema(cur, neon=neon)
            if args.etapa != "esquema":
                carregar(cur, inicial=args.etapa == "carga-inicial")
        print("Esquema criado." if args.etapa == "esquema" else "Banco pronto para consulta.", flush=True)
        return 0
    except ErroImportador as exc:
        print(str(exc), file=sys.stderr)
        if args.debug:
            diagnosticar_erro(exc)
    except Exception as exc:
        # Erros do driver e do COPY podem incluir a URL ou o conteúdo de registros.
        codigo = getattr(exc, "sqlstate", None)
        detalhe = f", SQLSTATE {codigo}" if isinstance(codigo, str) and re.fullmatch(r"[A-Z0-9]{5}", codigo) else ""
        print(f"Falha na etapa {args.etapa} ({type(exc).__name__}{detalhe}).", file=sys.stderr)
        if args.debug:
            diagnosticar_erro(exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
