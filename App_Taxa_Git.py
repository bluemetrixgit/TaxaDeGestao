import pandas as pd
import numpy as np
import streamlit as st
import datetime
from io import BytesIO
import re
import os
import requests


def converter_taxa(valor):
    """
    Converte a taxa de gestão para formato decimal.

    Exemplos:
    - 0.012 (número do Excel formatado como 1,20%) -> 0.012
    - "1,20%" -> 0.012
    - "0,50%" -> 0.005
    - "1.20%" -> 0.012
    - "0,012" -> 0.012 (texto sem símbolo de %)
    """
    if pd.isna(valor):
        return np.nan

    if isinstance(valor, str):
        valor = valor.strip()

        if not valor:
            return np.nan

        if '%' in valor:
            valor = valor.replace('%', '').replace(' ', '')

            # Quando há ponto e vírgula, considera ponto como milhar
            # e vírgula como separador decimal (ex.: 1.234,56%).
            if ',' in valor and '.' in valor:
                valor = valor.replace('.', '').replace(',', '.')
            elif ',' in valor:
                valor = valor.replace(',', '.')
            # Se houver somente ponto, considera-o como decimal.

            try:
                return float(valor) / 100
            except ValueError:
                return np.nan

        # Mantém o comportamento anterior para taxas sem símbolo de %.
        valor = valor.replace(',', '.')

    return pd.to_numeric(valor, errors='coerce')


class CalculandoTaxadeGestao:
    def __init__(self):
        self.planilha_controle = None
        self.pl_data = []

    def load_control_file(self, uploaded_planilha_de_controle, broker):
        """Carrega a planilha de controle para a aba da corretora selecionada."""
        try:
            # Retorna o arquivo para o início caso já tenha sido lido anteriormente.
            uploaded_planilha_de_controle.seek(0)

            self.planilha_controle = pd.read_excel(
                uploaded_planilha_de_controle,
                sheet_name=broker,
                skiprows=1
            )

            if broker == 'BTG':
                self.planilha_controle['Conta'] = (
                    self.planilha_controle['Conta']
                    .fillna('')
                    .astype(str)
                    .str.strip()
                    .str.replace(r'\.0$', '', regex=True)
                )
                self.planilha_controle['Conta'] = self.planilha_controle['Conta'].apply(
                    lambda x: x.zfill(9) if x.isdigit() else ''
                )

            elif broker in ['Safra', 'Ágora']:
                self.planilha_controle['Conta'] = (
                    self.planilha_controle['Conta']
                    .fillna('')
                    .astype(str)
                    .str.strip()
                    .str.replace(r'\.0$', '', regex=True)
                )

            # Remove contas vazias ou com menos de 5 caracteres.
            self.planilha_controle = self.planilha_controle[
                self.planilha_controle['Conta'].notna()
                & (self.planilha_controle['Conta'].str.strip() != '')
                & (self.planilha_controle['Conta'].str.len() >= 5)
            ].copy()

            self.planilha_controle = self.planilha_controle[
                ['Cliente', 'Conta', 'Taxa de Gestão']
            ].copy()

            self.planilha_controle.rename(
                columns={
                    'Taxa de Gestão': 'Taxa_de_Gestão',
                    'Conta': 'conta'
                },
                inplace=True
            )

        except Exception as e:
            st.error(
                f"Erro ao carregar planilha de controle (aba {broker}): {e}"
            )
            return False

        return True

    def load_pl_file(self, uploaded_pl, file_name, broker, year):
        """Carrega um arquivo de PL e extrai a data do nome do arquivo."""
        try:
            uploaded_pl.seek(0)

            match = re.search(r'(\d{2}\.\d{2})\.xlsx$', file_name)
            if not match:
                st.error(
                    f"Nome do arquivo '{file_name}' não contém data no formato "
                    "'DD.MM.xlsx'. Pulando arquivo."
                )
                return False

            date_str = match.group(1)

            try:
                date = datetime.datetime.strptime(
                    f"{date_str}.{year}",
                    '%d.%m.%Y'
                )
            except ValueError:
                st.error(
                    f"Data inválida no nome do arquivo '{file_name}'. "
                    "Use o formato 'DD.MM.xlsx' com um ano válido. Pulando arquivo."
                )
                return False

            if broker == 'Safra':
                pl = pd.read_excel(uploaded_pl, skiprows=2)
                pl = pl[pl['Ativo'] != 'RDVT13'].copy()

                pl['PL'] = (
                    pl['PL']
                    .astype(str)
                    .str.replace(',', '', regex=False)
                )
                pl['PL'] = pd.to_numeric(pl['PL'], errors='coerce')

                pl['Conta'] = (
                    pl['Conta']
                    .fillna('')
                    .astype(str)
                    .str.strip()
                    .str.replace(r'\.0$', '', regex=True)
                )

                pl = pl[
                    pl['Conta'].notna()
                    & (pl['Conta'].str.strip() != '')
                    & (pl['Conta'].str.len() >= 5)
                ]

                pl = pl.groupby('Conta', as_index=False)['PL'].sum()

                pl = pl[
                    ['Conta', 'PL']
                ].rename(
                    columns={'Conta': 'conta', 'PL': 'VALOR'}
                )

            elif broker == 'BTG':
                pl = pd.read_excel(uploaded_pl)

                pl['Conta'] = (
                    pl['Conta']
                    .fillna('')
                    .astype(str)
                    .str.strip()
                    .str.replace(r'\.0$', '', regex=True)
                )

                pl['Conta'] = pl['Conta'].apply(
                    lambda x: x.zfill(9) if x.isdigit() else ''
                )

                pl = pl[
                    pl['Conta'].notna()
                    & (pl['Conta'].str.strip() != '')
                    & (pl['Conta'].str.len() >= 5)
                ].copy()

                pl = pl[
                    ['Conta', 'Valor']
                ].rename(
                    columns={'Conta': 'conta', 'Valor': 'VALOR'}
                )

            else:
                st.error(f"Corretora não suportada nesta função: {broker}")
                return False

            pl['Data'] = date
            self.pl_data.append(pl)
            return True

        except Exception as e:
            st.error(f"Erro ao carregar arquivo PL '{file_name}': {e}")
            return False

    def calculate_daily_fees(self):
        """Calcula as taxas diárias e organiza PL e taxa lado a lado."""
        if (
            self.planilha_controle is None
            or not isinstance(self.planilha_controle, pd.DataFrame)
            or self.planilha_controle.empty
            or len(self.pl_data) == 0
        ):
            st.error("Planilha de controle ou arquivos PL não carregados.")
            return None, None, None

        pl_combined = pd.concat(self.pl_data, ignore_index=True)

        # Evita duplicidade da mesma conta na mesma data.
        pl_combined = pl_combined.drop_duplicates(
            subset=['conta', 'Data'],
            keep='last'
        )

        calculo_diario = 1 / 252

        tx_gestao = pd.merge(
            self.planilha_controle,
            pl_combined,
            on='conta',
            how='outer'
        )

        tx_gestao = tx_gestao[
            ['Cliente', 'conta', 'Taxa_de_Gestão', 'VALOR', 'Data']
        ].dropna(subset=['conta'])

        # Identifica contas sem PL e contas de PL sem taxa cadastrada.
        unmatched_control = (
            tx_gestao.loc[tx_gestao['VALOR'].isna(), 'conta']
            .dropna()
            .unique()
        )

        unmatched_pl = (
            tx_gestao.loc[tx_gestao['Taxa_de_Gestão'].isna(), 'conta']
            .dropna()
            .unique()
        )

        # CORREÇÃO:
        # Converte taxas numéricas e taxas armazenadas como texto com "%".
        # Ex.: "1,20%" passa a ser 0.012 e "0,50%" passa a ser 0.005.
        tx_gestao['Taxa_de_Gestão'] = (
            tx_gestao['Taxa_de_Gestão'].apply(converter_taxa)
        )

        # Taxa diária equivalente à taxa anual, considerando 252 dias úteis.
        tx_gestao['Tx_Gestão_Diaria'] = (
            (1 + tx_gestao['Taxa_de_Gestão']) ** calculo_diario - 1
        ) * 100

        tx_gestao['Valor_de_cobrança'] = (
            tx_gestao['VALOR']
            * tx_gestao['Tx_Gestão_Diaria']
            / 100
        ).round(2)

        tx_gestao['Data'] = pd.to_datetime(
            tx_gestao['Data']
        ).dt.strftime('%d.%m')

        pivot_table = tx_gestao.pivot_table(
            values=['VALOR', 'Valor_de_cobrança'],
            index=['Cliente', 'conta'],
            columns='Data',
            aggfunc='first'
        ).reset_index()

        # Achata os nomes das colunas criadas pelo pivot.
        pivot_table.columns = [
            f"{col[1]}_{col[0]}" if col[1] else col[0]
            for col in pivot_table.columns
        ]

        pivot_table = pivot_table.rename(
            columns={
                col: col.replace('Valor_de_cobrança', 'Taxa')
                for col in pivot_table.columns
            }
        )

        dates = sorted(
            {
                col.split('_')[0]
                for col in pivot_table.columns
                if '_' in col
                and re.match(r'^\d{2}\.\d{2}$', col.split('_')[0])
            },
            key=lambda x: datetime.datetime.strptime(x, '%d.%m')
        )

        ordered_columns = ['Cliente', 'conta']

        for date in dates:
            if (
                f"{date}_VALOR" in pivot_table.columns
                and f"{date}_Taxa" in pivot_table.columns
            ):
                ordered_columns.append(f"{date}_VALOR")
                ordered_columns.append(f"{date}_Taxa")

        pivot_table = pivot_table[ordered_columns]

        valor_columns = [
            col for col in pivot_table.columns
            if col.endswith('_VALOR')
        ]
        taxa_columns = [
            col for col in pivot_table.columns
            if col.endswith('_Taxa')
        ]

        pivot_table['PL_Total'] = (
            pivot_table[valor_columns].sum(axis=1).round(2)
        )
        pivot_table['Total_Taxa'] = (
            pivot_table[taxa_columns].sum(axis=1).round(2)
        )

        return pivot_table, unmatched_control, unmatched_pl

    def to_excel(self, df):
        """Converte o DataFrame em Excel para download."""
        output = BytesIO()

        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
            df.to_excel(
                writer,
                index=False,
                sheet_name='Taxa_Gestao_Diaria'
            )

        return output.getvalue()


def clean_currency(value):
    """Converte valores monetários no padrão brasileiro para número."""
    if isinstance(value, str):
        value = (
            value.replace('R$', '')
            .replace('.', '')
            .replace(',', '.')
            .strip()
        )

        try:
            return float(value)
        except ValueError:
            return float('nan')

    return value


st.title("Cálculo de Taxa de Gestão Diária")

st.subheader("Selecionar Tipo de Processamento")
processing_type = st.radio(
    "Escolha a corretora para processar:",
    ("BTG", "Ágora", "Safra")
)

st.subheader("Selecionar Ano dos Arquivos PL")
year = st.number_input(
    "Digite o ano dos arquivos PL (ex.: 2025)",
    min_value=2000,
    max_value=2100,
    value=2025,
    step=1
)

st.subheader("Carregar Planilha de Controle")

control_url = (
    "https://raw.githubusercontent.com/bluemetrixgit/TaxaDeGestao/main/"
    "Controle%20de%20Contratos%20-%20Atualizado%202026.xlsx"
)

try:
    response = requests.get(control_url, timeout=30)
    response.raise_for_status()
    uploaded_control = BytesIO(response.content)
except Exception as e:
    st.error(f"Erro ao carregar planilha de controle do GitHub: {e}")
    uploaded_control = None


if processing_type == "BTG":
    st.subheader("Processar PL Diários do BTG e Calcular Taxas")

    calculadora = CalculandoTaxadeGestao()

    if uploaded_control:
        if calculadora.load_control_file(uploaded_control, 'BTG'):
            st.success("Planilha de controle (BTG) carregada com sucesso!")

    uploaded_pls_btg = st.file_uploader(
        "Carregar Arquivos PL Diários do BTG",
        type=['xlsx'],
        accept_multiple_files=True
    )

    if uploaded_pls_btg:
        for pl_file in uploaded_pls_btg:
            calculadora.load_pl_file(
                pl_file,
                pl_file.name,
                'BTG',
                year
            )

        st.success("Arquivos PL do BTG carregados com sucesso!")

    if st.button("Calcular Taxas Diárias do BTG"):
        result, unmatched_control, unmatched_pl = (
            calculadora.calculate_daily_fees()
        )

        if result is not None:
            excel_data = calculadora.to_excel(result)

            st.download_button(
                label="Baixar btg_taxa_gestao_diaria.xlsx",
                data=excel_data,
                file_name="btg_taxa_gestao_diaria.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

            with st.expander("Contas Não Casadas"):
                if len(unmatched_control) > 0:
                    st.warning(
                        "Contas na planilha de controle (BTG) não encontradas "
                        "nos arquivos PL: "
                        + ', '.join(map(str, unmatched_control))
                    )
                else:
                    st.info(
                        "Todas as contas da planilha de controle (BTG) "
                        "foram casadas."
                    )

                if len(unmatched_pl) > 0:
                    st.warning(
                        "Contas nos arquivos PL não encontradas na planilha "
                        "de controle (BTG): "
                        + ', '.join(map(str, unmatched_pl))
                    )
                else:
                    st.info(
                        "Todas as contas dos arquivos PL (BTG) foram "
                        "casadas com a planilha de controle."
                    )


elif processing_type == "Safra":
    st.subheader("Processar PL Diários do Safra e Calcular Taxas")

    calculadora = CalculandoTaxadeGestao()

    if uploaded_control:
        if calculadora.load_control_file(uploaded_control, 'Safra'):
            st.success("Planilha de controle (Safra) carregada com sucesso!")

    uploaded_pls_safra = st.file_uploader(
        "Carregar Arquivos PL Diários do Safra",
        type=['xlsx'],
        accept_multiple_files=True
    )

    if uploaded_pls_safra:
        for pl_file in uploaded_pls_safra:
            calculadora.load_pl_file(
                pl_file,
                pl_file.name,
                'Safra',
                year
            )

        st.success("Arquivos PL do Safra carregados com sucesso!")

    if st.button("Calcular Taxas Diárias do Safra"):
        result, unmatched_control, unmatched_pl = (
            calculadora.calculate_daily_fees()
        )

        if result is not None:
            excel_data = calculadora.to_excel(result)

            st.download_button(
                label="Baixar safra_taxa_gestao_diaria.xlsx",
                data=excel_data,
                file_name="safra_taxa_gestao_diaria.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

            with st.expander("Contas Não Casadas"):
                if len(unmatched_control) > 0:
                    st.warning(
                        "Contas na planilha de controle (Safra) não "
                        "encontradas nos arquivos PL: "
                        + ', '.join(map(str, unmatched_control))
                    )
                else:
                    st.info(
                        "Todas as contas da planilha de controle (Safra) "
                        "foram casadas."
                    )

                if len(unmatched_pl) > 0:
                    st.warning(
                        "Contas nos arquivos PL não encontradas na planilha "
                        "de controle (Safra): "
                        + ', '.join(map(str, unmatched_pl))
                    )
                else:
                    st.info(
                        "Todas as contas dos arquivos PL (Safra) foram "
                        "casadas com a planilha de controle."
                    )


elif processing_type == "Ágora":
    st.subheader("Processar PL Diários da Ágora")

    uploaded_pls_agora = st.file_uploader(
        "Carregar Arquivos PL Diários da Ágora",
        type=['xlsx'],
        accept_multiple_files=True
    )

    if st.button("Gerar agora_total.xlsx") and uploaded_pls_agora:
        currency_columns = [
            'Ações/FIIs/ETFs/BDRs',
            'Títulos privados',
            'Títulos públicos',
            'COE',
            'Fundos e clubes de investimento',
            'Opções',
            'Ouro',
            'Termo de Ações',
            'Saldo projetado'
        ]

        dfs_agora = {}

        for pl_file in uploaded_pls_agora:
            try:
                pl_file.seek(0)
                df = pd.read_excel(pl_file, sheet_name='Sheet0')

                colunas_para_excluir = [
                    'Nome',
                    'CPF/CNPJ',
                    'Escritório',
                    'Barra',
                    'Data da Requisição'
                ]

                df = df.drop(
                    columns=colunas_para_excluir,
                    errors='ignore'
                )

                for col in currency_columns:
                    if col in df.columns:
                        df[col] = df[col].apply(clean_currency)

                if 'CBLC' in df.columns:
                    df['CBLC'] = (
                        df['CBLC']
                        .astype(str)
                        .str.replace('-', '', regex=False)
                    )
                    df['CBLC'] = pd.to_numeric(
                        df['CBLC'],
                        errors='coerce'
                    )

                    df = df[df['CBLC'].notna()].copy()
                    df['CBLC'] = df['CBLC'].astype('int64')

                    df = df[
                        df['CBLC'].astype(str).str.len() >= 5
                    ]
                else:
                    st.error(
                        f"Coluna 'CBLC' não encontrada em {pl_file.name}"
                    )
                    continue

                colunas_existentes = [
                    col for col in currency_columns
                    if col in df.columns
                ]

                df['PL'] = df[colunas_existentes].sum(axis=1)
                df = df[['CBLC', 'PL']]

                dfs_agora[pl_file.name] = df
                st.success(f"Arquivo Ágora processado: {pl_file.name}")

            except Exception as e:
                st.error(
                    f"Erro ao processar arquivo Ágora {pl_file.name}: {str(e)}"
                )

        combined_df_agora = pd.DataFrame()

        for filename, df in dfs_agora.items():
            base_filename = os.path.splitext(filename)[0]

            df = df.set_index('CBLC')
            df = df.rename(
                columns={'PL': f'PL_{base_filename}'}
            )

            if combined_df_agora.empty:
                combined_df_agora = df
            else:
                combined_df_agora = combined_df_agora.combine_first(df)

        if not combined_df_agora.empty:
            combined_df_agora = combined_df_agora.reset_index()
            combined_df_agora = combined_df_agora.drop_duplicates(
                subset='CBLC',
                keep='last'
            )

            pl_columns = [
                col for col in combined_df_agora.columns
                if col.startswith('PL_')
            ]

            combined_df_agora['PL Total'] = (
                combined_df_agora[pl_columns].sum(axis=1)
            )

            combined_df_agora = combined_df_agora.rename(
                columns={'CBLC': 'Conta'}
            )

            output = BytesIO()
            combined_df_agora.to_excel(output, index=False)
            output.seek(0)

            st.download_button(
                label="Baixar agora_total.xlsx",
                data=output,
                file_name="agora_total.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

    dfs = {}

    if uploaded_control:
        try:
            uploaded_control.seek(0)

            df = pd.read_excel(
                uploaded_control,
                sheet_name='Ágora',
                skiprows=1,
                usecols=['Cliente', 'Conta', 'Taxa de Gestão']
            )

            df = df[df['Taxa de Gestão'].notna()].copy()

            df['Conta'] = (
                df['Conta']
                .fillna('')
                .astype(str)
                .str.strip()
                .str.replace(r'\.0$', '', regex=True)
            )

            df = df[
                (df['Conta'] != '')
                & (df['Conta'].str.len() >= 5)
            ].copy()

            # Usa o mesmo conversor para taxas com ou sem símbolo de %.
            df['Taxa de Gestão'] = df['Taxa de Gestão'].apply(
                converter_taxa
            )

            df['Taxa Diária'] = (
                (1 + df['Taxa de Gestão']) ** (1 / 252) - 1
            )

            df['Taxa Diária'] = df['Taxa Diária'].map(
                '{:.8f}'.format
            )

            dfs['Ágora'] = df
            st.success("Planilha de controle (Ágora) carregada com sucesso!")

        except Exception as e:
            st.error(
                f"Erro ao carregar aba Ágora da planilha de controle: {str(e)}"
            )

    uploaded_agora = st.file_uploader(
        "Carregar agora_total.xlsx",
        type=['xlsx']
    )

    if uploaded_control and uploaded_agora and 'Ágora' in dfs:
        try:
            agora_df = dfs['Ágora'].copy()

            agora_df['Conta'] = (
                agora_df['Conta']
                .astype(str)
                .str.replace(r'\.0$', '', regex=True)
                .str.replace(r'\.$', '', regex=True)
            )

            uploaded_agora.seek(0)
            agora_total_df = pd.read_excel(uploaded_agora)

            agora_total_df['Conta'] = (
                agora_total_df['Conta']
                .astype(str)
                .str.replace(r'\.0$', '', regex=True)
                .str.lstrip('0')
            )

            agora_df['Conta'] = agora_df['Conta'].str.lstrip('0')

            merged_df_agora = pd.merge(
                agora_df,
                agora_total_df,
                on='Conta',
                how='left'
            )

            unmatched_control = (
                set(agora_df['Conta']) - set(agora_total_df['Conta'])
            )
            unmatched_pl = (
                set(agora_total_df['Conta']) - set(agora_df['Conta'])
            )

            pl_columns = [
                col for col in merged_df_agora.columns
                if col.startswith('PL_') and col != 'PL Total'
            ]

            for pl_col in pl_columns:
                date = pl_col.replace('PL_', '')

                merged_df_agora[f'Taxa_{date}'] = (
                    merged_df_agora[pl_col]
                    * merged_df_agora['Taxa Diária'].astype(float)
                ).round(2)

            ordered_columns = [
                'Cliente',
                'Conta',
                'Taxa de Gestão',
                'Taxa Diária'
            ]

            for col in pl_columns:
                date = col.replace('PL_', '')
                ordered_columns.append(col)
                ordered_columns.append(f'Taxa_{date}')

            if 'PL Total' in merged_df_agora.columns:
                ordered_columns.append('PL Total')

            taxa_columns = [
                col for col in merged_df_agora.columns
                if col.startswith('Taxa_')
            ]

            merged_df_agora['Taxa Total'] = (
                merged_df_agora[taxa_columns].sum(axis=1).round(2)
            )

            ordered_columns.append('Taxa Total')
            merged_df_agora = merged_df_agora[ordered_columns]

            output = BytesIO()
            merged_df_agora.to_excel(output, index=False)
            output.seek(0)

            st.download_button(
                label="Baixar agora_merged_with_taxa.xlsx",
                data=output,
                file_name="agora_merged_with_taxa.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

            with st.expander("Contas Não Casadas"):
                if unmatched_control:
                    st.warning(
                        "Contas na planilha de controle (Ágora) não "
                        "encontradas em agora_total.xlsx: "
                        + ', '.join(map(str, unmatched_control))
                    )
                else:
                    st.info(
                        "Todas as contas da planilha de controle (Ágora) "
                        "foram casadas."
                    )

                if unmatched_pl:
                    st.warning(
                        "Contas em agora_total.xlsx não encontradas na "
                        "planilha de controle (Ágora): "
                        + ', '.join(map(str, unmatched_pl))
                    )
                else:
                    st.info(
                        "Todas as contas de agora_total.xlsx foram casadas "
                        "com a planilha de controle (Ágora)."
                    )

        except Exception as e:
            st.error(
                f"Erro ao processar merge da Ágora: {str(e)}"
            )

