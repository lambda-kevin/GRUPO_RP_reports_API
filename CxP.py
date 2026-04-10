import pyodbc
import pandas as pd
import numpy as np

def extraer_cxp_completo():
    # Configuración de conexión
    conn_str = (
        "DRIVER={ODBC Driver 17 for SQL Server};"
        "SERVER=192.168.0.1;"
        "DATABASE=EnterpriseAdmin_RP;"
        "UID=sa;PWD=Saint123*;"
        "TrustServerCertificate=yes;"
    )
    
    try:
        conn = pyodbc.connect(conn_str)
        
        # 1. Query Maestro: Unimos CxP con Proveedores y Detalles de Pago
        # Usamos CASE para categorizar automáticamente entre Bancos y Proveedores médicos
        query = """
        SELECT 
            RTRIM(a.CodProv) AS id_interno,
            RTRIM(p.Descrip) AS nombre_proveedor,
            RTRIM(a.ID3) AS nit,
            RTRIM(a.NumeroD) AS numero_documento,
            a.FechaE AS fecha_emision,
            a.FechaV AS fecha_vencimiento,
            a.Saldo AS saldo_pendiente,
            RTRIM(a.NroOPago) AS orden_pago,
            -- Categorización por NIT (Bancos suelen tener NITs específicos conocidos)
            CASE 
                WHEN p.Descrip LIKE '%BANCO%' OR p.Descrip LIKE '%COLPATRIA%' 
                     OR p.Descrip LIKE '%DAVIVIENDA%' OR p.Descrip LIKE '%BBVA%' THEN 'Financiero (Banco)'
                WHEN a.NumeroD LIKE 'CI-%' THEN 'Importación / Casa Médica'
                ELSE 'Proveedor Operativo'
            END AS categoria_proveedor
        FROM SAACXP a
        INNER JOIN SAPROV p ON a.CodProv = p.CodProv
        WHERE a.Saldo > 0
        """
        
        df = pd.read_sql(query, conn)
        
        # 2. Enriquecimiento de datos (Lógica de Negocio)
        # Calculamos días de vencimiento
        df['dias_vencidos'] = (pd.Timestamp.now() - pd.to_datetime(df['fecha_vencimiento'])).dt.days
        
        # Clasificamos por criticidad
        df['estado_pago'] = np.where(df['dias_vencidos'] > 0, 'Vencido', 'Al día')
        
        # 3. Resumen para el aplicativo
        print("\n" + "="*60)
        print("RESUMEN DE CUENTAS POR PAGAR PARA EL APLICATIVO")
        print("="*60)
        
        # Agrupación por categoría para ver dónde está el mayor pasivo
        resumen = df.groupby('categoria_proveedor')['saldo_pendiente'].sum().sort_values(ascending=False)
        print("\nDistribución de la Deuda:")
        print(resumen.apply(lambda x: f"${x:,.2f}"))
        
        print("\nTop 5 Documentos de Mayor Valor:")
        print(df[['nombre_proveedor', 'numero_documento', 'saldo_pendiente', 'estado_pago']].head(5))
        
        # 4. Exportación (Opcional para tu aplicativo)
        # df.to_json('cxp_data.json', orient='records')
        
        conn.close()
        return df

    except Exception as e:
        print(f"Error en la conexión o ejecución: {e}")
        return None

if __name__ == "__main__":
    df_cxp = extraer_cxp_completo()