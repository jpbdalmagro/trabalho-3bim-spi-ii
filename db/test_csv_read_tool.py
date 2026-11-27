import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import dotenv
import psycopg
from psycopg import ConnectionInfo, pq

from csv_read_tool import (
    APOSENTADOS, CARREIRAS, ErroImportador, carregar, importar, ler_registros, main, validar_destino,
)


def escrever_fonte(diretorio, fonte, linhas):
    caminho = diretorio / fonte.arquivo
    terminador = ";" if fonte == CARREIRAS else ""
    with caminho.open("w", encoding="latin-1") as arquivo:
        if fonte.preambulo:
            print(fonte.preambulo, file=arquivo)
        print(";".join(cabecalho for cabecalho, _, _ in fonte.campos) + terminador, file=arquivo)
        for linha in linhas:
            campos = [valor.ljust(largura) for valor, (_, _, largura) in zip(linha, fonte.campos, strict=True)]
            print(";".join(campos) + terminador, file=arquivo)
    return caminho


class ImportacaoTest(unittest.TestCase):
    def test_portaria_com_pontuacao_e_datas(self):
        campos = ["Nome Exemplo", "***00000***", "000003", "UNIVERSIDADE FEDERAL DO RIO GRANDE",
                  "FURG", "00000", "DOCENTE", "A", "I", "00", "000", "VOLUNTARIA",
                  '"Artigo 3"', 'PORT. 1; INCISO "A"; ART. 2', "10082025", "APOSENTADORIA",
                  "", "12.345,67"]
        with tempfile.TemporaryDirectory() as tmp:
            caminho = escrever_fonte(Path(tmp), APOSENTADOS, [campos])
            registro, = ler_registros(APOSENTADOS, caminho)
        self.assertEqual(len(registro), 18)
        self.assertEqual(registro[2:13], campos[2:13])
        self.assertEqual(registro[13:], [campos[13], date(2025, 8, 10), campos[15], None, "12345.67"])

    def test_carga_preserva_vinculo_sem_nome_e_separa_total(self):
        vinculo = ["", "***00000***", "001", "DOCENTE", "RS", "UNIVERSIDADE FEDERAL DO RIO GRANDE", "08", "2.000,03"]
        total = ["TOTAL DA CARREIRA 001:", "", "", "", "", "", "", "2.000,03"]
        cur = MagicMock()
        cur.fetchone.return_value = None
        with tempfile.TemporaryDirectory() as tmp:
            caminho = escrever_fonte(Path(tmp), CARREIRAS, [vinculo, total])
            self.assertTrue(importar(cur, CARREIRAS, caminho, "hash"))
            copia = cur.copy.return_value.__enter__.return_value
            copia.write_row.assert_called_once_with([*vinculo[:-1], "2000.03"])
            self.assertEqual(cur.executemany.call_args.args[1], [(total[0], "2000.03")])
            cur.fetchone.return_value = ("hash",)
            self.assertFalse(importar(cur, CARREIRAS, caminho, "hash"))
            self.assertEqual(cur.copy.call_count, 1)

    def test_linha_incompleta_identifica_arquivo_e_posicao(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = escrever_fonte(Path(tmp), CARREIRAS, [])
            with caminho.open("a", encoding="latin-1") as arquivo:
                print("linha;incompleta", file=arquivo)
            with self.assertRaisesRegex(ValueError, r"CARREIRA_082026\.csv, linha 3"):
                list(ler_registros(CARREIRAS, caminho))

    def test_carga_inicial_nunca_trunca(self):
        vinculo = ["Exemplo", "***00000***", "001", "DOCENTE", "RS", "ORG", "08", "2.000,03"]
        cur = MagicMock()
        cur.fetchone.return_value = None
        with tempfile.TemporaryDirectory() as tmp:
            caminho = escrever_fonte(Path(tmp), CARREIRAS, [vinculo])
            self.assertTrue(importar(cur, CARREIRAS, caminho, "hash", substituir=False))
        self.assertFalse(any("TRUNCATE" in chamada.args[0] for chamada in cur.execute.call_args_list))

    def test_carga_inicial_recusa_tabelas_com_registros_antes_de_abrir_csv(self):
        cur = MagicMock()
        cur.fetchone.return_value = (True,)
        with self.assertRaisesRegex(ErroImportador, "Já existem registros"):
            carregar(cur, inicial=True)
        self.assertIn("LOCK TABLE", cur.execute.call_args_list[0].args[0])
        cur.copy.assert_not_called()


class DestinoTest(unittest.TestCase):
    def setUp(self):
        self.url = "postgresql://teste:segredo@teste.neon.tech/neondb?sslmode=disable"
        self.connect = self.enterContext(patch.object(psycopg, "connect"))
        self.conn = self.connect.return_value.__enter__.return_value
        self.conn.info = MagicMock(spec_set=ConnectionInfo)
        self.conn.info.host = "teste.neon.tech"
        self.conn.pgconn = MagicMock(spec_set=pq.PGconn)
        self.conn.pgconn.ssl_in_use = True
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.dotenv = self.enterContext(patch.object(dotenv, "load_dotenv"))
        self.enterContext(patch.dict(os.environ, {"DATABASE_URL": self.url}, clear=True))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_esquema_exige_ssl_e_nao_abre_csv(self):
        self.cur.fetchone.side_effect = [("neondb",), None]
        self.assertEqual(main(["esquema", "--destino", "neon"]), 0)
        self.dotenv.assert_called_once_with(Path(__file__).resolve().parents[1] / ".env.local", override=False)
        self.connect.assert_called_once_with(self.url, connect_timeout=10, sslmode="require")
        self.assertIn("CREATE TABLE", self.cur.execute.call_args.args[0])
        self.cur.copy.assert_not_called()

    def test_neon_recusa_banco_diferente_antes_das_escritas(self):
        self.cur.fetchone.return_value = ("outro",)
        self.assertEqual(main(["esquema", "--destino", "neon"]), 1)
        self.assertEqual(self.cur.execute.call_args.args[0], "SELECT current_database()")

    def test_neon_recusa_modo_automatico_sem_conectar(self):
        self.assertEqual(main(["automatico", "--destino", "neon"]), 1)
        self.connect.assert_not_called()

    def test_modo_automatico_preserva_conexao_local_do_compose(self):
        os.environ.update(DATABASE_URL="", DB_HOST="db", DB_NAME="spi")
        self.conn.info.host = "db"
        self.conn.pgconn.ssl_in_use = False
        self.cur.fetchone.return_value = ("spi",)
        with patch("csv_read_tool.carregar") as carga:
            self.assertEqual(main([]), 0)
        self.assertEqual(self.connect.call_args.kwargs["host"], "db")
        self.assertEqual(self.connect.call_args.kwargs["dbname"], "spi")
        carga.assert_called_once_with(self.cur, inicial=False)

    def test_falha_na_carga_sai_da_transacao_com_excecao(self):
        self.cur.fetchone.return_value = ("neondb",)
        falha = RuntimeError("falha simulada")
        with patch("csv_read_tool.carregar", side_effect=falha):
            self.assertEqual(main(["carga-inicial", "--destino", "neon"]), 1)
        saida = self.connect.return_value.__exit__.call_args.args
        self.assertIs(saida[0], RuntimeError)
        self.assertIs(saida[1], falha)

    def test_erro_de_conexao_nao_exibe_url(self):
        self.connect.side_effect = RuntimeError(self.url)
        self.assertEqual(main(["esquema", "--destino", "neon"]), 1)
        self.assertIn("RuntimeError", self.stderr.getvalue())
        self.assertNotIn("segredo", self.stderr.getvalue())

    def test_debug_mostra_arquivo_linha_e_atributo_sem_mensagem_bruta(self):
        class FalhaTLS:
            @property
            def ssl_in_use(self):
                raise AttributeError(self_url, name="ssl_in_use")

        self_url = self.url
        self.conn.pgconn = FalhaTLS()
        self.assertEqual(main(["carga-inicial", "--destino", "neon", "--debug"]), 1)
        saida = self.stderr.getvalue()
        self.assertRegex(saida, r"csv_read_tool\.py:\d+ em validar_destino")
        self.assertIn("AttributeError", saida)
        self.assertIn("Atributo indisponível: ssl_in_use", saida)
        self.assertNotIn(self_url, saida)
        self.assertNotIn("segredo", saida)
        self.cur.copy.assert_not_called()

    def test_driver_real_expoe_ssl_no_pgconn_e_recusa_sessao_sem_tls(self):
        # O libpq rejeita o parâmetro inválido antes de abrir qualquer socket.
        pgconn = pq.PGconn.connect_start(b"parametro_invalido_para_teste=1")
        self.addCleanup(pgconn.finish)
        self.assertEqual(pgconn.status, pq.ConnStatus.BAD)
        conn = psycopg.Connection(pgconn)
        self.assertFalse(hasattr(conn.info, "ssl_in_use"))
        self.assertFalse(conn.pgconn.ssl_in_use)
        with self.assertRaisesRegex(ErroImportador, "sem SSL"):
            validar_destino(conn, self.cur, conn.info.host, "neondb", neon=True)
        self.cur.execute.assert_not_called()
