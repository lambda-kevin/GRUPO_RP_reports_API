"""
Comando para sincronizar cartera directamente desde Saint SQL Server
Basado en cartera_informe.py - consultas SQL directas con JOINs
Uso: python manage.py sync_cartera_directo
"""
import pyodbc
from datetime import date, datetime, timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction
from apps.reporteria.models import SnapCartera


# Configuración SQL Server
SERVER   = "192.168.0.1"
DATABASE = "Cierremes"
USER     = "sa"
PASSWORD = "Saint123*"
DRIVER   = "ODBC Driver 18 for SQL Server"


SQL_CARTERA = """
SELECT
    CL.ID3        AS nit,
    t.CodClie     AS codigo,
    CL.Descrip    AS cliente,
    ISNULL(CID.Descrip, 'Sin Ciudad')   AS ciudad,
    ISNULL(VD.Descrip,  'Sin Vendedor') AS vendedor,
    ISNULL(VD.Clase,    'Sin Línea')    AS linea,
    SUM(t.MontoPV)  AS por_vencer,
    SUM(t.M130)     AS v_1_30,
    SUM(t.M3160)    AS v_31_60,
    SUM(t.M6190)    AS v_61_90,
    SUM(t.M91)      AS v_91_mas,
    SUM(t.MontoV)   AS total_vencido,
    SUM(t.Total)    AS total
FROM SACLIE CL
LEFT JOIN SACIUDAD CID ON CL.Ciudad    = CID.Ciudad
LEFT JOIN SAVEND   VD  ON CL.CodVend   = VD.CodVend
INNER JOIN (
    SELECT TR.CodClie,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) <= 0              THEN TR.Saldo ELSE 0 END) AS MontoPV,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) BETWEEN 1  AND 30  THEN TR.Saldo ELSE 0 END) AS M130,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) BETWEEN 31 AND 60  THEN TR.Saldo ELSE 0 END) AS M3160,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) BETWEEN 61 AND 90  THEN TR.Saldo ELSE 0 END) AS M6190,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) >= 91              THEN TR.Saldo ELSE 0 END) AS M91,
        SUM(CASE WHEN DATEDIFF(day,TR.FechaV,?) >  0               THEN TR.Saldo ELSE 0 END) AS MontoV,
        SUM(TR.Saldo) AS Total
    FROM SAACXC TR
    WHERE TR.FechaE <= ?
      AND TR.FechaE >= ?
      AND TR.Saldo > 0
      AND SUBSTRING(TR.TipoCxc,1,1) IN ('1','2','6','7')
    GROUP BY TR.CodClie
) AS t ON CL.CodClie = t.CodClie
GROUP BY CL.ID3, t.CodClie, CL.Descrip, CID.Descrip, VD.Descrip, VD.Clase
ORDER BY SUM(t.Total) DESC
"""


class Command(BaseCommand):
    help = 'Sincroniza cartera directamente desde Saint SQL Server a SnapCartera'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--fecha-corte',
            type=str,
            help='Fecha de corte (YYYY-MM-DD), default: hoy',
        )
        parser.add_argument(
            '--desde',
            type=str,
            help='Fecha desde (YYYY-MM-DD), default: hace 1 año',
        )
    
    def handle(self, *args, **options):
        # Determinar fechas
        if options.get('fecha_corte'):
            fecha_hasta = datetime.strptime(options['fecha_corte'], '%Y-%m-%d').date()
        else:
            fecha_hasta = date.today()
        
        if options.get('desde'):
            fecha_desde = datetime.strptime(options['desde'], '%Y-%m-%d').date()
        else:
            fecha_desde = fecha_hasta - timedelta(days=365)
        
        self.stdout.write(self.style.MIGRATE_HEADING('🔄 SINCRONIZACIÓN DIRECTA CARTERA'))
        self.stdout.write(f'Fecha de corte: {fecha_hasta}')
        self.stdout.write(f'Período: {fecha_desde} a {fecha_hasta}\n')
        
        try:
            # Conectar a SQL Server
            conn = self.conectar_saint()
            cursor = conn.cursor()
            
            # Ejecutar query con parámetros
            params = (fecha_hasta,) * 6 + (fecha_hasta, fecha_desde)
            cursor.execute(SQL_CARTERA, params)
            
            # Procesar resultados
            count_created = 0
            count_updated = 0
            
            with transaction.atomic():
                # Limpiar snapshots de la fecha de corte
                SnapCartera.objects.filter(fecha_corte=fecha_hasta).delete()
                
                for row in cursor.fetchall():
                    nit = (row.nit or '').strip()
                    if not nit:
                        continue
                    
                    # Calcular total_deuda (suma de todos los buckets)
                    total_deuda = Decimal(str(
                        row.por_vencer + row.v_1_30 + row.v_31_60 + 
                        row.v_61_90 + row.v_91_mas
                    ))
                    
                    # Determinar días de mora máximos
                    dias_mora_max = 0
                    if row.v_91_mas > 0:
                        dias_mora_max = 180  # Simplificado (puede ser >180)
                    elif row.v_61_90 > 0:
                        dias_mora_max = 61
                    elif row.v_31_60 > 0:
                        dias_mora_max = 31
                    elif row.v_1_30 > 0:
                        dias_mora_max = 1
                    
                    obj, created = SnapCartera.objects.update_or_create(
                        fecha_corte=fecha_hasta,
                        cliente_nit=nit,
                        defaults={
                            'cliente_nombre': (row.cliente or '').strip(),
                            'ciudad': (row.ciudad or 'Sin Ciudad').strip(),
                            'vendedor': (row.vendedor or 'Sin Vendedor').strip(),
                            'linea': (row.linea or 'Sin Línea').strip(),
                            'vigente': Decimal(str(row.por_vencer)),
                            'dias_1_30': Decimal(str(row.v_1_30)),
                            'dias_31_60': Decimal(str(row.v_31_60)),
                            'dias_61_90': Decimal(str(row.v_61_90)),
                            'dias_91_180': Decimal(str(row.v_91_mas)),  # Simplificado
                            'mas_180_dias': Decimal('0'),  # Simplificado
                            'total_deuda': total_deuda,
                            'dias_mora_max': dias_mora_max,
                        }
                    )
                    
                    if created:
                        count_created += 1
                    else:
                        count_updated += 1
            
            conn.close()
            
            total = count_created + count_updated
            self.stdout.write(self.style.SUCCESS(f'\n✅ Sincronización completada'))
            self.stdout.write(f'  • Total clientes: {total}')
            self.stdout.write(f'  • Nuevos: {count_created}')
            self.stdout.write(f'  • Actualizados: {count_updated}')
            
            # Estadísticas
            from django.db.models import Sum
            stats = SnapCartera.objects.filter(fecha_corte=fecha_hasta).aggregate(
                total=Sum('total_deuda'),
                vencida=Sum('dias_1_30') + Sum('dias_31_60') + Sum('dias_61_90') + Sum('dias_91_180'),
                vigente=Sum('vigente'),
            )
            
            self.stdout.write('\n📊 Estadísticas:')
            self.stdout.write(f'  • Cartera total: ${stats["total"] or 0:,.2f}')
            self.stdout.write(f'  • Vencida: ${stats["vencida"] or 0:,.2f}')
            self.stdout.write(f'  • Vigente: ${stats["vigente"] or 0:,.2f}')
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ Error: {str(e)}'))
            raise
    
    def conectar_saint(self):
        """Conecta a Saint SQL Server"""
        self.stdout.write('📡 Conectando a SQL Server Saint...')
        
        try:
            conn_str = (
                f"DRIVER={{{DRIVER}}};SERVER={SERVER};DATABASE={DATABASE};"
                f"UID={USER};PWD={PASSWORD};TrustServerCertificate=yes;Connection Timeout=15;"
            )
            conn = pyodbc.connect(conn_str, timeout=15)
            self.stdout.write(self.style.SUCCESS('  ✓ Conectado'))
            return conn
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'  ✗ Error: {str(e)}'))
            raise
