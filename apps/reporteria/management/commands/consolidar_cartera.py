"""
Comando para consolidar cartera desde staging a snapshots
Genera SnapCartera con distribución de antigüedad por cliente
Uso: python manage.py consolidar_cartera
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum, Max, Q
from datetime import date
from decimal import Decimal
from apps.reporteria.models import StagingFactura, StagingCliente, SnapCartera


class Command(BaseCommand):
    help = 'Consolida cartera desde staging → SnapCartera con antigüedad calculada'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--fecha-corte',
            type=str,
            help='Fecha de corte (YYYY-MM-DD), default: hoy',
        )
    
    def handle(self, *args, **options):
        fecha_corte_str = options.get('fecha_corte')
        if fecha_corte_str:
            from datetime import datetime
            fecha_corte = datetime.strptime(fecha_corte_str, '%Y-%m-%d').date()
        else:
            fecha_corte = date.today()
        
        self.stdout.write(self.style.MIGRATE_HEADING('📊 CONSOLIDACIÓN DE CARTERA'))
        self.stdout.write(f'Fecha de corte: {fecha_corte.strftime("%Y-%m-%d")}\n')
        
        try:
            # Verificar que hay datos en staging
            total_facturas = StagingFactura.objects.count()
            if total_facturas == 0:
                self.stdout.write(self.style.WARNING('⚠️  No hay facturas en staging'))
                self.stdout.write('   Ejecuta primero: python manage.py sync_saint')
                return
            
            self.stdout.write(f'📦 Facturas en staging: {total_facturas:,}')
            
            # Consolidar por cliente
            self.consolidar_por_cliente(fecha_corte)
            
            self.stdout.write(self.style.SUCCESS('\n✅ Consolidación completada'))
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'\n❌ Error: {str(e)}'))
            raise
    
    def consolidar_por_cliente(self, fecha_corte):
        """Consolida cartera agrupando por cliente y calculando antigüedad"""
        self.stdout.write('\n💼 Consolidando por cliente...')
        
        # Obtener clientes únicos con saldo
        clientes = StagingFactura.objects.values('codigo_cliente').distinct()
        
        count_created = 0
        count_updated = 0
        
        with transaction.atomic():
            for cliente_data in clientes:
                codigo_cliente = cliente_data['codigo_cliente']
                
                # Obtener facturas del cliente
                facturas = StagingFactura.objects.filter(
                    codigo_cliente=codigo_cliente,
                    saldo_pendiente__gt=0
                )
                
                if not facturas.exists():
                    continue
                
                # Obtener info del cliente desde staging
                try:
                    cliente = StagingCliente.objects.get(codigo_cliente=codigo_cliente)
                    cliente_nit = cliente.nit
                    cliente_nombre = cliente.nombre
                except StagingCliente.DoesNotExist:
                    # Usar datos de la primera factura
                    primera_factura = facturas.first()
                    cliente_nit = primera_factura.cliente_nit
                    cliente_nombre = primera_factura.cliente_nombre
                
                # Calcular distribución de antigüedad
                vigente = Decimal('0')
                dias_1_30 = Decimal('0')
                dias_31_60 = Decimal('0')
                dias_61_90 = Decimal('0')
                dias_91_180 = Decimal('0')
                mas_180_dias = Decimal('0')
                dias_mora_max = 0
                
                for factura in facturas:
                    dias_mora = (fecha_corte - factura.fecha_vencimiento).days
                    saldo = Decimal(str(factura.saldo_pendiente))
                    
                    if dias_mora > dias_mora_max:
                        dias_mora_max = dias_mora
                    
                    if dias_mora <= 0:
                        vigente += saldo
                    elif dias_mora <= 30:
                        dias_1_30 += saldo
                    elif dias_mora <= 60:
                        dias_31_60 += saldo
                    elif dias_mora <= 90:
                        dias_61_90 += saldo
                    elif dias_mora <= 180:
                        dias_91_180 += saldo
                    else:
                        mas_180_dias += saldo
                
                # Total deuda
                total_deuda = vigente + dias_1_30 + dias_31_60 + dias_61_90 + dias_91_180 + mas_180_dias
                
                # Última factura y próximo vencimiento
                ultima_factura = facturas.order_by('-fecha_emision').first()
                proxima_vencimiento = facturas.filter(
                    fecha_vencimiento__gte=fecha_corte
                ).order_by('fecha_vencimiento').first()
                
                # Crear o actualizar snapshot
                obj, created = SnapCartera.objects.update_or_create(
                    fecha_corte=fecha_corte,
                    cliente_nit=cliente_nit,
                    defaults={
                        'cliente_nombre': cliente_nombre,
                        'vigente': vigente,
                        'dias_1_30': dias_1_30,
                        'dias_31_60': dias_31_60,
                        'dias_61_90': dias_61_90,
                        'dias_91_180': dias_91_180,
                        'mas_180_dias': mas_180_dias,
                        'total_deuda': total_deuda,
                        'ultima_factura': ultima_factura.fecha_emision if ultima_factura else None,
                        'proxima_fecha_vencimiento': proxima_vencimiento.fecha_vencimiento if proxima_vencimiento else None,
                        'dias_mora_max': max(0, dias_mora_max),
                    }
                )
                
                if created:
                    count_created += 1
                else:
                    count_updated += 1
        
        total = count_created + count_updated
        self.stdout.write(self.style.SUCCESS(f'  ✓ {total} clientes consolidados'))
        self.stdout.write(f'    • Nuevos: {count_created}')
        self.stdout.write(f'    • Actualizados: {count_updated}')
        
        # Estadísticas finales
        stats = SnapCartera.objects.filter(fecha_corte=fecha_corte).aggregate(
            total_cartera=Sum('total_deuda'),
            total_vencida=Sum('dias_1_30') + Sum('dias_31_60') + Sum('dias_61_90') + 
                          Sum('dias_91_180') + Sum('mas_180_dias'),
            total_vigente=Sum('vigente'),
        )
        
        self.stdout.write('\n📊 Estadísticas:')
        self.stdout.write(f'    • Cartera total: ${stats["total_cartera"] or 0:,.2f}')
        self.stdout.write(f'    • Cartera vencida: ${stats["total_vencida"] or 0:,.2f}')
        self.stdout.write(f'    • Cartera vigente: ${stats["total_vigente"] or 0:,.2f}')
        
        # Clientes críticos (>$20M)
        criticos = SnapCartera.objects.filter(
            fecha_corte=fecha_corte,
            total_deuda__gt=20_000_000
        ).count()
        self.stdout.write(f'    • Clientes >$20M: {criticos}')
