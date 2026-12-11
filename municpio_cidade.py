import argparse
import csv
import os
import sys
from pathlib import Path

import pandas as pd


SQL_INSERIR_MUNICIPIOS = """
    INSERT INTO GEO.MUNICIPIOS
        (IBGE_CODE, ID_FEDERATIVE_UNIT, NAME, ID)
    VALUES
        (:1, :2, :3, REPLACE(:4, '-', ''))
"""

SQL_INSERIR_CIDADES = """
    INSERT INTO GEO.CIDADES
        (ID, NAME, ID_MUNICIPALITY)
    VALUES
        (REPLACE(:1, '-', ''), :2, REPLACE(:3, '-', ''))
"""

SQL_INSERIR_CIDADES_MUNICIPIOS = """
    INSERT INTO GEO.CIDADES_MUNICIPIOS
        (ID_CIDADE, NAME_CIDADE, ID_MUNICIPALITY, NAME_SEM_ACENTO_CIDADE,
         IBGE_CODE, ID_FEDERATIVE_UNIT, NAME_MUNICIPIO, ID_MUNICIPIO,
         NAME_SEM_ACENTO_MUNICIPIO)
    VALUES
        (REPLACE(:1, '-', ''), :2, REPLACE(:3, '-', ''), :4, :5, :6, :7,
         REPLACE(:8, '-', ''), :9)
"""

SQL_INSERIR_CEP = """
    INSERT INTO GEO.CEP_VALIDO
        (ID, CEP, TYPE, NAME, NEIGHBORHOOD, ID_CITY, ID_FEDERATIVE_UNIT)
    VALUES
        (REPLACE(:1, '-', ''), :2, :3, :4, :5, REPLACE(:6, '-', ''), :7)
"""

COLUNAS_CEP = [
    "id",
    "cep",
    "type",
    "name",
    "neighborhood",
    "id_city",
    "id_federative_unit",
]

TAMANHO_LOTE = 10000


def carregar_csv_corrigindo_acentos(arquivo):
    codificacoes = [
        "utf-8-sig",
        "cp1252",
        "latin1"
    ]

    for encoding in codificacoes:
        try:
            df = pd.read_csv(arquivo, encoding=encoding)
            print(f"[OK] {arquivo.name} carregado usando {encoding}")
            return df

        except UnicodeDecodeError:
            continue

    raise ValueError(f"Não foi possível identificar a codificação de {arquivo}")


def validar_colunas(colunas_encontradas, colunas_esperadas, arquivo):
    ausentes = [
        coluna for coluna in colunas_esperadas if coluna not in colunas_encontradas
    ]
    if ausentes:
        raise ValueError(
            f"Colunas ausentes em {arquivo}: {', '.join(ausentes)}"
        )


def validar_colunas_dataframe(dataframe, colunas, arquivo):
    validar_colunas(dataframe.columns, colunas, arquivo)


def validar_csv_cep(arquivo):
    with arquivo.open("r", encoding="utf-8-sig", newline="") as entrada:
        leitor = csv.DictReader(entrada)
        if leitor.fieldnames is None:
            raise ValueError(f"O arquivo {arquivo.name} está vazio.")

        validar_colunas(
            leitor.fieldnames,
            COLUNAS_CEP,
            arquivo.name,
        )
        if len(set(leitor.fieldnames)) != len(leitor.fieldnames):
            raise ValueError(f"O arquivo {arquivo.name} tem colunas duplicadas.")

        quantidade = 0
        for numero_linha, registro in enumerate(leitor, start=2):
            if None in registro or any(
                registro.get(coluna) is None for coluna in COLUNAS_CEP
            ):
                raise ValueError(
                    f"Linha {numero_linha} inválida em {arquivo.name}."
                )
            quantidade += 1

    if quantidade == 0:
        raise ValueError(f"O arquivo {arquivo.name} não contém registros.")
    return quantidade


def iterar_lotes_csv(arquivo, colunas, tamanho_lote):
    with arquivo.open("r", encoding="utf-8-sig", newline="") as entrada:
        leitor = csv.DictReader(entrada)
        lote = []
        for registro in leitor:
            lote.append(
                tuple(valor_para_oracle(registro[coluna]) for coluna in colunas)
            )
            if len(lote) == tamanho_lote:
                yield lote
                lote = []
        if lote:
            yield lote


def truncar_tabelas(cursor):
    tabelas = (
        "GEO.CEP_VALIDO",
        "GEO.CIDADES_MUNICIPIOS",
        "GEO.CIDADES",
        "GEO.MUNICIPIOS",
    )
    for tabela in tabelas:
        print(f"Truncando {tabela}...")
        cursor.execute(f"TRUNCATE TABLE {tabela}")


def inserir_no_oracle(municipios, cidades, cidades_municipios, arquivos_cep):
    import oracledb

    variaveis_conexao = {
        "user": os.environ.get("ORACLE_USER"),
        "password": os.environ.get("ORACLE_PASSWORD"),
        "dsn": os.environ.get("ORACLE_DSN"),
    }
    ausentes = [
        nome.upper()
        for nome, valor in variaveis_conexao.items()
        if not valor
    ]
    if ausentes:
        raise RuntimeError(
            "Defina as variáveis de ambiente para conectar ao Oracle: "
            + ", ".join(ausentes)
        )

    validar_colunas_dataframe(
        municipios,
        ["ibge_code", "id_federative_unit", "name", "id"],
        "municipios.csv",
    )
    validar_colunas_dataframe(
        cidades,
        ["id", "name", "id_municipality"],
        "cidades.csv",
    )
    validar_colunas_dataframe(
        cidades_municipios,
        [
            "id_cidade",
            "name_cidade",
            "id_municipality",
            "name_sem_acento_cidade",
            "ibge_code",
            "id_federative_unit",
            "name_municipio",
            "id_municipio",
            "name_sem_acento_municipio",
        ],
        "cidades_municipios.csv",
    )
    if not arquivos_cep:
        raise FileNotFoundError("Nenhum arquivo cep_*.csv foi encontrado.")

    quantidades_cep = {
        arquivo: validar_csv_cep(arquivo)
        for arquivo in arquivos_cep
    }

    registros_municipios = [
        (
            valor_para_oracle(registro["ibge_code"]),
            valor_para_oracle(registro["id_federative_unit"]),
            valor_para_oracle(registro["name"]),
            valor_para_oracle(registro["id"]),
        )
        for registro in municipios.to_dict(orient="records")
    ]
    registros_cidades = [
        (
            valor_para_oracle(registro["id"]),
            valor_para_oracle(registro["name"]),
            valor_para_oracle(registro["id_municipality"]),
        )
        for registro in cidades.to_dict(orient="records")
    ]
    registros_cidades_municipios = [
        tuple(
            valor_para_oracle(registro[coluna])
            for coluna in (
                "id_cidade",
                "name_cidade",
                "id_municipality",
                "name_sem_acento_cidade",
                "ibge_code",
                "id_federative_unit",
                "name_municipio",
                "id_municipio",
                "name_sem_acento_municipio",
            )
        )
        for registro in cidades_municipios.to_dict(orient="records")
    ]

    conexao = oracledb.connect(**variaveis_conexao)
    try:
        with conexao.cursor() as cursor:
            truncar_tabelas(cursor)
            cursor.executemany(SQL_INSERIR_MUNICIPIOS, registros_municipios)
            cursor.executemany(SQL_INSERIR_CIDADES, registros_cidades)
            cursor.executemany(
                SQL_INSERIR_CIDADES_MUNICIPIOS,
                registros_cidades_municipios,
            )
            quantidade_ceps = 0
            for arquivo in arquivos_cep:
                for lote in iterar_lotes_csv(arquivo, COLUNAS_CEP, TAMANHO_LOTE):
                    cursor.executemany(SQL_INSERIR_CEP, lote)
                    quantidade_ceps += len(lote)

        quantidade_esperada = sum(quantidades_cep.values())
        if quantidade_ceps != quantidade_esperada:
            raise RuntimeError(
                f"Foram lidos {quantidade_ceps} CEPs, mas eram esperados "
                f"{quantidade_esperada}."
            )
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()

    print(
        "Importação concluída: "
        f"{len(registros_municipios)} municípios, "
        f"{len(registros_cidades)} cidades, "
        f"{len(registros_cidades_municipios)} relações cidade/município e "
        f"{quantidade_ceps} CEPs inseridos."
    )


def valor_para_oracle(valor):
    if valor is None or pd.isna(valor) or valor == "":
        return None
    return str(valor)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Exibe os CSVs ou importa os dados para o Oracle."
    )
    parser.add_argument(
        "--importar-oracle",
        action="store_true",
        help=(
            "Trunca e carrega os CSVs nas tabelas GEO.MUNICIPIOS, GEO.CIDADES, "
            "GEO.CIDADES_MUNICIPIOS e GEO.CEP_VALIDO."
        ),
    )
    argumentos = parser.parse_args()

    pasta_script = Path(__file__).resolve().parent

    municipios = carregar_csv_corrigindo_acentos(pasta_script / "municipios.csv")
    cidades = carregar_csv_corrigindo_acentos(pasta_script / "cidades.csv")
    cidades_municipios = carregar_csv_corrigindo_acentos(
        pasta_script / "cidades_municipios.csv"
    )

    if argumentos.importar_oracle:
        arquivos_cep = sorted(pasta_script.glob("cep_*.csv"))
        inserir_no_oracle(
            municipios,
            cidades,
            cidades_municipios,
            arquivos_cep,
        )
        return

    print("\nMunicípios (primeiras 20 linhas):")
    print(municipios.head(20).to_string(index=False))

    print("\nCidades (primeiras 20 linhas):")
    print(cidades.head(20).to_string(index=False))

    print("\nCidades e municípios (primeiras 20 linhas):")
    print(cidades_municipios.head(20).to_string(index=False))


if __name__ == "__main__":
    main()