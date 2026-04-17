"""
Comando para sincronizar datos desde Saint (SQL Server) a staging (PostgreSQL)
Uso: python manage.py sync_saint
"""
import pyodbc
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction
from apps.saint_sync.models import StagingCliente, StagingFactura


class Command(BaseCommand):
    help = 'Sincroniza datos desde Saint (EnterpriseAdmin_RP) a staging PostgreSQL'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--solo-clientes',
            action='store_true',
            help='Sincronizar solo clientes',
        )
        parser.add_argument(
            '--solo-facturas',
            action='store_true',
            help='Sincronizar solo facturas',
        )
    
    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING('🔄 SINCRONIZACIÓN SAINT → STAGING'))
        self.stdout.write(f'Fecha/hora: {timezone.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        
        try:
            # Conectar a SQL Server
            conn = self.conectar_saint()
            cursor = conn.cursor()
            
            # Sincronizar según opciones
            solo_clientes = options.get('solo_clientes', False)
            solo_facturas = options.get('solo_facturas', False)
            
            if not solo_facturas:
                self.sync_clientes(cursor)
            
            if not solo_clientes:
                self.sync_facturas(cursor)
            
            conn.close()
            
            self.stdout.write(self.style.SUCCESS('\n✅ Sincronización completada exitosamente'))
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ Error durante sincronización: {str(e)}'))
            raise
    
    def conectar_saint(self):
        """Establece conexión con SQL Server (Saint)"""
        self.stdout.write('📡 Conectando a SQL Server...')
        
        try:
            # Intentar con Windows Authentication
            conn_str = (
                "DRIVER={SQL Server};"
                "SERVER=localhost;"
                "DATABASE=EnterpriseAdmin_RP;"
                "Trusted_Connection=yes;"
            )
            conn = pyodbc.connect(conn_str, timeout=10)
            self.stdout.write(self.style.SUCCESS('  ✓ Conectado con Windows Authentication'))
            return conn
            
        except pyodbc.Error as e:
            self.stdout.write(self.style.ERROR(f'  ✗ Error de conexión: {str(e)}'))
            raise
    
    def sync_clientes(self, cursor):
        """Sincroniza clientes desde SACLIE"""
        self.stdout.write('\n📋 Sincronizando clientes (SACLIE)...')
        
        sql = """
        SELECT 
            CodClie, ID3, Descrip, Direc1, Telef, Email,
            CodVend, CodConv, Activo, EsCredito, LimiteCred,
            DiasCred, Saldo
        FROM SACLIE
        WHERE Activo = 1
        """
        
        try:
            cursor.execute(sql)
            count_created = 0
            count_updated = 0
            
            with transaction.atomic():
                for row in cursor.fetchall():
                    obj, created = StagingCliente.objects.update_or_create(
                        cod_cliente=row.CodClie.strip() if row.CodClie else '',
                        defaults={
                            'nit': (row.ID3 or '').strip(),
                            'nombre': (row.Descrip or '').strip(),
                        }
                    )
                    if created:
                        count_created += 1
                    else:
                        count_updated += 1
            
            total = count_created + count_updated
            self.stdout.write(self.style.SUCCESS(f'  ✓ {total} clientes procesados'))
            self.stdout.write(f'    • Nuevos: {count_created}')
            self.stdout.write(f'    • Actualizados: {count_updated}')
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'  ✗ Error: {str(e)}'))
            raise
    
    def sync_facturas(self, cursor):
        """Sincroniza facturas con saldo pendiente desde SAFACT"""
        self.stdout.write('\n💰 Sincronizando facturas (SAFACT)...')
        
        sql = """
        SELECT 
            f.NumeroD, f.NroUnico, f.TipoFac,
            f.CodClie, f.ID3, f.Descrip,
            f.FechaE, f.FechaV,
            f.MtoTotal, f.Credito, f.MtoPagos,
            f.MtoNCredito, f.MtoNDebito, f.SaldoAct,
            f.CodVend, f.CodConv, f.OrdenC
        FROM SAFACT f
        WHERE f.SaldoAct > 0
          AND f.TipoFac = 'A'
        ORDER BY f.FechaV DESC
        """
        
        try:
            cursor.execute(sql)
            count_created = 0
            count_updated = 0
            
            with transaction.atomic():
                # Limpiar facturas antiguas (opcional)
                # StagingFactura.objects.all().delete()
                
                for row in cursor.fetchall():
                    obj, created = StagingFactura.objects.update_or_create(
                        numerod=(row.NumeroD or '').strip(),
                        defaults={
                            'cod_cliente': (row.CodClie or '').strip(),
                            'tipofac': (row.TipoFac or 'A').strip()[:1],
                            'fecha': row.FechaE,
                            'fecha_vencimiento': row.FechaV,
                            'monto': float(row.MtoTotal or 0),
                            'saldo': float(row.SaldoAct or 0),
                        }
                    )
                    if created:
                        count_created += 1
                    else:
                        count_updated += 1
            
            total = count_created + count_updated
            self.stdout.write(self.style.SUCCESS(f'  ✓ {total} facturas procesadas'))
            self.stdout.write(f'    • Nuevas: {count_created}')
            self.stdout.write(f'    • Actualizadas: {count_updated}')
            
            # Estadísticas
            total_saldo = StagingFactura.objects.aggregate(
                total=models.Sum('saldo')
            )['total'] or 0
            self.stdout.write(f'    • Saldo total: ${total_saldo:,.2f}')
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'  ✗ Error: {str(e)}'))
            raise


from django.db import models  # Necesario para el aggregate al final
